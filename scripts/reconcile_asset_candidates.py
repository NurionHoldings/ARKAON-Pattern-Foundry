"""Compare existing candidates with an explicitly approved closed catalog (no ledger writes)."""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from apf.asset_dna import AssetDNAError, exclusion, reparse_or_symlink
from apf.asset_reconcile import reconcile
from apf.asset_survey import load_catalog_snapshot


def _ordinary(path: Path, *, exists: bool) -> None:
    if not path.is_absolute() or ".." in path.parts or exclusion("/".join(path.parts[1:])):
        raise AssetDNAError("NON_PROTECTED_ABSOLUTE_REVIEW_PATH_REQUIRED")
    for entry in (path, *path.parents) if exists else path.parents:
        if reparse_or_symlink(entry.lstat()):
            raise AssetDNAError("REPARSE_REVIEW_PATH")
    if exists and (not path.is_file() or path.lstat().st_nlink != 1):
        raise AssetDNAError("SINGLE_LINK_REVIEW_FILE_REQUIRED")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("candidates", "approved_closed_catalog", "new_review_json"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    try:
        _ordinary(args.candidates, exists=True)
        _ordinary(args.approved_closed_catalog, exists=True)
        _ordinary(args.new_review_json, exists=False)
        rows = load_catalog_snapshot(args.approved_closed_catalog)
        result = reconcile(json.loads(args.candidates.read_text(encoding="utf-8")), rows)
        with args.new_review_json.open("x", encoding="utf-8") as file:
            json.dump(result, file, ensure_ascii=False, indent=2)
        print(json.dumps({"summary": result["summary"], "unmeasured": len(result["catalog_paths_not_measured"]),
                          "operating_ledger_changed": False}))
    except (OSError, ValueError, KeyError) as error:
        parser.exit(1, f"Read-only reconciliation refused: {error}\n")


if __name__ == "__main__":
    main()
