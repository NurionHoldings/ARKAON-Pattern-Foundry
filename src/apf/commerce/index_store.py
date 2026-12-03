from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any

VECTOR_KEYS = ("clip", "fashion", "dino")
MAX_IMAGE_BYTES = 8 * 1024 * 1024
MAX_IMAGES = 12


def index_root() -> Path:
    return Path(os.getenv("ARKAON_COMMERCE_INDEX_DIR", "state/commerce-index"))


def _platform_dir(root: Path, platform_id: str) -> Path:
    digest = hashlib.sha256(platform_id.encode()).hexdigest()
    return root / digest


def _product_path(root: Path, platform_id: str, product_id: str) -> Path:
    digest = hashlib.sha256(product_id.encode()).hexdigest()
    return _platform_dir(root, platform_id) / "products" / f"{digest}.json"


def _image_path(root: Path, platform_id: str, image_sha: str) -> Path:
    return _platform_dir(root, platform_id) / "images" / f"{image_sha}.json"


def _read(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def _write(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    temporary.replace(path)


def cached_image(root: Path, platform_id: str, image_sha: str, fingerprint: str) -> bool:
    current = _read(_image_path(root, platform_id, image_sha))
    return bool(current and current.get("fingerprint") == fingerprint and current.get("sha256") == image_sha)


def remember_image(
    root: Path,
    platform_id: str,
    image_sha: str,
    fingerprint: str,
    features: dict[str, Any],
) -> str:
    path = _image_path(root, platform_id, image_sha)
    current = _read(path)
    if current and current.get("fingerprint") == fingerprint and current.get("sha256") == image_sha:
        return "skipped"
    stored = {key: value for key, value in features.items() if key not in {"sameProduct", "purchasable"}}
    stored.update({"sha256": image_sha, "fingerprint": fingerprint})
    _write(path, stored)
    return "stored"


def remember_product(
    root: Path,
    platform_id: str,
    product_id: str,
    *,
    title: str,
    product_type: str,
    collections: list[str],
    slots: list[str],
    image_shas: list[str],
    failures: list[dict[str, str]],
) -> None:
    _write(_product_path(root, platform_id, product_id), {
        "productId": product_id,
        "title": title,
        "productType": product_type,
        "collections": collections,
        "slots": slots,
        "images": image_shas,
        "failures": failures,
    })


def _products(root: Path, platform_id: str) -> list[dict[str, Any]]:
    folder = _platform_dir(root, platform_id) / "products"
    if not folder.is_dir():
        return []
    return [json.loads(path.read_text(encoding="utf-8")) for path in sorted(folder.glob("*.json"))]


def status(root: Path, platform_id: str) -> dict[str, object]:
    products = _products(root, platform_id)
    image_dir = _platform_dir(root, platform_id) / "images"
    files = list(image_dir.glob("*.json")) if image_dir.is_dir() else []
    failures = sum(len(item.get("failures") or []) for item in products)
    return {
        "products": len(products),
        "images": len(files),
        "failures": failures,
        "diskBytes": sum(path.stat().st_size for path in files),
        "vectorsPublic": False,
    }


def _best(root: Path, platform_id: str, image_shas: list[str], query: dict[str, list[float]]) -> dict[str, float] | None:
    from .vision import cosine

    best: dict[str, float] | None = None
    for image_sha in image_shas:
        record = _read(_image_path(root, platform_id, image_sha))
        if not record:
            continue
        scores = {
            key: cosine(query[key], record[key])
            for key in VECTOR_KEYS
            if key in query and isinstance(record.get(key), list)
        }
        if len(scores) != len(VECTOR_KEYS):
            continue
        if best is None or scores["fashion"] > best["fashion"]:
            best = scores
    return best


def read_product(root: Path, platform_id: str, product_id: str) -> dict[str, Any] | None:
    return _read(_product_path(root, platform_id, product_id))


def save_taxonomy_v2(root: Path, platform_id: str, product_id: str, review: dict[str, Any]) -> None:
    path = _product_path(root, platform_id, product_id)
    current = _read(path)
    if current is None:
        raise KeyError(product_id)
    current["taxonomyV2"] = review
    _write(path, current)


def save_type_review(root: Path, platform_id: str, product_id: str, review: dict[str, Any]) -> None:
    path = _product_path(root, platform_id, product_id)
    current = _read(path)
    if current is None:
        raise KeyError(product_id)
    current["typeReview"] = review
    _write(path, current)


def search_index(
    root: Path,
    platform_id: str,
    *,
    title: str,
    query: dict[str, list[float]],
    approved: list[str],
    limit: int = 4,
    query_image_sha: str | None = None,
) -> dict[str, object]:
    from .engine import families

    left = families(title)
    proposals = []
    blocked = []
    untyped = []
    same_file = []
    if not left:
        return {
            "proposals": [],
            "blocked": [],
            "untyped": [],
            "sameFileExcluded": 0,
            "independent": True,
            "published": False,
            "customerVisible": False,
            "sameProduct": False,
            "autoMatch": False,
            "reason": "상품 유형이 확인되지 않아 대응 상품을 제안하지 않습니다.",
        }
    for product in _products(root, platform_id):
        handle = str(product.get("productId", ""))
        images = list(product.get("images") or [])
        if query_image_sha and query_image_sha in images:
            same_file.append(handle)
            continue
        review = product.get("typeReview") if isinstance(product.get("typeReview"), dict) else None
        if review:
            if review.get("status") != "confirmed" or not review.get("family"):
                untyped.append(handle)
                continue
            other = {str(review["family"])}
        else:
            other = families(f"{product.get('title', '')} {product.get('productType', '')}")
        if not other:
            untyped.append(handle)
            continue
        if left.isdisjoint(other):
            blocked.append(handle)
            continue
        scores = _best(root, platform_id, list(product.get("images") or []), query)
        if scores is None:
            continue
        proposals.append({
            "handle": handle,
            "scores": scores,
            "displayOrder": "fashion-clip-cosine",
            "basis": "operator-approved" if handle in approved else "same-family-display-order",
            "collections": product.get("collections") or [],
            "slots": product.get("slots") or [],
            "sameProduct": False,
            "purchasable": False,
            "licenseProof": False,
            "approved": handle in approved,
        })
    proposals.sort(key=lambda item: (0 if item["approved"] else 1, -item["scores"]["fashion"], item["handle"]))
    chosen = proposals[:limit]
    for item in chosen:
        item.pop("approved", None)
    return {
        "proposals": chosen,
        "blockedCount": len(blocked),
        "untypedCount": len(untyped),
        "sameFileExcluded": len(same_file),
        "independent": not chosen,
        "published": False,
        "customerVisible": False,
        "sameProduct": False,
        "autoMatch": bool(chosen),
        "autoLayout": False,
        "identityThreshold": None,
        "scoreMeaning": "모델별 코사인입니다. 정확도나 확률이 아닙니다.",
        "reason": "같은 유형 안에서 표시 순서를 정했습니다. 점수는 같은 상품이나 라이선스 증명이 아닙니다." if chosen else "적합한 대응 상품이 없습니다.",
    }
