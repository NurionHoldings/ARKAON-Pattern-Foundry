"""Offline image operations; no external provider or network access."""
from __future__ import annotations

from collections import deque
from io import BytesIO

from PIL import Image, ImageEnhance, ImageOps

MAX_BYTES = 12_000_000
MAX_PIXELS = 4_000_000


def decode_image(data: bytes) -> Image.Image:
    if not data or len(data) > MAX_BYTES:
        raise ValueError("invalid image size")
    with Image.open(BytesIO(data), formats=["PNG", "JPEG", "WEBP"]) as source:
        if source.width * source.height > MAX_PIXELS:
            raise ValueError("pixel limit exceeded")
        return ImageOps.exif_transpose(source).convert("RGBA")


def remove_uniform_background(image: Image.Image, tolerance: int = 24) -> Image.Image:
    """Remove only edge-connected pixels similar to the top-left corner."""
    if not 0 <= tolerance <= 60:
        raise ValueError("invalid tolerance")
    result = image.convert("RGBA")
    w, h = result.size
    if w * h > MAX_PIXELS:
        raise ValueError("pixel limit exceeded")
    pixels = result.load()
    reference = pixels[0, 0][:3]
    seen = bytearray(w * h)
    queue = deque()

    def visit(x: int, y: int) -> None:
        index = y * w + x
        if seen[index]:
            return
        seen[index] = 1
        pixel = pixels[x, y]
        if max(abs(pixel[i] - reference[i]) for i in range(3)) <= tolerance:
            pixels[x, y] = (*pixel[:3], 0)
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
    return result


def execute(data: bytes, instruction: str) -> bytes:
    """Execute a single allowlisted Korean instruction, never guess intent."""
    image = decode_image(data)
    command = instruction.strip()
    if command == "단색 배경 제거":
        image = remove_uniform_background(image)
    elif command == "밝게":
        image = ImageEnhance.Brightness(image).enhance(1.1)
    elif command == "선명하게":
        image = ImageEnhance.Contrast(image).enhance(1.15)
    elif command == "흑백":
        alpha = image.getchannel("A")
        image = ImageOps.grayscale(image).convert("RGBA")
        image.putalpha(alpha)
    elif command == "흰색 배경 적용":
        background = Image.new("RGBA", image.size, "white")
        image = Image.alpha_composite(background, image)
    else:
        raise ValueError("unsupported instruction; generative provider unavailable")
    output = BytesIO()
    image.save(output, format="PNG")
    return output.getvalue()
