"""Emit candidate-only inventory for the project roots in an approved manifest."""
from __future__ import annotations

import argparse
import subprocess
from pathlib import Path

from apf.asset_survey import survey_manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("approved_manifest", type=Path)
    parser.add_argument("new_candidate_json", type=Path)
    args = parser.parse_args()
    try:
        result = survey_manifest(args.approved_manifest, args.new_candidate_json)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        parser.exit(1, f"Inventory not published: {error}\n")
    print(f"Review-only candidate inventory: {len(result['projects'])} approved project root(s)")


if __name__ == "__main__":
    main()
