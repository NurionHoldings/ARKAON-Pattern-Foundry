"""Finish a stylesheet against the PC and mobile standard.

ARKAON applies the standard itself and repeats internally at most three
times. The caller receives the finished stylesheet, not an inspection list.
"""

from __future__ import annotations

import argparse
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

MOBILE_MAX_PX = 900
PC_MIN_PX = 901
PROBE_WIDTHS = (390, 1440)
TOUCH_MIN_PX = 44

_WIDTH = re.compile(r"(min|max)-width\s*:\s*(\d+(?:\.\d+)?)px", re.IGNORECASE)


class AuditRejected(ValueError):
    pass


@dataclass(frozen=True)
class Declaration:
    selector: str
    prop: str
    value: str
    media: str | None
    order: int
    value_start: int = -1
    value_end: int = -1


@dataclass(frozen=True)
class LayoutFinding:
    code: str
    severity: str
    selector: str
    prop: str
    detail: str


@dataclass
class LayoutReport:
    status: str
    findings: list[LayoutFinding] = field(default_factory=list)
    winners: list[dict[str, object]] = field(default_factory=list)
    automatic_change_allowed: bool = False

    def to_document(self) -> dict[str, object]:
        return {
            "status": self.status,
            "automatic_change_allowed": False,
            "findings": [item.__dict__ for item in self.findings],
            "winners": self.winners,
        }


def audit_stylesheet(
    css: str,
    *,
    expectations: list[dict[str, object]] | None = None,
    measurements: list[dict[str, object]] | None = None,
    touch_selectors: list[str] | None = None,
    probes: tuple[int, ...] = PROBE_WIDTHS,
) -> LayoutReport:
    """Judge source order and optional viewport measurements.

    A result that saw only one probe width is INCOMPLETE, not a pass.
    """
    if not isinstance(css, str) or not css.strip():
        raise AuditRejected("stylesheet text is required")
    declarations = _parse(css)
    findings: list[LayoutFinding] = []
    findings.extend(_unscoped_overrides(declarations, probes))
    findings.extend(_competing_breakpoints(declarations))
    winners = _winners_for(declarations, expectations or [], probes)
    findings.extend(_expectation_findings(winners, expectations or []))
    incomplete = False
    if measurements is not None:
        measured, missing = _check_measurements(
            measurements, expectations or [], touch_selectors or [], probes
        )
        findings.extend(measured)
        incomplete = missing
    status = "FAIL" if findings else "INCOMPLETE" if incomplete else "PASS"
    return LayoutReport(status, findings, winners)


def audit_paths(css_path: Path, profile_path: Path | None = None, measurement_path: Path | None = None) -> LayoutReport:
    css = css_path.read_text(encoding="utf-8")
    expectations: list[dict[str, object]] | None = None
    touch: list[str] | None = None
    probes = PROBE_WIDTHS
    if profile_path is not None:
        profile = json.loads(profile_path.read_text(encoding="utf-8"))
        if not isinstance(profile, dict):
            raise AuditRejected("profile must be an object")
        raw = profile.get("expectations", [])
        if not isinstance(raw, list):
            raise AuditRejected("expectations must be a list")
        expectations = [item for item in raw if isinstance(item, dict)]
        raw_touch = profile.get("mobile_touch_selectors", [])
        touch = [item for item in raw_touch if isinstance(item, str)] if isinstance(raw_touch, list) else []
        raw_probes = profile.get("probes_px")
        if isinstance(raw_probes, list) and raw_probes:
            probes = tuple(int(item) for item in raw_probes)
    measurements = None
    if measurement_path is not None:
        payload = json.loads(measurement_path.read_text(encoding="utf-8"))
        views = payload.get("views") if isinstance(payload, dict) else None
        if not isinstance(views, list):
            raise AuditRejected("measurements.views must be a list")
        measurements = [item for item in views if isinstance(item, dict)]
    return audit_stylesheet(css, expectations=expectations, measurements=measurements, touch_selectors=touch, probes=probes)


def _parse(css: str) -> list[Declaration]:
    text = re.sub(r"/\*.*?\*/", "", css, flags=re.DOTALL)
    declarations: list[Declaration] = []
    index = 0
    order = 0
    length = len(text)
    while index < length:
        while index < length and text[index].isspace():
            index += 1
        if index >= length:
            break
        if text.startswith("@media", index):
            query_end = text.find("{", index)
            if query_end < 0:
                break
            query = text[index + 6:query_end].strip()
            body_origin = query_end + 1
            body, index = _block(text, body_origin)
            found, order = _style_rules(body, query, order, body_origin)
            declarations.extend(found)
            continue
        if text[index] == "@":
            while index < length and text[index] not in "{;":
                index += 1
            if index < length and text[index] == ";":
                index += 1
                continue
            if index < length and text[index] == "{":
                _, index = _block(text, index + 1)
            continue
        selector_end = text.find("{", index)
        if selector_end < 0:
            break
        rule_origin = index
        _, index = _block(text, selector_end + 1)
        found, order = _style_rules(text[rule_origin:index], None, order, rule_origin)
        declarations.extend(found)
    return declarations


def _style_rules(text: str, media: str | None, order: int, origin: int = 0) -> tuple[list[Declaration], int]:
    declarations: list[Declaration] = []
    index = 0
    length = len(text)
    while index < length:
        while index < length and text[index].isspace():
            index += 1
        if index >= length:
            break
        if text[index] == "@":
            while index < length and text[index] not in "{;":
                index += 1
            if index < length and text[index] == ";":
                index += 1
                continue
            if index < length and text[index] == "{":
                _, index = _block(text, index + 1)
            continue
        selector_end = text.find("{", index)
        if selector_end < 0:
            break
        selectors = text[index:selector_end]
        body_origin = origin + selector_end + 1
        body, index = _block(text, selector_end + 1)
        chunks: list[tuple[str, str, int, int]] = []
        cursor = 0
        for chunk in _split_top(body, ";"):
            if ":" not in chunk:
                continue
            rel = body.find(chunk, cursor)
            if rel < 0:
                continue
            cursor = rel + len(chunk)
            prop, raw = chunk.split(":", 1)
            prop = prop.strip().lower()
            lead = len(raw) - len(raw.lstrip())
            value = raw.strip()
            if not prop or not value:
                continue
            start = body_origin + rel + chunk.find(":") + 1 + lead
            chunks.append((prop, value, start, start + len(value)))
        for selector in _split_top(selectors, ","):
            selector = re.sub(r"\s+", " ", selector).strip()
            if not selector:
                continue
            for prop, value, start, end in chunks:
                declarations.append(Declaration(selector, prop, value, media, order, start, end))
                order += 1
    return declarations, order


def _block(text: str, start: int) -> tuple[str, int]:
    depth = 1
    index = start
    while index < len(text) and depth:
        if text[index] == "{":
            depth += 1
        elif text[index] == "}":
            depth -= 1
        index += 1
    return text[start:index - 1], index


def _split_top(text: str, separator: str) -> list[str]:
    parts: list[str] = []
    buf: list[str] = []
    depth = 0
    for char in text:
        if char == "(":
            depth += 1
        elif char == ")" and depth:
            depth -= 1
        elif char == separator and depth == 0:
            parts.append("".join(buf))
            buf = []
            continue
        buf.append(char)
    parts.append("".join(buf))
    return parts


def _norm(value: str) -> str:
    return re.sub(r"\s+", "", value).lower()


def _matches(media: str | None, width: int) -> bool:
    if media is None:
        return True
    limits = _WIDTH.findall(media)
    if not limits:
        return False
    for kind, raw in limits:
        limit = float(raw)
        if kind.lower() == "max" and width > limit:
            return False
        if kind.lower() == "min" and width < limit:
            return False
    return True


def _groups(declarations: list[Declaration]) -> dict[tuple[str, str], list[Declaration]]:
    grouped: dict[tuple[str, str], list[Declaration]] = {}
    for item in declarations:
        grouped.setdefault((item.selector, item.prop), []).append(item)
    return grouped


def _winner(items: list[Declaration], width: int) -> Declaration | None:
    applicable = [item for item in items if _matches(item.media, width)]
    if not applicable:
        return None
    return max(applicable, key=lambda item: item.order)


def _unscoped_overrides(declarations: list[Declaration], probes: tuple[int, ...]) -> list[LayoutFinding]:
    findings: list[LayoutFinding] = []
    for (selector, prop), items in _groups(declarations).items():
        probes_hit: list[str] = []
        for width in probes:
            winner = _winner(items, width)
            if winner is None or winner.media is not None:
                continue
            earlier = [
                item for item in items
                if item.media and item.order < winner.order and _matches(item.media, width) and _norm(item.value) != _norm(winner.value)
            ]
            if earlier:
                probes_hit.append(str(width))
        if probes_hit:
            findings.append(LayoutFinding(
                "UNSCOPED_OVERRIDE",
                "HIGH",
                selector,
                prop,
                f"{', '.join(probes_hit)}px에서 뷰포트 규칙이 그 뒤에 나온 공통 규칙에 덮입니다.",
            ))
    return findings


def _competing_breakpoints(declarations: list[Declaration]) -> list[LayoutFinding]:
    findings: list[LayoutFinding] = []
    for (selector, prop), items in _groups(declarations).items():
        limits: set[float] = set()
        values: set[str] = set()
        for item in items:
            if not item.media:
                continue
            found = [float(raw) for kind, raw in _WIDTH.findall(item.media) if kind.lower() == "max"]
            if not found:
                continue
            limits.add(found[0])
            values.add(_norm(item.value))
        if len(limits) > 1 and len(values) > 1:
            listed = ", ".join(str(int(item)) for item in sorted(limits))
            findings.append(LayoutFinding(
                "COMPETING_BREAKPOINT",
                "MEDIUM",
                selector,
                prop,
                f"max-width {listed}px가 같은 속성에 서로 다른 값을 줍니다. 마지막에 맞는 규칙만 적용됩니다.",
            ))
    return findings


def _winners_for(declarations: list[Declaration], expectations: list[dict[str, object]], probes: tuple[int, ...]) -> list[dict[str, object]]:
    wanted = {
        (str(item.get("selector", "")).strip(), str(item.get("property", "")).strip().lower())
        for item in expectations
    }
    grouped = _groups(declarations)
    rows: list[dict[str, object]] = []
    keys = wanted or set()
    if not wanted:
        return rows
    for key in sorted(keys):
        items = grouped.get(key, [])
        for width in probes:
            winner = _winner(items, width)
            rows.append({
                "selector": key[0],
                "property": key[1],
                "viewport_px": width,
                "value": None if winner is None else _norm(winner.value),
                "scoped": None if winner is None else winner.media is not None,
            })
    return rows


def _expectation_findings(winners: list[dict[str, object]], expectations: list[dict[str, object]]) -> list[LayoutFinding]:
    findings: list[LayoutFinding] = []
    by_key: dict[tuple[str, str], list[dict[str, object]]] = {}
    for row in winners:
        by_key.setdefault((str(row["selector"]), str(row["property"])), []).append(row)
    for item in expectations:
        selector = str(item.get("selector", "")).strip()
        prop = str(item.get("property", "")).strip().lower()
        rows = by_key.get((selector, prop), [])
        if item.get("common") is True:
            present = [row for row in rows if row["value"] is not None]
            values = {row["value"] for row in present}
            if len(present) < 2 or len(values) != 1:
                findings.append(LayoutFinding(
                    "COMMON_DIVERGENCE",
                    "HIGH",
                    selector,
                    prop,
                    "공통 속성이 두 화면 너비에서 같은 값으로 남아 있지 않습니다.",
                ))
        raw_values = item.get("values")
        if isinstance(raw_values, dict):
            for width, expected in raw_values.items():
                match = next((row for row in rows if row["viewport_px"] == int(width)), None)
                if match is None or match["value"] != _norm(str(expected)):
                    findings.append(LayoutFinding(
                        "EXPECTATION_MISS",
                        "HIGH",
                        selector,
                        prop,
                        f"{width}px 기대값과 스타일시트 승자가 다릅니다.",
                    ))
    return findings


def _check_measurements(
    views: list[dict[str, object]],
    expectations: list[dict[str, object]],
    touch_selectors: list[str],
    probes: tuple[int, ...],
) -> tuple[list[LayoutFinding], bool]:
    findings: list[LayoutFinding] = []
    seen: set[int] = set()
    for view in views:
        width = view.get("viewport_px")
        scroll = view.get("scroll_width")
        client = view.get("client_width")
        if not isinstance(width, int) or isinstance(width, bool) or not isinstance(scroll, int) or not isinstance(client, int):
            raise AuditRejected("each view needs viewport_px, scroll_width, and client_width")
        seen.add(width)
        path = str(view.get("path", "/"))
        if scroll - client > 1:
            findings.append(LayoutFinding(
                "HORIZONTAL_OVERFLOW",
                "HIGH",
                path,
                "scroll_width",
                f"{width}px에서 가로로 {scroll - client}px 넘칩니다.",
            ))
        computed = view.get("computed") if isinstance(view.get("computed"), dict) else {}
        for item in expectations:
            selector = str(item.get("selector", "")).strip()
            prop = str(item.get("property", "")).strip().lower()
            raw_values = item.get("values")
            if not isinstance(raw_values, dict) or str(width) not in {str(key) for key in raw_values}:
                continue
            expected = _norm(str(raw_values.get(width, raw_values.get(str(width)))))
            actual = computed.get(selector) if isinstance(computed, dict) else None
            measured = actual.get(prop) if isinstance(actual, dict) else None
            if not isinstance(measured, str) or _norm(measured) != expected:
                findings.append(LayoutFinding(
                    "MEASURED_MISS",
                    "HIGH",
                    selector,
                    prop,
                    f"{path} {width}px 측정값이 기대와 다릅니다.",
                ))
        if width <= MOBILE_MAX_PX:
            boxes = view.get("boxes") if isinstance(view.get("boxes"), dict) else {}
            for selector in touch_selectors:
                box = boxes.get(selector) if isinstance(boxes, dict) else None
                if not isinstance(box, dict) or not isinstance(box.get("width"), int) or not isinstance(box.get("height"), int):
                    findings.append(LayoutFinding(
                        "TOUCH_UNMEASURED",
                        "MEDIUM",
                        selector,
                        "box",
                        f"{width}px 터치 크기가 측정되지 않았습니다.",
                    ))
                    continue
                if box["width"] < TOUCH_MIN_PX or box["height"] < TOUCH_MIN_PX:
                    findings.append(LayoutFinding(
                        "TOUCH_TARGET",
                        "HIGH",
                        selector,
                        "box",
                        f"{width}px 터치 영역이 {box['width']}×{box['height']}px입니다. {TOUCH_MIN_PX}px 미만입니다.",
                    ))
    missing = any(width not in seen for width in probes)
    return findings, missing


_SOURCE_CODES = {"UNSCOPED_OVERRIDE", "COMPETING_BREAKPOINT", "COMMON_DIVERGENCE", "EXPECTATION_MISS"}
_STANDARD_MARKER = "html{--apf-viewport-standard:1}"
_MAX_FINISH_PASSES = 3


@dataclass
class FinishedLayout:
    css: str
    passes: int
    status: str

    def to_document(self) -> dict[str, object]:
        return {
            "status": self.status,
            "passes": self.passes,
            "automatic_change_allowed": True,
        }


def finish_stylesheet(
    css: str,
    *,
    expectations: list[dict[str, object]] | None = None,
    touch_selectors: list[str] | None = None,
    probes: tuple[int, ...] = PROBE_WIDTHS,
) -> FinishedLayout:
    """Apply the viewport standard and repeat internally until it holds.

    At most three passes. The caller does not review findings.
    """
    if not isinstance(css, str) or not css.strip():
        raise AuditRejected("stylesheet text is required")
    touch = _control_selectors(touch_selectors or [])
    working = _strip_standard(re.sub(r"/\*.*?\*/", "", css, flags=re.DOTALL))
    rounds = 0
    for _ in range(_MAX_FINISH_PASSES):
        rounds += 1
        author = _strip_standard(working)
        report = audit_stylesheet(author, expectations=expectations, probes=probes)
        if _source_clean(report):
            finished = author.rstrip() + _standard_block(touch)
            checked = audit_stylesheet(finished, expectations=expectations, probes=probes)
            if _source_clean(checked):
                return FinishedLayout(finished, rounds, "PASS")
        updated = _apply_plan(author, expectations or [], touch, probes)
        if updated == author.rstrip() + _standard_block(touch) and rounds == _MAX_FINISH_PASSES:
            break
        working = updated
    finished = _strip_standard(working).rstrip() + _standard_block(touch)
    checked = audit_stylesheet(finished, expectations=expectations, probes=probes)
    status = "PASS" if _source_clean(checked) else "FAIL"
    return FinishedLayout(finished, rounds, status)


def _source_clean(report: LayoutReport) -> bool:
    return not any(item.code in _SOURCE_CODES for item in report.findings)


def _control_selectors(extra: list[str]) -> list[str]:
    selectors = ["button", "summary", '[role="button"]']
    for item in extra:
        if isinstance(item, str) and item.strip() and item.strip() not in selectors:
            selectors.append(item.strip())
    return selectors


def _locked_value(selector: str, prop: str, touch: list[str]) -> str | None:
    if prop == "overflow-x" and selector in {"html", "body"}:
        return "clip"
    if prop == "max-width" and selector in {"img", "svg", "video", "canvas"}:
        return "100%"
    if prop in {"min-width", "min-height"} and selector in touch:
        return f"{TOUCH_MIN_PX}px"
    return None


def _strip_standard(css: str) -> str:
    at = css.find(_STANDARD_MARKER)
    if at < 0:
        return css
    return css[:at].rstrip()


def _standard_block(touch: list[str]) -> str:
    mobile = "".join(
        f"{selector}{{min-width:{TOUCH_MIN_PX}px;min-height:{TOUCH_MIN_PX}px}}"
        for selector in touch
    )
    return (
        f"\n{_STANDARD_MARKER}"
        "html{overflow-x:clip}body{overflow-x:clip}"
        "img{max-width:100%}svg{max-width:100%}video{max-width:100%}canvas{max-width:100%}"
        f"@media (max-width:{MOBILE_MAX_PX}px){{{mobile}}}\n"
    )


def _apply_plan(css: str, expectations: list[dict[str, object]], touch: list[str], probes: tuple[int, ...]) -> str:
    declarations = _parse(css)
    edits: dict[tuple[int, int], str] = {}
    extras: list[tuple[str | None, str, str, str]] = []
    mobile = min(probes)
    for (selector, prop), items in _groups(declarations).items():
        locked = _locked_value(selector, prop, touch)
        if locked is not None:
            for item in items:
                if _matches(item.media, mobile) and _norm(item.value) != _norm(locked) and item.value_start >= 0:
                    edits[(item.value_start, item.value_end)] = locked
        max_items = [
            item for item in items
            if item.media and any(kind.lower() == "max" for kind, _raw in _WIDTH.findall(item.media))
        ]
        values = {_norm(item.value) for item in max_items}
        if len(values) > 1:
            decisive = _winner([item for item in max_items if _matches(item.media, mobile)], mobile)
            target = locked or (decisive.value if decisive is not None else None)
            if target is not None:
                for item in max_items:
                    if _norm(item.value) != _norm(target) and item.value_start >= 0:
                        edits[(item.value_start, item.value_end)] = target
        for width in probes:
            winner = _winner(items, width)
            if winner is None or winner.media is not None:
                continue
            earlier = [
                item for item in items
                if item.media and item.order < winner.order and _matches(item.media, width) and _norm(item.value) != _norm(winner.value)
            ]
            if earlier:
                restore = max(earlier, key=lambda item: item.order)
                extras.append((restore.media, selector, prop, restore.value))
    for item in expectations:
        selector = str(item.get("selector", "")).strip()
        prop = str(item.get("property", "")).strip().lower()
        items = _groups(declarations).get((selector, prop), [])
        if item.get("common") is True and items:
            known = [entry for entry in items if entry.value]
            if known:
                chosen = known[-1].value
                missing = any(_winner(items, width) is None for width in probes)
                if missing:
                    extras.append((None, selector, prop, chosen))
        raw_values = item.get("values")
        if isinstance(raw_values, dict):
            for width, expected in raw_values.items():
                winner = _winner(items, int(width))
                if winner is None or _norm(winner.value) != _norm(str(expected)):
                    query = f"(max-width:{MOBILE_MAX_PX}px)" if int(width) <= MOBILE_MAX_PX else f"(min-width:{PC_MIN_PX}px)"
                    extras.append((query, selector, prop, str(expected)))
    updated = css
    for (start, end), value in sorted(edits.items(), reverse=True):
        updated = updated[:start] + value + updated[end:]
    if extras:
        updated = updated.rstrip() + _extra_block(extras)
    return updated.rstrip() + _standard_block(touch)


def _extra_block(extras: list[tuple[str | None, str, str, str]]) -> str:
    grouped: dict[str | None, list[tuple[str, str, str]]] = {}
    seen: set[tuple[str | None, str, str, str]] = set()
    for media, selector, prop, value in extras:
        key = (media, selector, prop, _norm(value))
        if key in seen or any(token in selector for token in "{};"):
            continue
        seen.add(key)
        grouped.setdefault(media, []).append((selector, prop, value))
    parts: list[str] = []
    for media, rules in grouped.items():
        body = "".join(f"{selector}{{{prop}:{value}}}" for selector, prop, value in rules)
        if media is None:
            parts.append(body)
            continue
        query = media.strip()
        if not query.startswith("("):
            query = f"({query})"
        parts.append(f"@media {query}{{{body}}}")
    return "".join(parts)


def main() -> int:
    parser = argparse.ArgumentParser(description="ARKAON finishes a PC/mobile stylesheet")
    parser.add_argument("--css", type=Path, required=True)
    parser.add_argument("--profile", type=Path)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    expectations = None
    touch: list[str] | None = None
    probes = PROBE_WIDTHS
    if args.profile is not None:
        profile = json.loads(args.profile.read_text(encoding="utf-8"))
        if not isinstance(profile, dict):
            raise AuditRejected("profile must be an object")
        raw = profile.get("expectations", [])
        expectations = [item for item in raw if isinstance(item, dict)] if isinstance(raw, list) else []
        raw_touch = profile.get("mobile_touch_selectors", [])
        touch = [item for item in raw_touch if isinstance(item, str)] if isinstance(raw_touch, list) else []
        raw_probes = profile.get("probes_px")
        if isinstance(raw_probes, list) and raw_probes:
            probes = tuple(int(item) for item in raw_probes)
    finished = finish_stylesheet(
        args.css.read_text(encoding="utf-8"),
        expectations=expectations,
        touch_selectors=touch,
        probes=probes,
    )
    target = args.output or (args.css if args.write else None)
    if target is not None:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(finished.css, encoding="utf-8")
    else:
        print(finished.css, end="" if finished.css.endswith("\n") else "\n")
    return 0 if finished.status == "PASS" else 2


if __name__ == "__main__":
    raise SystemExit(main())
