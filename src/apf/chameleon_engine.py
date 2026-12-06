"""Isolated preview variants. This module does not edit a live site or start a browser."""
from __future__ import annotations

import html
import shutil
import tempfile
from hashlib import sha256
from html.parser import HTMLParser
from pathlib import Path

ORIGIN = (
    "<main data-brand=\"arkaon\" data-route=\"preview\">"
    "<h1>시험 상품</h1>"
    "<p>시험 본문</p>"
    "<a href=\"https://example.com/item\">안내</a>"
    "</main>"
)
SECOND_SOURCE = (
    "<main data-brand=\"arkaon\" data-route=\"preview\">"
    "<h1>시험 안내문</h1>"
    "<p>두 번째 본문</p>"
    "<a href=\"https://example.org/notice\">자세히 보기</a>"
    "</main>"
)
TOKENS = (
    {"name": "day", "accent": "#14532d", "layout": "stack"},
    {"name": "night", "accent": "#052e16", "layout": "stack"},
    {"name": "compact", "accent": "#14532d", "layout": "compact"},
    {"name": "wide", "accent": "#14532d", "layout": "wide"},
)


class ChameleonError(ValueError):
    pass


def snapshot(document: str) -> str:
    return sha256(document.encode("utf-8")).hexdigest()


def vary(document: str, token: dict) -> str:
    if token not in TOKENS:
        raise ChameleonError("token is not allowed")
    if "<script" in document or "payment" in document or "password" in document:
        raise ChameleonError("protected content cannot be varied")
    style = f"accent:{token['accent']};layout:{token['layout']}"
    return document.replace("<main ", f"<main data-variant=\"{token['name']}\" style=\"{style}\" ", 1)


def invariants(origin: str, variant: str) -> None:
    for required in ("시험 상품", "https://example.com/item", "data-brand=\"arkaon\"", "data-route=\"preview\""):
        if required not in variant:
            raise ChameleonError("an invariant changed")
    if "<script" in variant or origin == variant:
        raise ChameleonError("variant is not a safe visible change")


def rehearse(document: str = ORIGIN) -> dict:
    """Try four isolated variants, roll back on failure, then return to the original hash."""
    origin_hash = snapshot(document)
    variants = []
    try:
        for token in TOKENS:
            variant = vary(document, token)
            invariants(document, variant)
            variants.append({"name": token["name"], "reason": token["layout"], "hash": snapshot(variant)})
    except ChameleonError:
        return {
            "execution": "isolated",
            "delivery": "mock",
            "rolled_back": True,
            "returned": snapshot(document) == origin_hash,
            "origin": origin_hash,
            "variants": variants,
        }
    return {
        "execution": "isolated",
        "delivery": "mock",
        "rolled_back": False,
        "returned": snapshot(document) == origin_hash,
        "origin": origin_hash,
        "variants": variants,
    }


SURFACES = {
    "day": ("#f8fafc", "#14532d"),
    "night": ("#052e16", "#ecfdf5"),
    "compact": ("#f8fafc", "#14532d"),
    "wide": ("#f8fafc", "#14532d"),
}


def _channel(value: int) -> float:
    color = value / 255
    return color / 12.92 if color <= 0.04045 else ((color + 0.055) / 1.055) ** 2.4


def contrast_ratio(background: str, text: str) -> float:
    def luminance(color: str) -> float:
        red, green, blue = (int(color[index:index + 2], 16) for index in (1, 3, 5))
        return 0.2126 * _channel(red) + 0.7152 * _channel(green) + 0.0722 * _channel(blue)

    lighter, darker = sorted((luminance(background), luminance(text)))
    return (darker + 0.05) / (lighter + 0.05)


class _SourceParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.brand = ""
        self.title = ""
        self.body = ""
        self.href = ""
        self.link_text = ""
        self.rejected = False
        self._tag = ""
        self._href = ""
        self._capture = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "script":
            self.rejected = True
        attr = {key: value or "" for key, value in attrs}
        if tag == "main" and attr.get("data-brand"):
            self.brand = attr["data-brand"].strip()
        if tag == "a" and attr.get("href", "").startswith("https://"):
            self._href = attr["href"].strip()
            self._tag = "a"
            self._capture = ""
        elif tag in {"h1", "p"}:
            self._tag = tag
            self._capture = ""
        else:
            self._tag = ""

    def handle_data(self, data: str) -> None:
        if self._tag:
            self._capture += data

    def handle_endtag(self, tag: str) -> None:
        text = " ".join(self._capture.split())
        if tag == "h1" and self._tag == "h1" and text and not self.title:
            self.title = text
        elif tag == "p" and self._tag == "p" and text and not self.body:
            self.body = text
        elif tag == "a" and self._tag == "a" and text and self._href and not self.href:
            self.href = self._href
            self.link_text = text
        self._tag = ""
        self._capture = ""
        self._href = ""


def source_facts(source: str) -> dict | None:
    """Read title, body, link, link text, and brand. A missing field is not replaced."""
    if "<script" in source.lower() or "payment" in source.lower() or "password" in source.lower():
        return None
    parser = _SourceParser()
    try:
        parser.feed(source)
        parser.close()
    except Exception:
        return None
    if parser.rejected or not all((parser.title, parser.body, parser.href, parser.link_text, parser.brand)):
        return None
    return {
        "title": parser.title,
        "body": parser.body,
        "href": parser.href,
        "link_text": parser.link_text,
        "brand": parser.brand,
    }


def _esc(value: str) -> str:
    return html.escape(value, quote=True)


def document_html(token: dict | None = None, facts: dict | None = None) -> str:
    """Build one isolated preview page from the source facts."""
    if not facts:
        raise ChameleonError("source facts are required")
    name = "origin" if token is None else str(token["name"])
    layout = "stack" if token is None else str(token["layout"])
    background, text = SURFACES[name if token is not None else "day"]
    direction = "row" if layout == "wide" else "column"
    width = "360px" if layout == "compact" else "720px"
    return f"""<!DOCTYPE html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{_esc(facts['title'])}</title>
<style>
body {{ margin: 0; background: {background}; color: {text}; font-family: sans-serif; }}
main {{ display: flex; flex-direction: {direction}; gap: 16px; max-width: {width}; padding: 24px; }}
a {{ color: {text}; min-height: 44px; }}
@media (max-width: 700px) {{ main {{ flex-direction: column; }} }}
@media (min-width: 960px) {{ main {{ flex-direction: row; gap: 24px; }} }}
</style>
</head>
<body>
<main data-brand="{_esc(facts['brand'])}" data-route="preview" data-variant="{_esc(name)}">
<h1>{_esc(facts['title'])}</h1>
<p>{_esc(facts['body'])}</p>
<a href="{_esc(facts['href'])}">{_esc(facts['link_text'])}</a>
</main>
</body>
</html>
"""


def render_isolated(directory: Path, source: str = ORIGIN) -> dict:
    """Write preview files in a caller-supplied directory and restore that directory's origin on failure."""
    if not directory.is_dir():
        raise ChameleonError("preview directory is missing")
    origin_path = directory / "origin.html"
    before = origin_path.read_bytes() if origin_path.is_file() else None
    names = [token["name"] for token in TOKENS]
    protected = "<script" in source or "payment" in source.lower() or "password" in source.lower()
    facts = None if protected else source_facts(source)
    preexisting = {name for name in names if (directory / f"variant-{name}.html").is_file()}
    if facts is None or protected:
        return {
            "execution": "isolated",
            "delivery": "held" if not protected else "isolated-file",
            "held": not protected,
            "rolled_back": protected,
            "returned": origin_path.read_bytes() == before if before is not None else not origin_path.exists(),
            "variants": [],
            "design_score": None,
            "design_observation": None,
            "content_preserved": False,
        }
    variants = []
    created: list[str] = []
    origin_created = False
    try:
        for token in TOKENS:
            if token["name"] in preexisting:
                raise ChameleonError("an existing variant would be overwritten")
            page = document_html(token, facts)
            for required in (_esc(facts["title"]), _esc(facts["body"]), _esc(facts["href"]), _esc(facts["link_text"]), f"data-brand=\"{_esc(facts['brand'])}\""):
                if required not in page:
                    raise ChameleonError("source content was not preserved")
            background, text = SURFACES[token["name"]]
            if contrast_ratio(background, text) < 4.5:
                raise ChameleonError("contrast failed")
            if "@media (max-width: 700px)" not in page or "@media (min-width: 960px)" not in page:
                raise ChameleonError("viewport css is missing")
            target = directory / f"variant-{token['name']}.html"
            try:
                target.write_text(page, encoding="utf-8")
            except OSError:
                target.unlink(missing_ok=True)
                raise
            created.append(token["name"])
            variants.append({
                "name": token["name"],
                "hash": snapshot(page),
                "contrast": round(contrast_ratio(background, text), 2),
                "content_preserved": True,
                "design_score": None,
            })
        if before is None:
            origin_path.write_text(document_html(facts=facts), encoding="utf-8")
            origin_created = True
            before = origin_path.read_bytes()
    except (ChameleonError, OSError):
        for name in created:
            (directory / f"variant-{name}.html").unlink(missing_ok=True)
        if origin_created:
            origin_path.unlink(missing_ok=True)
        elif before is not None and origin_path.is_file():
            origin_path.write_bytes(before)
        unchanged = origin_path.read_bytes() == before if before is not None and origin_path.is_file() else not origin_path.exists()
        return {
            "execution": "isolated",
            "delivery": "isolated-file",
            "rolled_back": True,
            "returned": unchanged,
            "variants": [],
            "design_score": None,
            "design_observation": None,
            "content_preserved": False,
        }
    return {
        "execution": "isolated",
        "delivery": "isolated-file",
        "rolled_back": False,
        "returned": origin_path.read_bytes() == before,
        "origin_hash": snapshot(origin_path.read_text(encoding="utf-8")),
        "variants": variants,
        "design_score": None,
        "design_observation": "contrast and viewport rules were checked separately from content preservation",
        "content_preserved": True,
        "mobile_rule": True,
        "desktop_rule": True,
    }


def publish_isolated(source: str, public_dir: Path) -> dict:
    """Render in a unique temporary directory and copy only after the checks pass."""
    staging = Path(tempfile.mkdtemp(prefix="arkaon-chameleon-"))
    result: dict = {"published": False, "staging_removed": False}
    try:
        result = render_isolated(staging, source)
        result["published"] = False
        result["staging_removed"] = False
        if result.get("held") or result.get("rolled_back") or not result.get("variants"):
            return result
        names = ["origin.html", *[f"variant-{token['name']}.html" for token in TOKENS]]
        if any((public_dir / name).exists() for name in names):
            result["published"] = False
            result["reason"] = "an existing preview would be overwritten"
            return result
        public_dir.mkdir(parents=True, exist_ok=True)
        written: list[Path] = []
        try:
            for name in names:
                target = public_dir / name
                target.write_bytes((staging / name).read_bytes())
                written.append(target)
        except OSError:
            for path in written:
                path.unlink(missing_ok=True)
            result["published"] = False
            result["rolled_back"] = True
            return result
        result["published"] = True
        return result
    finally:
        shutil.rmtree(staging, ignore_errors=True)
        result["staging_removed"] = not staging.exists()
