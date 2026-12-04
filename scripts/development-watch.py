"""Poll issue 191. Comment text is data. This process does not start Cursor."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from apf.development_relay import load_grants, load_queue, locked_update  # noqa: E402
from apf.development_watch import blocked_comment, receive_granted  # noqa: E402

ISSUE = "repos/NurionHoldings/ARKAON-Pattern-Foundry/issues/191/comments"
POLL_SECONDS = 60


def state_dir() -> Path:
    configured = os.environ.get("ARKAON_WATCH_STATE")
    path = Path(configured) if configured else Path(os.environ["LOCALAPPDATA"]) / "ARKAON" / "development-watch"
    resolved = path.resolve()
    if resolved.name == "state" and "ARKAON-Image-AI" in resolved.parts:
        raise RuntimeError("watcher cannot use the live image state")
    resolved.mkdir(parents=True, exist_ok=True)
    return resolved


def fetch_comments() -> list[dict]:
    completed = subprocess.run(
        ["gh", "api", "--paginate", ISSUE],
        check=True,
        capture_output=True,
    )
    document = json.loads(completed.stdout.decode("utf-8"))
    return [
        {"id": item["id"], "author": item["user"]["login"], "body": item.get("body") or ""}
        for item in document
    ]


def publish(comment: str) -> int:
    completed = subprocess.run(
        ["gh", "api", "--method", "POST", ISSUE, "--input", "-"],
        input=json.dumps({"body": comment}, ensure_ascii=False).encode("utf-8"),
        check=True,
        capture_output=True,
    )
    return int(json.loads(completed.stdout.decode("utf-8"))["id"])


def poll(root: Path) -> list[str]:
    queue_path = root / "queue.json"
    comments = fetch_comments()
    pending: list[str] = []

    def receive(queue: dict) -> None:
        queue["watcher_pid"] = os.getpid()
        events = receive_granted(comments, queue, load_grants(root / "grants.json"), datetime.now(timezone.utc))
        for event in events:
            task = queue["tasks"][event["task_id"]]
            if not task.get("reported"):
                pending.append(event["task_id"])

    locked_update(queue_path, receive)
    published: list[str] = []
    for task_id in pending:
        task = load_queue(queue_path)["tasks"][task_id]
        comment_id = publish(blocked_comment(task))

        def mark(queue: dict, task_id: str = task_id, comment_id: int = comment_id) -> None:
            queue["tasks"][task_id]["reported"] = True
            queue["tasks"][task_id]["result_comment_id"] = comment_id
            queue["tasks"][task_id]["execution"] = "blocked"

        locked_update(queue_path, mark)
        published.append(task_id)
    return published


def main() -> None:
    root = state_dir()
    once = "--once" in sys.argv
    while not (root / "stop").exists():
        posted = poll(root)
        print("published " + ",".join(posted), flush=True)
        if once:
            return
        time.sleep(POLL_SECONDS)


if __name__ == "__main__":
    main()
