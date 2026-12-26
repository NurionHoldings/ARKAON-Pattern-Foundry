from __future__ import annotations

import hashlib
import io

RULES = {
    "bomber": ["bomber", "ma-1", "ma1", "항공점퍼", "봄버"],
    "leather": ["leather", "가죽"],
    "tee": ["t-shirt", "tshirt", "티셔츠"],
    "hoodie": ["hoodie", "후드"],
    "hat": ["hat", "cap", "모자"],
    "bag": ["bag", "가방", "백팩"],
}


def families(text: str) -> set[str]:
    lowered = text.lower()
    return {name for name, words in RULES.items() if any(word in lowered for word in words)}


def inspect_bytes(data: bytes) -> dict[str, object]:
    if not data:
        raise ValueError("빈 파일은 분석하지 않습니다.")
    digest = hashlib.sha256(data).hexdigest()
    result: dict[str, object] = {
        "sha256": digest,
        "byteSize": len(data),
        "pixelsSeen": False,
        "visionModelExecuted": False,
    }
    try:
        from PIL import Image, ImageOps
    except ImportError:
        result["decoder"] = "없음"
        return result
    try:
        image = ImageOps.exif_transpose(Image.open(io.BytesIO(data)))
        image.load()
    except Exception as exc:
        raise ValueError("이미지로 확인할 수 없습니다.") from exc
    result.update({
        "pixelsSeen": True,
        "format": image.format,
        "width": image.width,
        "height": image.height,
        "decoder": "pillow",
    })
    return result


def classify_text(title: str, collections: list[dict[str, str]]) -> dict[str, object]:
    found = families(title)
    handles = []
    for item in collections:
        handle = item.get("handle", "")
        blob = f"{handle} {item.get('title', '')}".lower()
        if any(word in blob for name in found for word in RULES[name]):
            handles.append(handle)
    return {
        "handles": handles,
        "uncertain": not handles,
        "imageClassificationComplete": False,
        "accuracy": None,
        "basis": "caller-collections" if collections else "no-collection-list",
        "visionModelExecuted": False,
    }


def match_candidates(
    title: str, candidates: list[dict[str, str]], *, limit: int = 4,
) -> dict[str, object]:
    left = families(title)
    proposals = []
    blocked = []
    for item in candidates:
        other = families(f"{item.get('title', '')} {item.get('productType', '')}")
        handle = item.get("handle", "")
        if left and other and left.isdisjoint(other):
            blocked.append(handle)
            continue
        if not other or not left or left.isdisjoint(other):
            continue
        proposals.append({"handle": handle, "basis": "catalog-text"})
        if len(proposals) == limit:
            break
    return {
        "proposals": proposals,
        "blocked": blocked,
        "independent": not proposals,
        "visionModelExecuted": False,
    }


def _near_white(rgb: tuple[int, int, int]) -> bool:
    return min(rgb) >= 245 and max(rgb) - min(rgb) <= 12


def process_image(data: bytes) -> dict[str, object]:
    try:
        from PIL import Image, ImageOps
    except ImportError as exc:
        raise RuntimeError("이미지 편집 라이브러리가 설치되어 있지 않습니다.") from exc
    inspected = inspect_bytes(data)
    image = ImageOps.exif_transpose(Image.open(io.BytesIO(data))).convert("RGB")
    if image.width < 64 or image.height < 64:
        raise ValueError("해상도가 낮아 편집하지 않습니다.")
    source_center = image.getpixel((image.width // 2, image.height // 2))
    pixels = image.load()
    width, height = image.size
    seen: set[tuple[int, int]] = set()
    queue = [(x, 0) for x in range(width)] + [(x, height - 1) for x in range(width)]
    queue += [(0, y) for y in range(height)] + [(width - 1, y) for y in range(height)]
    background: list[tuple[int, int]] = []
    while queue:
        x, y = queue.pop()
        if (x, y) in seen or x < 0 or y < 0 or x >= width or y >= height:
            continue
        seen.add((x, y))
        if pixels is None or not _near_white(pixels[x, y]):
            continue
        background.append((x, y))
        queue.extend(((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)))
    removed = False
    total = width * height
    remaining = (total - len(background)) / total
    if 0.08 <= remaining and len(background) / total <= 0.92:
        for x, y in background:
            if pixels is not None:
                pixels[x, y] = (247, 247, 245)
        removed = True
    fitted = image.copy()
    fitted.thumbnail((1120, 1520), Image.Resampling.LANCZOS)
    canvas = Image.new("RGB", (1200, 1600), (247, 247, 245))
    offset = ((1200 - fitted.width) // 2, (1600 - fitted.height) // 2)
    canvas.paste(fitted, offset)
    center = canvas.getpixel((offset[0] + fitted.width // 2, offset[1] + fitted.height // 2))
    if center != source_center:
        raise ValueError("중심 색이 바뀌어 편집 결과를 폐기합니다.")
    webp = io.BytesIO()
    canvas.save(webp, format="WEBP", quality=90, method=6)
    thumb = fitted.copy()
    thumb.thumbnail((400, 534), Image.Resampling.LANCZOS)
    thumb_bytes = io.BytesIO()
    thumb.save(thumb_bytes, format="WEBP", quality=90, method=6)
    processed = webp.getvalue()
    thumbnail = thumb_bytes.getvalue()
    return {
        "originalSha256": inspected["sha256"],
        "processedSha256": hashlib.sha256(processed).hexdigest(),
        "thumbnailSha256": hashlib.sha256(thumbnail).hexdigest(),
        "backgroundRemoved": removed,
        "colorSampleUnchanged": True,
        "visionModelExecuted": False,
        "bytes": len(processed),
    }
