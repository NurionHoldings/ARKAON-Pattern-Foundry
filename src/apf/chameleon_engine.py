"""Isolated preview variants. This module does not edit a live site or start a browser."""
from __future__ import annotations

from hashlib import sha256
from pathlib import Path

ORIGIN = (
    "<main data-brand=\"arkaon\" data-route=\"preview\">"
    "<h1>시험 상품</h1>"
    "<a href=\"https://example.com/item\">안내</a>"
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


def source_facts(source: str) -> dict | None:
    """Read the caller's own title, link, and brand. A missing field is not replaced."""
    import re
    title = re.search(r"<h1>([^<]+)</h1>", source)
    link = re.search(r'href="(https://[^"]+)"', source)
    brand = re.search(r'data-brand="([^"]+)"', source)
    if not (title and link and brand):
        return None
    return {"title": title.group(1), "href": link.group(1), "brand": brand.group(1)}


def document_html(token: dict | None = None, facts: dict | None = None) -> str:
    """Build one isolated preview page from the source facts."""
    facts = facts or {"title": "시험 상품", "href": "https://example.com/item", "brand": "arkaon"}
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
<title>시험 상품</title>
<style>
body {{ margin: 0; background: {background}; color: {text}; font-family: sans-serif; }}
main {{ display: flex; flex-direction: {direction}; gap: 16px; max-width: {width}; padding: 24px; }}
a {{ color: {text}; min-height: 44px; }}
@media (max-width: 700px) {{ main {{ flex-direction: column; }} }}
@media (min-width: 960px) {{ main {{ flex-direction: row; gap: 24px; }} }}
</style>
</head>
<body>
<main data-brand="{facts['brand']}" data-route="preview" data-variant="{name}">
<h1>{facts['title']}</h1>
<a href="{facts['href']}">안내</a>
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
    if facts is None and not protected:
        return {
            "execution": "isolated",
            "delivery": "held",
            "held": True,
            "rolled_back": False,
            "returned": origin_path.read_bytes() == before if before is not None else not origin_path.exists(),
            "variants": [],
            "design_score": None,
            "content_preserved": False,
        }
    if before is None:
        origin_path.write_text(document_html(facts=facts), encoding="utf-8")
        before = origin_path.read_bytes()
    variants = []
    created: list[str] = []
    try:
        if protected or facts is None:
            raise ChameleonError("protected content cannot be varied")
        for token in TOKENS:
            if token["name"] in preexisting:
                raise ChameleonError("an existing variant would be overwritten")
            page = document_html(token, facts)
            for required in (facts["title"], facts["href"], f"data-brand=\"{facts['brand']}\""):
                if required not in page:
                    raise ChameleonError("source content was not preserved")
            background, text = SURFACES[token["name"]]
            if contrast_ratio(background, text) < 4.5:
                raise ChameleonError("contrast failed")
            if "@media (max-width: 700px)" not in page or "@media (min-width: 960px)" not in page:
                raise ChameleonError("viewport css is missing")
            (directory / f"variant-{token['name']}.html").write_text(page, encoding="utf-8")
            created.append(token["name"])
            variants.append({"name": token["name"], "hash": snapshot(page), "contrast": round(contrast_ratio(background, text), 2), "content_preserved": True})
    except ChameleonError:
        for name in created:
            (directory / f"variant-{name}.html").unlink(missing_ok=True)
        if before is not None:
            origin_path.write_bytes(before)
        return {
            "execution": "isolated",
            "delivery": "isolated-file",
            "rolled_back": True,
            "returned": origin_path.read_bytes() == before,
            "variants": [],
            "design_score": None,
        }
    return {
        "execution": "isolated",
        "delivery": "isolated-file",
        "rolled_back": False,
        "returned": origin_path.read_bytes() == before,
        "origin_hash": snapshot(origin_path.read_text(encoding="utf-8")),
        "variants": variants,
        "design_score": None,
        "mobile_rule": True,
        "desktop_rule": True,
    }
