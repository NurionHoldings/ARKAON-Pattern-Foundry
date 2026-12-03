"""V2 유형은 별도 기록이다. 기존 추천 엔진과 원본 카탈로그는 바꾸지 않는다."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from html import unescape
from pathlib import Path

from apf.commerce.index_store import index_root, read_product, save_taxonomy_v2
from apf.commerce.taxonomy import judge_taxonomy


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("catalog")
    parser.add_argument("public_root")
    parser.add_argument("--platform", default="topgunkorea")
    parser.add_argument("--previous", required=True)
    parser.add_argument("--summary", required=True)
    args = parser.parse_args()
    catalog = json.loads(Path(args.catalog).read_text(encoding="utf-8"))
    previous = {row["productId"]: row["status"] for row in json.loads(Path(args.previous).read_text(encoding="utf-8"))["rows"]}
    public = Path(args.public_root)
    root = index_root()
    counts = {"confirmed": 0, "needs_review": 0, "unclassified": 0}
    previous_groups = {"confirmed": {"confirmed": 0, "needs_review": 0, "unclassified": 0}, "needs_review": {"confirmed": 0, "needs_review": 0, "unclassified": 0}}
    rows = []
    for product in catalog["products"]:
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
        handle = str(product.get("handle") or product.get("id"))
        review = judge_taxonomy(
            title=str(product.get("title") or ""),
            description=re.sub(r"<[^>]+>", " ", unescape(str(product.get("descriptionHtml") or ""))),
            collections=[str(item.get("handle")) for item in product.get("categories") or [] if isinstance(item, dict)],
            product_type=str(product.get("productType") or ""),
            image_families=families_seen,
        )
        if read_product(root, args.platform, handle) is not None:
            save_taxonomy_v2(root, args.platform, handle, review)
        status = str(review["status"])
        counts[status] += 1
        old = previous.get(handle)
        if old in previous_groups:
            previous_groups[old][status] += 1
        rows.append({
            "productId": handle,
            "title": product.get("title"),
            "image": ((product.get("images") or [{}])[0] or {}).get("list"),
            "collections": [str(item.get("handle")) for item in product.get("categories") or [] if isinstance(item, dict)],
            "status": status,
            "groups": review["groups"],
            "subtypes": review["subtypes"],
            "candidates": review["candidates"],
            "imageFamilies": review["imageFamilies"],
            "attributes": review["attributes"],
            "reasons": review["reasons"],
            "previousStatus": old,
        })
    summary = {
        "version": "v2",
        "products": len(rows),
        "counts": counts,
        "previous": previous_groups,
        "confirmationRate": round(counts["confirmed"] / len(rows), 4) if rows else None,
        "accuracy": None,
        "catalogChanged": False,
        "appliedToRecommender": False,
        "rows": rows,
    }
    Path(args.summary).write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("TAXONOMY_V2_DONE", counts)


if __name__ == "__main__":
    main()
