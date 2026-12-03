"""계층 유형은 복수 속성이다. 이미지 모델이 구분하지 못하는 유형은 확정하지 않는다."""

from __future__ import annotations

import re

from .type_review import plain_text

TAXONOMY: dict[str, dict[str, tuple[str, ...]]] = {
    "outerwear": {
        "bomber": (r"\bbomber\b", r"\bma-1\b", r"\bma1\b", "항공점퍼", "봄버"),
        "leather-jacket": (r"\bleather\b", "가죽"),
        "varsity": (r"\bvarsity\b", "바시티"),
        "denim-jacket": (r"\bdenim jacket\b", r"\bjeans jacket\b"),
        "coat": (r"\bcoat\b", r"\bovercoat\b", "코트"),
        "vest": (r"\bvest\b", "베스트"),
        "jacket": (r"\bjacket\b", "재킷"),
    },
    "tops": {
        "tee": (r"\bt-?shirts?\b", r"\btees?\b", "티셔츠"),
        "polo": (r"\bpolos?\b", "폴로"),
        "hoodie": (r"\bhoodies?\b", r"\bhooded\b", "후드"),
        "sweatshirt": (r"\bsweatshirts?\b", "스웨트"),
        "knit": (r"\bknits?\b", r"\bsweaters?\b", "니트"),
        "shirt": (r"(?<!t-)(?<!t )\bshirts?\b", "셔츠"),
    },
    "bottoms": {
        "cargo-pants": (r"\bcargo\b",),
        "denim-pants": (r"\bjeans\b",),
        "shorts": (r"\bshorts\b", "반바지"),
        "jogger": (r"\bjoggers?\b", "조거"),
    },
    "headwear": {
        "trucker": (r"\btrucker\b", "트러커"),
        "beanie": (r"\bbeanies?\b", "비니"),
        "bucket": (r"\bbucket\b", "버킷"),
        "ball-cap": (r"\bcaps?\b", "볼캡"),
        "hat": (r"\bhats?\b", "모자"),
    },
    "accessories": {
        "backpack": (r"\bbackpacks?\b", "백팩"),
        "bag": (r"\bbags?\b", "가방"),
    },
}
IMAGE_CONFIRMS = {
    "bomber": {"bomber"},
    "leather": {"leather-jacket"},
    "tee": {"tee"},
    "hoodie": {"hoodie"},
    "hat": {"hat"},
    "bag": {"bag"},
}
MODEL_COVERED = {name for names in IMAGE_CONFIRMS.values() for name in names}


def _hit(text: str, patterns: tuple[str, ...]) -> bool:
    for pattern in patterns:
        if pattern.startswith(("\\", "(?<!")):
            if re.search(pattern, text, flags=re.IGNORECASE):
                return True
        elif pattern.lower() in text.lower():
            return True
    return False


def subtypes_in(text: str) -> set[str]:
    found: set[str] = set()
    for group in TAXONOMY.values():
        for name, patterns in group.items():
            if _hit(text, patterns):
                found.add(name)
    if "tee" in found:
        found.discard("shirt")
    if "jacket" in found and {"bomber", "leather-jacket", "varsity", "denim-jacket", "coat", "vest"} & found:
        found.discard("jacket")
    if "hat" in found and {"trucker", "beanie", "bucket", "ball-cap"} & found:
        found.discard("hat")
    if "bag" in found and "backpack" in found:
        found.discard("bag")
    if "cargo-pants" in found and not re.search(r"\b(pants?|trousers?|shorts?)\b", text, flags=re.IGNORECASE):
        found.discard("cargo-pants")
    return found


def _group(name: str) -> str:
    for group, items in TAXONOMY.items():
        if name in items:
            return group
    return "other"


def _attributes(title: str, description: str, collection_text: str) -> dict[str, object]:
    blob = f"{title} {description} {collection_text}".lower()
    audience = [name for name, pattern in (
        ("women", r"\bwomens?\b|\bwomen\b"),
        ("men", r"\bmens?\b|\bmen\b"),
        ("kids", r"\bkids?\b|\bchildren\b"),
    ) if re.search(pattern, blob)]
    material = [name for name in ("leather", "denim", "nylon", "cotton", "wool") if re.search(rf"\b{name}\b", blob)]
    color = [name for name in ("black", "white", "red", "blue", "green", "navy", "brown", "grey", "gray", "pink") if re.search(rf"\b{name}\b", blob)]
    style = [name for name in ("vintage", "military", "racing", "classic", "limited") if re.search(rf"\b{name}\b", blob)]
    decoration = ["patch"] if re.search(r"\bpatches?\b|패치", blob) else []
    return {
        "audience": audience,
        "material": material or ["미확인"],
        "color": color or ["미확인"],
        "style": style,
        "decoration": decoration,
    }


def judge_taxonomy(
    *,
    title: str,
    description: str = "",
    collections: list[str] | None = None,
    product_type: str = "",
    image_families: list[str] | None = None,
) -> dict[str, object]:
    description = plain_text(description)
    collection_text = " ".join(collections or []) + " " + product_type
    sources = {
        "title": subtypes_in(title),
        "description": subtypes_in(description),
        "collection": subtypes_in(collection_text),
    }
    support = {name: [key for key, found in sources.items() if name in found] for name in set().union(*sources.values())}
    images = [name for name in (image_families or []) if name in IMAGE_CONFIRMS]
    image_set = set(images)
    confirmed: list[str] = []
    review: list[str] = []
    reasons: list[str] = []
    for name, keys in sorted(support.items()):
        if len(keys) < 2:
            review.append(name)
            continue
        if name not in MODEL_COVERED:
            review.append(name)
            reasons.append(f"{name}은 현재 이미지 모델이 구분하지 못해 확정하지 않습니다.")
            continue
        if len(image_set) != 1 or name not in IMAGE_CONFIRMS[next(iter(image_set))]:
            review.append(name)
            reasons.append("글의 유형과 사진의 유형이 같지 않아 확정하지 않습니다.")
            continue
        confirmed.append(name)
    if not support:
        status = "unclassified"
        reasons.append("분류 체계로 확인되지 않아 기타로 둡니다.")
    elif confirmed and not review:
        status = "confirmed"
        reasons.append("둘 이상의 글 근거와 사진 유형이 같습니다.")
    else:
        status = "needs_review"
        if not reasons:
            reasons.append("근거가 한곳이거나 유형이 여럿이라 검토가 필요합니다.")
    return {
        "version": "v2",
        "status": status,
        "groups": sorted({_group(name) for name in confirmed or review}),
        "subtypes": [{"group": _group(name), "name": name} for name in confirmed],
        "candidates": [{"group": _group(name), "name": name, "sources": support[name]} for name in sorted(support)],
        "imageFamilies": images,
        "attributes": _attributes(title, description, collection_text),
        "reasons": reasons,
        "operatorConfirmed": False,
        "accuracy": None,
        "catalogChanged": False,
        "appliedToRecommender": False,
    }


EXTRA_CANDIDATES = ("cargo-pants", "coat", "varsity", "polo", "beanie", "bucket", "backpack")


def expand_candidates(primary_family: str | None, extra_scores: dict[str, float]) -> dict[str, object]:
    ranked = sorted(extra_scores.items(), key=lambda item: (-float(item[1]), item[0]))
    return {
        "primaryFamily": primary_family,
        "extraCandidates": [
            {"name": name, "cosine": score, "probability": None}
            for name, score in ranked if name in EXTRA_CANDIDATES
        ][:4],
        "appliedToRecommender": False,
        "accuracy": None,
        "sameProduct": False,
    }


def compare_image_families(families: list[str]) -> dict[str, object]:
    names = [str(item) for item in families if item]
    if len(names) < 2:
        return {"checked": False, "agreement": "미확인", "conflict": None, "appliedToRecommender": False, "accuracy": None}
    unique = sorted(set(names))
    conflict = len(unique) > 1
    return {
        "checked": True,
        "agreement": "불일치" if conflict else "일치",
        "conflict": conflict,
        "families": unique,
        "appliedToRecommender": False,
        "accuracy": None,
    }
