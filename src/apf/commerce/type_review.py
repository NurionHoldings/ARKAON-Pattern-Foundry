"""상품 유형은 글과 이미지가 맞을 때만 확정한다. 모델 점수만으로 유형을 확정하지 않는다."""

from __future__ import annotations

import re
from html import unescape

from .engine import RULES, families

STATUSES = {"confirmed", "needs_review", "unknown"}


def plain_text(value: str) -> str:
    return re.sub(r"<[^>]+>", " ", unescape(value or ""))


def judge_type(
    *,
    title: str,
    description: str = "",
    collections: list[str] | None = None,
    product_type: str = "",
    image_families: list[str] | None = None,
) -> dict[str, object]:
    text = {
        "title": sorted(families(title)),
        "description": sorted(families(plain_text(description))),
        "collection": sorted(families(" ".join(collections or []) + " " + product_type)),
    }
    text_families = sorted({name for names in text.values() for name in names})
    images = [name for name in (image_families or []) if name in RULES]
    image_set = sorted(set(images))
    image_conflict = len(image_set) > 1
    image_family = image_set[0] if len(image_set) == 1 else None
    candidates = sorted(set(text_families) | set(image_set))
    status = "unknown"
    family = None
    reasons: list[str] = []
    if len(text_families) == 1 and image_family == text_families[0] and not image_conflict:
        status = "confirmed"
        family = text_families[0]
        reasons.append("상품 정보의 유형과 사진의 유형이 같습니다.")
    elif text_families and (image_conflict or (image_family and image_family not in text_families) or len(text_families) > 1):
        status = "needs_review"
        reasons.append("상품 정보와 사진의 유형이 다르거나 유형이 여러 개입니다.")
    elif len(text_families) == 1 and not images:
        status = "needs_review"
        reasons.append("글에는 유형이 있으나 사진 교차 검증이 없습니다.")
    elif not text_families and image_family and not image_conflict:
        status = "needs_review"
        reasons.append("사진에서만 유형 후보가 보여 확정하지 않습니다.")
    elif image_conflict:
        status = "needs_review"
        reasons.append("사진마다 유형이 다릅니다.")
    else:
        reasons.append("여섯 유형으로 확인되지 않아 확정하지 않습니다.")
    return {
        "status": status,
        "family": family,
        "candidates": candidates,
        "textFamilies": text,
        "imageFamilies": images,
        "reasons": reasons,
        "operatorConfirmed": False,
        "accuracy": None,
        "catalogChanged": False,
        "appliedToPublic": False,
    }


def operator_type(review: dict[str, object], *, status: str, family: str | None, note: str) -> dict[str, object]:
    if status not in STATUSES:
        raise ValueError("유형 상태는 확정, 검토 필요, 미확인만 가능합니다.")
    if status == "confirmed" and family not in RULES:
        raise ValueError("확정할 유형이 없습니다.")
    updated = dict(review)
    updated.update({
        "status": status,
        "family": family if status == "confirmed" else None,
        "operatorConfirmed": True,
        "operatorNote": note,
        "accuracy": None,
        "catalogChanged": False,
        "appliedToPublic": False,
    })
    return updated


def input_conflict(title: str, image_family: str | None) -> dict[str, object] | None:
    text = families(title)
    if not text or not image_family or image_family in text:
        return None
    return {
        "conflict": True,
        "autoMatch": False,
        "autoLayout": False,
        "operatorReview": True,
        "manualRegistration": True,
        "proposals": [],
        "published": False,
        "customerVisible": False,
        "sameProduct": False,
        "purchasable": False,
        "licenseProof": False,
        "identityThreshold": None,
        "accuracy": None,
        "titleFamilies": sorted(text),
        "imageFamily": image_family,
        "reason": "입력된 상품 유형과 이미지 분석 결과가 일치하지 않습니다. 상품정보를 확인해 주세요.",
    }
