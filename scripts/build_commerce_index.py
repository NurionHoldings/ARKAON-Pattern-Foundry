"""카탈로그 이미지를 플랫폼별 로컬 인덱스로 만든다. 벡터 파일은 저장소에 넣지 않는다."""

from __future__ import annotations

import argparse
import hashlib
import json
import time
from pathlib import Path

from apf.commerce.index_store import (
    cached_image,
    index_root,
    remember_image,
    remember_product,
    status,
)
from apf.commerce.vision import index_features, model_fingerprint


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
    fingerprint = model_fingerprint()
    started = time.perf_counter()
    stored = skipped = failed = missing = 0
    products = 0
    for product in catalog["products"]:
        products += 1
        shas: list[str] = []
        failures: list[dict[str, str]] = []
        for image in product.get("images") or []:
            relative = str(image.get("list") or "").lstrip("/")
            path = public / relative
            if not relative or not path.is_file():
                missing += 1
                failures.append({"reason": "이미지 파일이 없습니다."})
                continue
            data = path.read_bytes()
            actual = hashlib.sha256(data).hexdigest()
            if cached_image(root, args.platform, actual, fingerprint):
                skipped += 1
                shas.append(actual)
                continue
            try:
                features = index_features(data, product.get("title") or "")
                remember_image(root, args.platform, actual, fingerprint, features)
                stored += 1
                shas.append(actual)
            except (OSError, RuntimeError, ValueError) as exc:
                failed += 1
                failures.append({"reason": str(exc)})
        collections = []
        for item in product.get("categories") or []:
            if isinstance(item, dict) and item.get("handle"):
                collections.append(str(item["handle"]))
        handle = str(product.get("handle") or product.get("id"))
        remember_product(
            root, args.platform, handle, title=str(product.get("title") or ""),
            product_type=str(product.get("productType") or ""), collections=collections,
            slots=[f"product:{handle}", *[f"collection:{name}" for name in collections]],
            image_shas=shas, failures=failures,
        )
        if products % 20 == 0:
            print(f"products {products} stored {stored} skipped {skipped} failed {failed}", flush=True)
    elapsed = round(time.perf_counter() - started, 1)
    summary = {
        "platformId": args.platform,
        "products": products,
        "stored": stored,
        "skipped": skipped,
        "failed": failed,
        "missing": missing,
        "seconds": elapsed,
        "index": status(root, args.platform),
        "vectorsCommitted": False,
        "domesticClothingPhotos": "0/35",
        "accuracy": None,
        "dhashReplaced": False,
    }
    Path(args.summary).write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("INDEX_BUILD_DONE", summary["index"])


if __name__ == "__main__":
    main()
