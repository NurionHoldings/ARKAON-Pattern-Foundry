"""MobileSAM adapter. This module never downloads a weight file."""
from __future__ import annotations

import hashlib
from pathlib import Path

from PIL import Image

from apf.image_engine import decode_image

PIN = {
    "name": "MobileSAM",
    "repository": "https://github.com/ChaoningZhang/MobileSAM",
    "commit": "f706ad9c4eb7f219c00d9050e46328518ffb65d2",
    "commit_date": "2026-05-05T11:00:12Z",
    "source_license": "Apache-2.0",
    "weight_file": "weights/mobile_sam.pt",
    "git_blob": "7ef2d090979fd9853adf17b7a99c8b94a1c5a6a7",
    "size_bytes": 40728226,
    "weight_statement": "The model is licensed under the Apache 2.0 license.",
    "weight_statement_path": "app/README.md",
    "sha256": None,
    "operator_approved": False,
    "download_allowed": False,
}
REFUSAL = (
    "MobileSAM stays unloaded. The repository LICENSE is Apache-2.0 and app/README.md "
    "says the model uses that license, but the file bytes have not been hashed here "
    "and the operator has not approved the download."
)


class SeparationRefused(RuntimeError):
    pass


def approval_record() -> dict:
    return dict(PIN, refusal=REFUSAL, engine="unavailable", model=None)


def validate_image(data: bytes) -> Image.Image:
    image = decode_image(data)
    if min(image.size) < 8:
        raise ValueError("image is too small")
    return image


def assess_mask(image: Image.Image, mask: bytes | bytearray) -> dict:
    """Treat a supplied mask like the rule guard. This does not infer a mask."""
    width, height = image.size
    if len(mask) != width * height:
        raise ValueError("mask size does not match the image")
    if any(value not in (0, 1) for value in mask):
        raise ValueError("mask values must be 0 or 1")
    box = max(1, int(min(width, height) * 0.2))
    left = max(0, width // 2 - box // 2)
    top = max(0, height // 2 - box // 2)
    center_hits = 0
    for y in range(top, min(height, top + box)):
        row = y * width
        center_hits += sum(mask[row + x] for x in range(left, min(width, left + box)))
    suspected = center_hits > (box * box) * 0.25
    return {
        "suspected": suspected,
        "reason": "center" if suspected else "",
        "removed": sum(mask),
        "center_hits": center_hits,
        "engine": "mask-guard",
        "model": None,
    }


def preview_mask(image: Image.Image, mask: bytes | bytearray) -> tuple[Image.Image, dict]:
    plan = assess_mask(image, mask)
    preview = image.convert("RGBA").copy()
    pixels = preview.load()
    for index, flagged in enumerate(mask):
        if not flagged:
            continue
        x, y = index % preview.width, index // preview.width
        red, green, blue, alpha = pixels[x, y]
        pixels[x, y] = (min(255, red + 80), green // 3, blue // 3, alpha)
    return preview, plan


def separate(data: bytes, weight_path: str | None = None) -> dict:
    """Refuse until the operator approves a hashed weight. Never fetch the file."""
    validate_image(data)
    if not PIN["operator_approved"] or not PIN["download_allowed"] or not PIN["sha256"]:
        if weight_path:
            raise SeparationRefused("a weight path cannot bypass approval")
        raise SeparationRefused(REFUSAL)
    path = Path(weight_path or "")
    if not path.is_file() or path.stat().st_size != PIN["size_bytes"]:
        raise SeparationRefused("approved weight file is missing or the wrong size")
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if digest != PIN["sha256"]:
        raise SeparationRefused("approved weight hash does not match")
    raise SeparationRefused("inference runner is not connected")
