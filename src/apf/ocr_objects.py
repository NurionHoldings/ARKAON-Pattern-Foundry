"""OCR object records. Korean traineddata is not downloaded by this module."""
from __future__ import annotations

import re

PIN = {
    "engine_repository": "https://github.com/tesseract-ocr/tesseract",
    "engine_license": "Apache-2.0",
    "engine_license_blob": "d645695673349e3947e8e5ae42332d0ac3164cd7",
    "data_repository": "https://github.com/tesseract-ocr/tessdata",
    "data_commit": "ced78752cc61322fb554c280d13360b35b8684e4",
    "data_commit_date": "2024-03-09T10:04:25Z",
    "data_license_statement": "All data in the repository are licensed under the Apache-2.0 License, see file LICENSE.",
    "file": "kor.traineddata",
    "git_blob": "cc689b2b2569fdfadd68b55b3914f68c004f5253",
    "size_bytes": 15317715,
    "sha256": None,
    "operator_approved": False,
    "download_allowed": False,
}
REFUSAL = (
    "kor.traineddata stays unloaded. The tessdata README licenses every file in that "
    "repository under Apache-2.0, but this process has not hashed the file and the "
    "operator has not approved the download."
)


class OcrRefused(RuntimeError):
    pass


def approval_record() -> dict:
    return dict(PIN, refusal=REFUSAL, engine="unavailable", model=None)


def role_of(text: str) -> str:
    value = str(text or "").strip()
    if re.search(r"https?://", value):
        return "link"
    if re.search(r"01[016789]-\d{3,4}-\d{4}", value):
        return "contact"
    if "원" in value and re.search(r"\d", value):
        return "price"
    return "title"


def text_object(item: dict, *, engine: str) -> dict:
    text = str(item.get("text") or "").strip()
    if not text:
        raise ValueError("empty text")
    x, y, w, h = (int(item["x"]), int(item["y"]), int(item["w"]), int(item["h"]))
    if min(w, h) < 1 or x < 0 or y < 0:
        raise ValueError("invalid text box")
    confidence = item.get("confidence", 1)
    if not isinstance(confidence, (int, float)) or not 0 <= float(confidence) <= 1:
        raise ValueError("invalid confidence")
    return {
        "text": text,
        "x": x,
        "y": y,
        "w": w,
        "h": h,
        "size": h,
        "confidence": float(confidence),
        "role": role_of(text),
        "engine": engine,
        "model": None,
    }


def from_synthetic(items: list[dict]) -> list[dict]:
    """Build editor objects from supplied text. This does not read an image."""
    return [text_object(item, engine="synthetic") for item in items]


def recognize(data: bytes, traineddata_path: str | None = None) -> list[dict]:
    if not data:
        raise ValueError("invalid image size")
    if traineddata_path:
        raise OcrRefused("a traineddata path cannot bypass approval")
    if not PIN["operator_approved"] or not PIN["download_allowed"] or not PIN["sha256"]:
        raise OcrRefused(REFUSAL)
    raise OcrRefused("OCR runner is not connected")
