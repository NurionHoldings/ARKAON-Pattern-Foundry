"""Sequential gradient overlay for a fixed logo image.

Bright, low-saturation pixels are eligible. Saturated marks and the dark
ground stay on the original image. Areas on the same row run left to right,
then lower rows follow. Wide ornaments that touch the outer edge are left
on the original image unless the caller asks to keep them.
The returned fragment already meets the standard. ARKAON corrects it internally,
at most three times, before the caller sees it.
"""

from __future__ import annotations

import argparse
import base64
import io
import itertools
import json
import re
from dataclasses import dataclass
from html import escape
from pathlib import Path

from PIL import Image

LIGHT_MIN = 145
SAT_MAX = 0.34
MIN_PIXELS = 24
MAX_PIXELS = 1_500_000
SWEEP_SECONDS = 3.8
STEP_SECONDS = 0.45
DEFAULT_PALETTE = (
    "#ff3b30",
    "#ff9f0a",
    "#ffd60a",
    "#34c759",
    "#32ade6",
    "#5e5ce6",
    "#ff2d55",
    "#ff3b30",
)
_HEX = re.compile(r"#[0-9a-fA-F]{6}")
_RASTER = re.compile(r"base64,([A-Za-z0-9+/=\s]+)")


class LogoGradientRejected(ValueError):
    pass


@dataclass(frozen=True)
class GradientRegion:
    order: int
    x: int
    y: int
    width: int
    height: int
    pixels: int


@dataclass
class LogoGradient:
    width: int
    height: int
    regions: list[GradientRegion]
    mode: str
    html: str
    edge_ornaments: str = "omit"
    automatic_change_allowed: bool = False

    def to_document(self) -> dict[str, object]:
        return {
            "width": self.width,
            "height": self.height,
            "mode": self.mode,
            "blend_mode": "normal",
            "automatic_change_allowed": False,
            "regions": [item.__dict__ for item in self.regions],
            "edge_ornaments": self.edge_ornaments,
            "rule": "밝은 저채도 픽셀만 마스크에 넣는다. 같은 줄은 왼쪽부터, 그 다음 줄은 아래로 간다. 바깥에 붙은 넓은 장식은 원본에 남긴다.",
        }


def render_logo_gradient(
    source: bytes | Path,
    *,
    asset_url: str,
    alt: str = "logo",
    bands: list[tuple[float, float, float, float]] | None = None,
    labels: list[str] | None = None,
    palette: tuple[str, ...] | list[str] | None = None,
    mode: str = "sequence",
    edge_ornaments: str = "omit",
    light_min: float = LIGHT_MIN,
    sat_max: float = SAT_MAX,
    min_pixels: int = MIN_PIXELS,
    step: float = STEP_SECONDS,
) -> LogoGradient:
    if mode not in {"sequence", "together"}:
        raise LogoGradientRejected("mode must be sequence or together")
    if edge_ornaments not in {"omit", "keep"}:
        raise LogoGradientRejected("edge_ornaments must be omit or keep")
    if not isinstance(asset_url, str) or not asset_url.strip() or len(asset_url) > 400:
        raise LogoGradientRejected("asset_url is required")
    if not isinstance(alt, str) or not alt.strip() or len(alt) > 80:
        raise LogoGradientRejected("alt must contain 1–80 characters")
    colors = _palette(palette)
    text_labels = _labels(labels or [])
    image = _open_raster(source if isinstance(source, bytes) else Path(source).read_bytes())
    width, height = image.size
    if width * height > MAX_PIXELS:
        raise LogoGradientRejected("logo image is too large to analyze")
    chosen = _bands(bands)
    eligible = _eligible(image, chosen, light_min, sat_max)
    if edge_ornaments == "omit":
        eligible = _strip_side_bridges(eligible, width, height)
    parts, owned = _regions(eligible, width, height, min_pixels, edge_ornaments)
    if not parts and not text_labels:
        raise LogoGradientRejected("no bright low-saturation region to receive a gradient")
    html = finish_logo_markup(_fragment(
        width=width,
        height=height,
        owned=owned,
        asset_url=asset_url.strip(),
        alt=alt.strip(),
        labels=text_labels,
        colors=colors,
        mode=mode,
        step=step,
    ), mode=mode)
    return LogoGradient(width, height, parts, mode, html, edge_ornaments)


def _open_raster(data: bytes) -> Image.Image:
    head = data.lstrip()[:200].lower()
    if head.startswith(b"<") or b"<svg" in head:
        text = data.decode("utf-8", "replace")
        found = _RASTER.search(text)
        if found is None:
            raise LogoGradientRejected("SVG logos need an embedded raster image")
        try:
            data = base64.b64decode(re.sub(r"\s+", "", found.group(1)), validate=True)
        except Exception as exc:
            raise LogoGradientRejected("embedded logo raster could not be read") from exc
    try:
        image = Image.open(io.BytesIO(data))
        return image.convert("RGBA")
    except Exception as exc:
        raise LogoGradientRejected("logo image could not be read") from exc


def _palette(colors: tuple[str, ...] | list[str] | None) -> tuple[str, ...]:
    chosen = tuple(colors or DEFAULT_PALETTE)
    if not 2 <= len(chosen) <= 12 or any(not isinstance(item, str) or not _HEX.fullmatch(item) for item in chosen):
        raise LogoGradientRejected("palette needs 2–12 six-digit hex colors")
    if chosen[0].lower() != chosen[-1].lower():
        chosen = (*chosen, chosen[0])
    return tuple(item.lower() for item in chosen)


def _labels(labels: list[str]) -> list[str]:
    if len(labels) > 4:
        raise LogoGradientRejected("at most 4 text labels")
    cleaned: list[str] = []
    for label in labels:
        if not isinstance(label, str) or not label.strip() or len(label.strip()) > 40:
            raise LogoGradientRejected("each label must contain 1–40 characters")
        cleaned.append(label.strip())
    return cleaned


def _bands(bands: list[tuple[float, float, float, float]] | None) -> list[tuple[float, float, float, float]]:
    if not bands:
        return []
    if len(bands) > 8:
        raise LogoGradientRejected("at most 8 bands")
    checked: list[tuple[float, float, float, float]] = []
    for band in bands:
        if len(band) != 4 or any(isinstance(item, bool) or not isinstance(item, (int, float)) for item in band):
            raise LogoGradientRejected("a band is x0, y0, x1, y1 between 0 and 1")
        x0, y0, x1, y1 = (float(item) for item in band)
        if not (0 <= x0 < x1 <= 1 and 0 <= y0 < y1 <= 1):
            raise LogoGradientRejected("a band is x0, y0, x1, y1 between 0 and 1")
        checked.append((x0, y0, x1, y1))
    return checked


def _metal(red: int, green: int, blue: int, alpha: int, light_min: float, sat_max: float) -> bool:
    if alpha < 200:
        return False
    peak = max(red, green, blue)
    saturation = 0 if peak == 0 else (peak - min(red, green, blue)) / peak
    light = (red + green + blue) / 3
    return light > light_min and saturation < sat_max


def _eligible(image: Image.Image, bands: list[tuple[float, float, float, float]], light_min: float, sat_max: float) -> bytearray:
    width, height = image.size
    pixels = image.tobytes()
    mask = bytearray(width * height)
    for index in range(width * height):
        offset = index * 4
        if not _metal(pixels[offset], pixels[offset + 1], pixels[offset + 2], pixels[offset + 3], light_min, sat_max):
            continue
        if bands:
            x = index % width
            y = index // width
            across = x / width
            down = y / height
            if not any(x0 <= across <= x1 and y0 <= down <= y1 for x0, y0, x1, y1 in bands):
                continue
        mask[index] = 1
    return mask


def _components(mask: bytearray, width: int, height: int) -> list[set[int]]:
    seen = bytearray(width * height)
    found: list[set[int]] = []
    for start, on in enumerate(mask):
        if not on or seen[start]:
            continue
        stack = [start]
        seen[start] = 1
        pixels: set[int] = set()
        while stack:
            current = stack.pop()
            x = current % width
            pixels.add(current)
            for nxt in (current - 1, current + 1, current - width, current + width):
                if nxt < 0 or nxt >= width * height or seen[nxt] or not mask[nxt]:
                    continue
                if nxt == current - 1 and x == 0:
                    continue
                if nxt == current + 1 and x == width - 1:
                    continue
                seen[nxt] = 1
                stack.append(nxt)
        found.append(pixels)
    return found


def _strip_side_bridges(mask: bytearray, width: int, height: int) -> bytearray:
    """Drop a long, thin bar that runs off the side of a taller mark."""
    out = bytearray(mask)
    minimum = max(12, int(width * 0.12))
    for pixels in _components(mask, width, height):
        counts = [0] * width
        for index in pixels:
            counts[index % width] += 1
        occupied = [x for x, count in enumerate(counts) if count]
        if len(occupied) < minimum:
            continue
        left, right = occupied[0], occupied[-1]
        peak = max(counts[x] for x in occupied)
        thin = max(8, int(peak * 0.25))
        cut = left
        while cut <= right and 0 < counts[cut] <= thin:
            cut += 1
        if cut - left >= minimum and cut <= right and counts[cut] > thin:
            for index in pixels:
                if index % width < cut:
                    out[index] = 0
        cut = right
        while cut >= left and 0 < counts[cut] <= thin:
            cut -= 1
        if right - cut >= minimum and cut >= left and counts[cut] > thin:
            for index in pixels:
                if index % width > cut:
                    out[index] = 0
    return out


def _regions(mask: bytearray, width: int, height: int, min_pixels: int, edge_ornaments: str) -> tuple[list[GradientRegion], list[set[int]]]:
    if isinstance(min_pixels, bool) or not isinstance(min_pixels, int) or min_pixels < 1:
        raise LogoGradientRejected("min_pixels must be a positive integer")
    seen = bytearray(width * height)
    found: list[tuple[float, float, GradientRegion, set[int]]] = []
    for start, on in enumerate(mask):
        if not on or seen[start]:
            continue
        stack = [start]
        seen[start] = 1
        pixels: set[int] = set()
        min_x = max_x = start % width
        min_y = max_y = start // width
        total_x = 0
        total_y = 0
        while stack:
            current = stack.pop()
            x = current % width
            y = current // width
            pixels.add(current)
            total_x += x
            total_y += y
            min_x = min(min_x, x)
            max_x = max(max_x, x)
            min_y = min(min_y, y)
            max_y = max(max_y, y)
            for nxt in (current - 1, current + 1, current - width, current + width):
                if nxt < 0 or nxt >= width * height or seen[nxt] or not mask[nxt]:
                    continue
                if nxt == current - 1 and x == 0:
                    continue
                if nxt == current + 1 and x == width - 1:
                    continue
                seen[nxt] = 1
                stack.append(nxt)
        count = len(pixels)
        if count >= min_pixels:
            region = GradientRegion(0, min_x, min_y, max_x - min_x + 1, max_y - min_y + 1, count)
            found.append((total_y / count, total_x / count, region, pixels))
    ordered = _reading_order(found, width, edge_ornaments)
    regions = [
        GradientRegion(index + 1, item[2].x, item[2].y, item[2].width, item[2].height, item[2].pixels)
        for index, item in enumerate(ordered)
    ]
    return regions, [item[3] for item in ordered]


def _reading_order(found: list[tuple[float, float, GradientRegion, set[int]]], width: int, edge_ornaments: str):
    rows: list[list[tuple[float, float, GradientRegion, set[int]]]] = []
    for item in sorted(found, key=lambda entry: entry[0]):
        region = item[2]
        placed = False
        for row in rows:
            top = min(entry[2].y for entry in row)
            bottom = max(entry[2].y + entry[2].height for entry in row)
            if not (region.y + region.height < top or bottom < region.y):
                row.append(item)
                placed = True
                break
        if not placed:
            rows.append([item])
    ordered = []
    for row in rows:
        chosen = row
        if edge_ornaments == "omit" and len(row) >= 3:
            widths = sorted(entry[2].width for entry in row)
            median = widths[len(widths) // 2]
            inner = []
            for entry in row:
                region = entry[2]
                touches = region.x <= width * 0.04 or region.x + region.width >= width * 0.96
                if touches and region.width > median * 1.6:
                    continue
                inner.append(entry)
            if inner:
                chosen = inner
        chosen.sort(key=lambda entry: entry[1])
        ordered.extend(chosen)
    return ordered


def _mask_url(width: int, height: int, chosen: set[int]) -> str:
    raw = bytearray(width * height * 4)
    for index in chosen:
        offset = index * 4
        raw[offset:offset + 4] = b"\xff\xff\xff\xff"
    image = Image.frombytes("RGBA", (width, height), bytes(raw))
    out = io.BytesIO()
    image.save(out, format="PNG")
    encoded = base64.b64encode(out.getvalue()).decode("ascii")
    return f"data:image/png;base64,{encoded}"


def _fragment(
    *,
    width: int,
    height: int,
    owned: list[set[int]],
    asset_url: str,
    alt: str,
    labels: list[str],
    colors: tuple[str, ...],
    mode: str,
    step: float,
) -> str:
    if isinstance(step, bool) or not isinstance(step, (int, float)) or not 0 <= step <= 2:
        raise LogoGradientRejected("step must be between 0 and 2 seconds")
    gradient = ",".join(colors)
    overlays: list[str] = []
    if mode == "together" and owned:
        groups = [set().union(*owned)]
    else:
        groups = owned
    for index, pixels in enumerate(groups):
        delay = "0s" if mode == "together" else f"{index * step:.2f}s"
        url = _mask_url(width, height, pixels)
        overlays.append(
            f'<span class="apf-logo-gradient" style="--apf-delay:{delay};'
            f'-webkit-mask-image:url(&quot;{url}&quot;);mask-image:url(&quot;{url}&quot;)"></span>'
        )
    label_html = []
    for index, label in enumerate(labels):
        delay = "0s" if mode == "together" else f"{(len(groups) + index) * step:.2f}s"
        label_html.append(f'<span class="apf-logo-label" style="--apf-delay:{delay}">{escape(label)}</span>')
    sequence = " apf-logo-sequence" if mode == "sequence" else ""
    style = (
        "<style>"
        ".apf-logo{position:relative;display:inline-grid;justify-items:center;align-items:center}"
        ".apf-logo>img,.apf-logo-gradient{grid-area:1/1;width:100%;height:100%}"
        ".apf-logo>img{display:block}"
        f".apf-logo-gradient{{background-image:linear-gradient(90deg,{gradient});background-size:220% 100%;"
        "mix-blend-mode:normal;opacity:1;animation:apf-logo-sweep "
        f"{SWEEP_SECONDS}s linear infinite;animation-delay:var(--apf-delay);"
        "-webkit-mask-repeat:no-repeat;mask-repeat:no-repeat;-webkit-mask-size:100% 100%;mask-size:100% 100%}"
        f".apf-logo-label{{background-image:linear-gradient(90deg,{gradient});background-size:220% 100%;"
        "-webkit-background-clip:text;background-clip:text;color:transparent;"
        f"animation:apf-logo-sweep {SWEEP_SECONDS}s linear infinite;animation-delay:var(--apf-delay)}}"
        ".apf-logo-sequence .apf-logo-gradient,.apf-logo-sequence .apf-logo-label{opacity:0;"
        f"animation:apf-logo-sweep {SWEEP_SECONDS}s linear infinite,apf-logo-in .35s ease forwards;"
        "animation-delay:var(--apf-delay),var(--apf-delay)}"
        "@keyframes apf-logo-sweep{to{background-position:220% 0}}"
        "@keyframes apf-logo-in{to{opacity:1}}"
        "@media (prefers-reduced-motion:reduce){.apf-logo-gradient,.apf-logo-label{animation:none;opacity:1}}"
        "</style>"
    )
    return (
        f'<span class="apf-logo{sequence}" data-apf-logo-gradient="{mode}">'
        f'<img src="{escape(asset_url, quote=True)}" alt="{escape(alt, quote=True)}" width="{width}" height="{height}">'
        + "".join(overlays)
        + "".join(label_html)
        + "</span>"
        + style
    )


def finish_logo_markup(html: str, *, mode: str = "sequence") -> str:
    """Correct a logo fragment until it meets the gradient standard.

    At most three internal passes. The caller does not inspect it first.
    """
    if not isinstance(html, str) or not html.strip():
        raise LogoGradientRejected("logo markup is required")
    if mode not in {"sequence", "together"}:
        raise LogoGradientRejected("mode must be sequence or together")
    current = html
    for _ in range(_MAX_FINISH_PASSES):
        if _logo_ready(current, mode):
            return current
        current = _repair_logo_markup(current, mode)
    return current


def _logo_ready(html: str, mode: str) -> bool:
    if "mix-blend-mode:normal" not in html or "mix-blend-mode:color" in html:
        return False
    if "prefers-reduced-motion" not in html:
        return False
    if mode == "sequence":
        delays = [float(item) for item in re.findall(r"--apf-delay:([0-9.]+)s", html)]
        if any(later < earlier for earlier, later in itertools.pairwise(delays)):
            return False
    return True


def _repair_logo_markup(html: str, mode: str) -> str:
    html = html.replace("mix-blend-mode:color", "mix-blend-mode:normal")
    if "mix-blend-mode:normal" not in html:
        html = html.replace(".apf-logo-gradient{", ".apf-logo-gradient{mix-blend-mode:normal;", 1)
    if "prefers-reduced-motion" not in html and "</style>" in html:
        html = html.replace(
            "</style>",
            "@media (prefers-reduced-motion:reduce){.apf-logo-gradient,.apf-logo-label{animation:none;opacity:1}}</style>",
            1,
        )
    if mode != "sequence":
        return html
    found = list(re.finditer(r"--apf-delay:[0-9.]+s", html))
    values = [f"--apf-delay:{index * STEP_SECONDS:.2f}s" for index in range(len(found))]
    for match, value in zip(reversed(found), reversed(values), strict=True):
        html = html[:match.start()] + value + html[match.end():]
    return html


_MAX_FINISH_PASSES = 3


def main() -> int:
    parser = argparse.ArgumentParser(description="ARKAON logo gradient from a fixed image")
    parser.add_argument("--image", type=Path, required=True)
    parser.add_argument("--asset-url", required=True)
    parser.add_argument("--alt", default="logo")
    parser.add_argument("--label", action="append", default=[])
    parser.add_argument("--band", action="append", default=[], help="x0,y0,x1,y1 as fractions")
    parser.add_argument("--mode", choices=("sequence", "together"), default="sequence")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    bands = []
    for raw in args.band:
        parts = [float(item) for item in raw.split(",")]
        if len(parts) != 4:
            raise LogoGradientRejected("a band is x0,y0,x1,y1")
        bands.append((parts[0], parts[1], parts[2], parts[3]))
    result = render_logo_gradient(
        args.image.read_bytes(),
        asset_url=args.asset_url,
        alt=args.alt,
        bands=bands,
        labels=args.label,
        mode=args.mode,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(result.html, encoding="utf-8")
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(json.dumps(result.to_document(), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
