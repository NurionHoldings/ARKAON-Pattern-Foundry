"""Offline image operations; no external provider or network access."""
from __future__ import annotations

import re
from collections import deque
from io import BytesIO

from PIL import Image, ImageEnhance, ImageOps

MAX_BYTES = 12_000_000
MAX_PIXELS = 4_000_000
MAX_RESTORE_AREA = 0.12
CAPABILITIES = (
    {"id": "단색 배경 제거", "engine": "pillow", "params": []},
    {"id": "밝게", "engine": "pillow", "params": []},
    {"id": "대비", "engine": "pillow", "params": []},
    {"id": "흑백", "engine": "pillow", "params": []},
    {"id": "회전", "engine": "pillow", "params": ["degrees"]},
    {"id": "크기 조정", "engine": "pillow", "params": ["width", "height"]},
    {"id": "선택 영역 밝게", "engine": "pillow", "params": ["region"]},
    {"id": "배경색 변경", "engine": "pillow", "params": ["color"]},
    {"id": "문자 영역 복원", "engine": "opencv", "params": ["region", "explicit"], "ocr": False, "automatic": False},
)


def decode_image(data: bytes) -> Image.Image:
    if not data or len(data) > MAX_BYTES:
        raise ValueError("invalid image size")
    with Image.open(BytesIO(data), formats=["PNG", "JPEG", "WEBP"]) as source:
        if source.width * source.height > MAX_PIXELS:
            raise ValueError("pixel limit exceeded")
        return ImageOps.exif_transpose(source).convert("RGBA")


def removal_mask(image: Image.Image, tolerance: int = 24) -> bytearray:
    """Mark edge-connected pixels similar to the top-left corner. This does not edit the image."""
    if not 0 <= tolerance <= 60:
        raise ValueError("invalid tolerance")
    result = image.convert("RGBA")
    w, h = result.size
    if w * h > MAX_PIXELS:
        raise ValueError("pixel limit exceeded")
    pixels = result.load()
    reference = pixels[0, 0][:3]
    seen = bytearray(w * h)
    mask = bytearray(w * h)
    queue = deque()

    def visit(x: int, y: int) -> None:
        index = y * w + x
        if seen[index]:
            return
        seen[index] = 1
        pixel = pixels[x, y]
        if max(abs(pixel[i] - reference[i]) for i in range(3)) <= tolerance:
            mask[index] = 1
            queue.append((x, y))

    for x in range(w):
        visit(x, 0)
        visit(x, h - 1)
    for y in range(h):
        visit(0, y)
        visit(w - 1, y)
    while queue:
        x, y = queue.popleft()
        for nx, ny in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
            if 0 <= nx < w and 0 <= ny < h:
                visit(nx, ny)
    return mask


def assess_removal(image: Image.Image, tolerance: int = 24, protected: dict | None = None) -> dict:
    """Decide whether automatic removal would eat the product. This is a rule, not a model."""
    mask = removal_mask(image, tolerance)
    w, h = image.size
    box = max(1, int(min(w, h) * 0.2))
    left = max(0, w // 2 - box // 2)
    top = max(0, h // 2 - box // 2)
    center_hits = 0
    for y in range(top, min(h, top + box)):
        row = y * w
        center_hits += sum(mask[row + x] for x in range(left, min(w, left + box)))
    suspected = center_hits > (box * box) * 0.25
    reason = "center" if suspected else ""
    if protected:
        x, y, pw, ph = region_box(image, protected)
        for py in range(y, y + ph):
            row = py * w
            if any(mask[row + px] for px in range(x, x + pw)):
                suspected = True
                reason = "protected"
                break
    return {
        "mask": mask,
        "suspected": suspected,
        "reason": reason,
        "removed": sum(mask),
        "center_hits": center_hits,
        "engine": "rule",
        "model": None,
    }


def preview_background_removal(image: Image.Image, tolerance: int = 24, protected: dict | None = None) -> tuple[Image.Image, dict]:
    """Show the pixels that would be removed without changing the source."""
    plan = assess_removal(image, tolerance, protected)
    preview = image.convert("RGBA").copy()
    pixels = preview.load()
    w = preview.width
    for index, flagged in enumerate(plan["mask"]):
        if not flagged:
            continue
        x, y = index % w, index // w
        red, green, blue, alpha = pixels[x, y]
        pixels[x, y] = (min(255, red + 80), green // 3, blue // 3, alpha)
    summary = {key: value for key, value in plan.items() if key != "mask"}
    return preview, summary


def remove_uniform_background(image: Image.Image, tolerance: int = 24, protected: dict | None = None) -> Image.Image:
    """Remove the planned background, or stop when the product would be damaged."""
    plan = assess_removal(image, tolerance, protected)
    if plan["suspected"]:
        raise ValueError("background removal stopped")
    result = image.convert("RGBA")
    pixels = result.load()
    w = result.width
    for index, flagged in enumerate(plan["mask"]):
        if flagged:
            x, y = index % w, index // w
            pixel = pixels[x, y]
            pixels[x, y] = (*pixel[:3], 0)
    return result


def capabilities() -> list[dict[str, object]]:
    return [dict(item) for item in CAPABILITIES]


def region_box(image: Image.Image, region: dict) -> tuple[int, int, int, int]:
    x, y, w, h = (int(region["x"]), int(region["y"]), int(region["w"]), int(region["h"]))
    if min(w, h) < 1 or x < 0 or y < 0 or x + w > image.width or y + h > image.height:
        raise ValueError("invalid region")
    return x, y, w, h


def parse_color(value: str) -> str:
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", value or ""):
        raise ValueError("invalid color")
    return value


def restore_text_region(image: Image.Image, region: dict) -> Image.Image:
    """Fill a rectangle from its surrounding pixels. This is not OCR."""
    import cv2
    import numpy as np

    x, y, w, h = region_box(image, region)
    source = np.array(image.convert("RGBA"))
    bgr = cv2.cvtColor(source, cv2.COLOR_RGBA2BGR)
    mask = np.zeros(bgr.shape[:2], np.uint8)
    mask[y:y + h, x:x + w] = 255
    filled = cv2.inpaint(bgr, mask, 3, cv2.INPAINT_TELEA)
    merged = cv2.cvtColor(filled, cv2.COLOR_BGR2RGBA)
    merged[:, :, 3] = source[:, :, 3]
    return Image.fromarray(merged)


def apply_instruction(image: Image.Image, request: dict) -> Image.Image:
    command = str(request.get("instruction") or "").strip()
    if command == "단색 배경 제거":
        image = remove_uniform_background(image, protected=request.get("protected"))
    elif command == "밝게":
        image = ImageEnhance.Brightness(image).enhance(1.1)
    elif command in {"대비", "선명하게"}:
        image = ImageEnhance.Contrast(image).enhance(1.15)
    elif command == "흑백":
        alpha = image.getchannel("A")
        image = ImageOps.grayscale(image).convert("RGBA")
        image.putalpha(alpha)
    elif command in {"흰색 배경 적용", "배경색 변경"}:
        color = "white" if command == "흰색 배경 적용" else parse_color(str(request.get("color")))
        image = Image.alpha_composite(Image.new("RGBA", image.size, color), image)
    elif command == "회전":
        degrees = int(request.get("degrees", 90))
        turns = {90: Image.Transpose.ROTATE_270, 180: Image.Transpose.ROTATE_180, 270: Image.Transpose.ROTATE_90}
        if degrees not in turns:
            raise ValueError("invalid rotation")
        image = image.transpose(turns[degrees])
    elif command == "크기 조정":
        width, height = int(request["width"]), int(request["height"])
        if min(width, height) < 1 or width * height > MAX_PIXELS:
            raise ValueError("invalid size")
        image = image.resize((width, height), Image.Resampling.LANCZOS)
    elif command == "선택 영역 밝게":
        x, y, w, h = region_box(image, request["region"])
        crop = ImageEnhance.Brightness(image.crop((x, y, x + w, y + h))).enhance(1.25)
        image.paste(crop, (x, y))
    elif command == "문자 영역 복원":
        if request.get("explicit") is not True:
            raise ValueError("text restore requires an explicit region")
        x, y, w, h = region_box(image, request["region"])
        if w * h > image.width * image.height * MAX_RESTORE_AREA:
            raise ValueError("text restore covers the product")
        if request.get("protected"):
            px, py, pw, ph = region_box(image, request["protected"])
            if x < px + pw and px < x + w and y < py + ph and py < y + h:
                raise ValueError("protected region")
        restored = restore_text_region(image, request["region"])
        output = image.copy()
        output.paste(restored.crop((x, y, x + w, y + h)), (x, y))
        image = output
    else:
        raise ValueError("unsupported instruction; generative provider unavailable")
    if image.width * image.height > MAX_PIXELS:
        raise ValueError("pixel limit exceeded")
    return image


def encode_png(image: Image.Image) -> bytes:
    output = BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()


def execute_request(data: bytes, request: dict) -> bytes:
    return encode_png(apply_instruction(decode_image(data), request))


def execute(data: bytes, instruction: str) -> bytes:
    """Execute a single allowlisted Korean instruction, never guess intent."""
    return execute_request(data, {"instruction": instruction})
