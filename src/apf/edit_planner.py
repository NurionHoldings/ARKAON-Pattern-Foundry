"""Rule-based edit plans. This is not a generative model and makes no network call."""
from __future__ import annotations

import base64
from io import BytesIO

from PIL import Image

from apf.image_engine import apply_instruction, decode_image, encode_png

ALLOWED = {
    "단색 배경 제거",
    "밝게",
    "대비",
    "흑백",
    "회전",
    "크기 조정",
    "선택 영역 밝게",
    "배경색 변경",
    "문자 영역 복원",
}
NOTICE = "규칙으로 기존 기능을 조합했습니다. 생성형 모델이 아닙니다."


def center_region(width: int, height: int) -> dict[str, int]:
    box_w = max(1, width // 2)
    box_h = max(1, height // 2)
    return {"x": (width - box_w) // 2, "y": (height - box_h) // 2, "w": box_w, "h": box_h}


def analyze(image: Image.Image) -> dict[str, float | int]:
    """Measure brightness, contrast, and saturation on a small copy."""
    scale = min(1.0, 96 / max(image.size))
    sample = image.resize((max(1, round(image.width * scale)), max(1, round(image.height * scale))))
    raw = sample.convert("RGB").tobytes()
    pixels = [raw[index:index + 3] for index in range(0, len(raw), 3)]
    luminance = []
    saturation = []
    for red, green, blue in pixels:
        luminance.append(0.2126 * red + 0.7152 * green + 0.0722 * blue)
        peak = max(red, green, blue)
        saturation.append(0 if peak == 0 else (peak - min(red, green, blue)) / peak)
    mean = sum(luminance) / len(luminance)
    variance = sum((value - mean) ** 2 for value in luminance) / len(luminance)
    return {
        "brightness": round(mean, 2),
        "contrast": round(variance ** 0.5, 2),
        "saturation": round(sum(saturation) / len(saturation), 4),
        "samples": len(pixels),
    }


def drafts(width: int, height: int, request: str) -> tuple[list[dict], list[str]]:
    text = (request or "").strip()[:200]
    refused = []
    if any(word in text for word in ("생성", "그려", "사물 제거", "인공지능")):
        refused.append("요청에 기존 9개 기능 밖의 표현이 있어 그 부분은 실행하지 않습니다.")
    if "분리" in text or "누끼" in text:
        refused.append("MobileSAM 가중치는 승인 전이라 객체 분리를 실행하지 않습니다.")
    if "글자 인식" in text or "OCR" in text.upper() or "읽어" in text:
        refused.append("한글 학습 데이터는 승인 전이라 문자 인식을 실행하지 않습니다.")
    asked = []
    if "밝" in text:
        asked.append({"instruction": "밝게"})
    if "대비" in text or "선명" in text:
        asked.append({"instruction": "대비"})
    if "흑백" in text or "모노" in text:
        asked.append({"instruction": "흑백"})
    if "배경" in text and "색" in text:
        asked.append({"instruction": "배경색 변경", "color": "#1b1512"})
    elif "배경" in text:
        asked.append({"instruction": "단색 배경 제거"})
    if "돌" in text or "회전" in text:
        asked.append({"instruction": "회전", "degrees": 90})
    if "글자" in text or "문자" in text:
        refused.append("문자 영역 복원은 자동으로 실행하지 않습니다. 지정한 작은 영역만 따로 적용합니다.")
    region = center_region(width, height)
    signatures = {
        "자연형": [{"instruction": "밝게"}],
        "고급형": [{"instruction": "대비"}],
        "강조형": [{"instruction": "대비"}, {"instruction": "선택 영역 밝게", "region": region}],
    }
    made = []
    for name, signature in signatures.items():
        made.append({
            "id": name,
            "engine": "rule",
            "steps": asked + signature,
        })
    return made, refused


def _scale_step(step: dict, scale_x: float, scale_y: float, width: int, height: int) -> dict:
    copied = dict(step)
    if "region" in step:
        region = step["region"]
        x = max(0, min(width - 1, round(region["x"] * scale_x)))
        y = max(0, min(height - 1, round(region["y"] * scale_y)))
        box_w = max(1, min(width - x, round(region["w"] * scale_x)))
        box_h = max(1, min(height - y, round(region["h"] * scale_y)))
        copied["region"] = {"x": x, "y": y, "w": box_w, "h": box_h}
    return copied


def execute_steps(data: bytes, steps: list[dict]) -> bytes:
    if not steps:
        raise ValueError("empty plan")
    current = decode_image(data)
    for step in steps:
        if step.get("instruction") not in ALLOWED:
            raise ValueError("unsupported instruction; generative provider unavailable")
        current = apply_instruction(current, step)
    return encode_png(current)


def preview_drafts(data: bytes, request: str) -> dict:
    image = decode_image(data)
    made, refused = drafts(image.width, image.height, request)
    scale = min(1.0, 220 / max(image.size))
    preview = image.resize((max(1, round(image.width * scale)), max(1, round(image.height * scale))))
    preview_bytes = encode_png(preview)
    drafts_out = []
    for draft in made:
        scaled = [_scale_step(step, scale, scale, preview.width, preview.height) for step in draft["steps"]]
        try:
            rendered = execute_steps(preview_bytes, scaled)
        except ValueError as error:
            refused.append(f"{draft['id']}: {error}")
            continue
        drafts_out.append({
            "id": draft["id"],
            "engine": "rule",
            "steps": draft["steps"],
            "preview_png_base64": base64.b64encode(rendered).decode("ascii"),
        })
    return {
        "engine": "rule",
        "model": None,
        "notice": NOTICE,
        "analysis": analyze(image),
        "refused": refused,
        "drafts": drafts_out,
    }


def region_mean(image: Image.Image, region: dict) -> tuple[int, int, int]:
    crop = image.crop((region["x"], region["y"], region["x"] + region["w"], region["y"] + region["h"]))
    raw = crop.convert("RGB").tobytes()
    count = len(raw) // 3
    return (
        round(sum(raw[0::3]) / count),
        round(sum(raw[1::3]) / count),
        round(sum(raw[2::3]) / count),
    )


def load_png(data: bytes) -> Image.Image:
    return Image.open(BytesIO(data))
