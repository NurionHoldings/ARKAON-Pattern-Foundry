"""Separated execution check. The receive watcher does not import this file.

This process does not start Cursor, git, or a shell command from a comment.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from apf.development_delegation import decide, load_policy  # noqa: E402


def main() -> None:
    if "--policy" not in sys.argv or "--task" not in sys.argv:
        raise SystemExit("policy and task are required")
    policy = load_policy(Path(sys.argv[sys.argv.index("--policy") + 1]))
    task = json.loads(Path(sys.argv[sys.argv.index("--task") + 1]).read_text(encoding="utf-8"))
    decision = decide(policy, task, stopped=Path(policy_path_parent(sys.argv)).joinpath("stop").exists())
    if decision["cursor_called"]:
        raise SystemExit("refusing to start Cursor")
    print(json.dumps(decision, ensure_ascii=False, sort_keys=True))


def policy_path_parent(argv: list[str]) -> Path:
    return Path(argv[argv.index("--policy") + 1]).parent


if __name__ == "__main__":
    main()
