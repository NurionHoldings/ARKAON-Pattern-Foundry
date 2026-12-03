"""저장된 이미지 유형과 상품 글을 비교한다. 원본 카탈로그와 벡터는 바꾸지 않는다."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from html import unescape
from pathlib import Path

from apf.commerce.engine import families
from apf.commerce.index_store import index_root, read_product, save_type_review
from apf.commerce.type_review import judge_type


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("catalog")
    parser.add_argument("public_root")
    parser.add_argument("--platform", default="topgunkorea")
    parser.add_argument("--summary", required=True)
    args = parser.parse_args()
    catalog = json.loads(Path(args.catalog).read_text(encoding="utf-8"))
    public = Path(args.public_root)
    root = index_root()
    counts = {"confirmed": 0, "needs_review": 0, "unknown": 0}
    previously_untyped = {"confirmed": 0, "needs_review": 0, "unknown": 0}
    title_typed = 0
    rows = []
    for product in catalog["products"]:
        title = str(product.get("title") or "")
        had_title_type = bool(families(f"{title} {product.get('productType') or ''}"))
        if had_title_type:
            title_typed += 1
        families_seen = []
        for image in product.get("images") or []:
            relative = str(image.get("list") or "").lstrip("/")
            path = public / relative
            if not path.is_file():
                continue
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            folder = hashlib.sha256(args.platform.encode()).hexdigest()
            record_path = root / folder / "images" / f"{digest}.json"
            if not record_path.is_file():
                continue
            record = json.loads(record_path.read_text(encoding="utf-8"))
            if record.get("family"):
                families_seen.append(str(record["family"]))
        description = re.sub(r"<[^>]+>", " ", unescape(str(product.get("descriptionHtml") or "")))
        collections = [str(item.get("handle")) for item in product.get("categories") or [] if isinstance(item, dict)]
        review = judge_type(
            title=title,
            description=description,
            collections=collections,
            product_type=str(product.get("productType") or ""),
            image_families=families_seen,
        )
        handle = str(product.get("handle") or product.get("id"))
        if read_product(root, args.platform, handle) is not None:
            save_type_review(root, args.platform, handle, review)
        counts[str(review["status"])] += 1
        if not had_title_type:
            previously_untyped[str(review["status"])] += 1
        rows.append({
            "productId": handle,
            "status": review["status"],
            "family": review["family"],
            "candidates": review["candidates"],
            "reasons": review["reasons"],
        })
    summary = {
        "products": len(catalog["products"]),
        "titleTyped": title_typed,
        "previouslyUntyped": previously_untyped,
        "counts": counts,
        "confirmationRate": round(counts["confirmed"] / len(catalog["products"]), 4),
        "accuracy": None,
        "catalogChanged": False,
        "vectorsCommitted": False,
        "rows": rows,
    }
    Path(args.summary).write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("TYPE_REVIEW_DONE", counts)


if __name__ == "__main__":
    main()
