"""Operator-run ARKAON Remote Control V1: receive-only transport and local evidence previews."""
from __future__ import annotations

import argparse
import json
import os
import subprocess
from pathlib import Path

from apf.asset_dna import reparse_or_symlink
from apf.asset_survey import load_catalog_snapshot
from apf.development_watch import ConditionalCommentReader
from apf.local_management import management_snapshot
from apf.remote_control import inventory_summary, local_status, receive, track_serial


def _intake_path() -> Path:
    directory = Path(os.environ["LOCALAPPDATA"]) / "ARKAON" / "remote-intake-v1"
    if not directory.is_absolute() or ".." in directory.parts:
        raise ValueError("LOCAL_INTAKE_PATH_REQUIRED")
    for path in (*reversed(directory.parents), directory):
        if not path.exists() and not path.is_symlink():
            path.mkdir()
        if reparse_or_symlink(path.lstat()) or not path.is_dir():
            raise ValueError("LOCAL_INTAKE_PATH_REPARSE")
    queue = directory / "queue.json"
    if (queue.exists() or queue.is_symlink()) and (
        reparse_or_symlink(queue.lstat()) or not queue.is_file() or queue.stat().st_nlink != 1
    ):
        raise ValueError("LOCAL_INTAKE_QUEUE_UNSAFE")
    return queue


def _preflight() -> dict:
    powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    script = Path(__file__).with_name("windows-native-preflight.ps1").resolve()
    result = subprocess.run(
        [str(powershell), "-NoProfile", "-NonInteractive", "-File", str(script)],
        check=True, capture_output=True, timeout=30,
    )
    return json.loads(result.stdout)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("receive-once")
    actions.add_parser("local-status")
    survey = actions.add_parser("asset-summary")
    survey.add_argument("approved_candidate_json", type=Path)
    track = actions.add_parser("track-serial")
    track.add_argument("approved_closed_snapshot", type=Path)
    track.add_argument("approved_project")
    track.add_argument("serial")
    manage = actions.add_parser("management-preview")
    manage.add_argument("local_intake_snapshot", type=Path)
    manage.add_argument("local_candidate_inventory", type=Path)
    manage.add_argument("local_project_evidence", type=Path)
    manage.add_argument("--native-preview", type=Path)
    args = parser.parse_args()
    try:
        if args.action == "receive-once":
            comments, _ = ConditionalCommentReader().read()
            result = receive(_intake_path(), comments)
        elif args.action == "local-status":
            result = local_status(_preflight())
        elif args.action == "asset-summary":
            result = inventory_summary(json.loads(args.approved_candidate_json.read_text(encoding="utf-8")))
        elif args.action == "management-preview":
            def read_snapshot(path: Path) -> dict:
                if (not path.is_absolute() or ".." in path.parts
                        or any(reparse_or_symlink(item.lstat()) for item in (path, *path.parents))
                        or path.stat().st_nlink != 1 or path.stat().st_size > 32 * 1024**2):
                    raise ValueError("ORDINARY_LOCAL_SNAPSHOT_REQUIRED")
                return json.loads(path.read_text(encoding="utf-8-sig"))

            result = management_snapshot(
                candidates=read_snapshot(args.local_intake_snapshot), inventory=read_snapshot(args.local_candidate_inventory),
                projects=read_snapshot(args.local_project_evidence),
                native=read_snapshot(args.native_preview) if args.native_preview is not None else None,
            )
        else:
            result = track_serial(load_catalog_snapshot(args.approved_closed_snapshot), args.serial,
                                  approved_project=args.approved_project)
        print(json.dumps(result, sort_keys=True))
    except (OSError, ValueError, RuntimeError, KeyError, TypeError, AttributeError, subprocess.SubprocessError) as error:
        parser.exit(1, f"Remote Control V1 refused: {error}\n")


if __name__ == "__main__":
    main()
