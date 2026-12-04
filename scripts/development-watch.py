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

from apf.development_relay import _process_alive, locked_update  # noqa: E402
from apf.development_watch import claim_single_instance, plan_watch, release_single_instance  # noqa: E402

ISSUE = "repos/NurionHoldings/ARKAON-Pattern-Foundry/issues/191/comments"


def state_dir(argv: list[str]) -> Path:
    if "--state" in argv:
        configured = argv[argv.index("--state") + 1]
    else:
        configured = os.environ.get("ARKAON_WATCH_STATE") or str(
            Path(os.environ["LOCALAPPDATA"]) / "ARKAON" / "development-watch"
        )
    resolved = Path(configured).resolve()
    if resolved.name == "state" and "ARKAON-Image-AI" in resolved.parts:
        raise RuntimeError("watcher cannot use the live image state")
    resolved.mkdir(parents=True, exist_ok=True)
    return resolved


def poll_seconds(argv: list[str]) -> int:
    if "--poll" in argv:
        return max(5, int(argv[argv.index("--poll") + 1]))
    return max(5, int(os.environ.get("ARKAON_WATCH_POLL_SECONDS") or "60"))


def gh_bin() -> str:
    return os.environ.get("ARKAON_GH") or "gh"


def fetch_comments() -> list[dict]:
    completed = subprocess.run(
        [gh_bin(), "api", "--paginate", "--slurp", ISSUE],
        check=True,
        capture_output=True,
        timeout=30,
    )
    pages = json.loads(completed.stdout.decode("utf-8"))
    if not isinstance(pages, list) or any(not isinstance(page, list) for page in pages):
        raise ValueError("unexpected GitHub comment pagination response")
    document = [item for page in pages for item in page]
    return [
        {"id": item["id"], "author": item["user"]["login"], "body": item.get("body") or ""}
        for item in document
    ]


def publish(comment: str) -> int:
    completed = subprocess.run(
        [gh_bin(), "api", "--method", "POST", ISSUE, "--input", "-"],
        input=json.dumps({"body": comment}, ensure_ascii=False).encode("utf-8"),
        check=True,
        capture_output=True,
        timeout=30,
    )
    return int(json.loads(completed.stdout.decode("utf-8"))["id"])


def poll(root: Path) -> list[str]:
    queue_path = root / "queue.json"
    comments = fetch_comments()
    pending: list[dict] = []

    def receive(queue: dict) -> None:
        queue["watcher_pid"] = os.getpid()
        pending.extend(plan_watch(comments, queue, [], datetime.now(timezone.utc), receive_only=True))

    locked_update(queue_path, receive)
    published: list[str] = []
    for action in pending:
        fresh = fetch_comments()
        if _already_returned(fresh, action):
            _record(queue_path, action, _already_returned(fresh, action))
            continue
        comment_id = publish(action["body"])
        _record(queue_path, action, comment_id)
        published.append(str(action["task_id"]))
    return published


def _already_returned(comments: list[dict], action: dict) -> int | None:
    needed = {
        f"task_id: {action['task_id']}",
        f"source_comment_id: {action['source_comment_id']}",
        f"execution: {action['kind']}",
        "cursor_called: false",
    }
    for comment in comments:
        if needed <= set(str(comment.get("body") or "").splitlines()):
            return int(comment["id"])
    return None


def _record(queue_path: Path, action: dict, comment_id: int) -> None:
    def mark(queue: dict) -> None:
        if action["kind"] == "blocked":
            task = queue["tasks"][action["task_id"]]
            task["reported"] = True
            task["result_comment_id"] = comment_id
            task["execution"] = "blocked"
        else:
            waiting = {int(item) for item in queue.get("waiting_comments") or []}
            waiting.add(int(action["source_comment_id"]))
            queue["waiting_comments"] = sorted(waiting)
        queue["outbox"] = [
            item for item in queue.get("outbox") or []
            if int(item.get("source_comment_id") or -1) != int(action["source_comment_id"])
        ]

    locked_update(queue_path, mark)


def wait_for_stop(root: Path, seconds: int) -> bool:
    for _ in range(seconds):
        if (root / "stop").exists():
            return True
        time.sleep(1)
    return (root / "stop").exists()


def main() -> None:
    root = state_dir(sys.argv)
    if (root / "stop").exists():
        print("stopped", flush=True)
        return
    pid_path = root / "watcher.pid"
    if not claim_single_instance(pid_path, os.getpid(), _process_alive):
        print("already-running", flush=True)
        return
    try:
        once = "--once" in sys.argv
        while not (root / "stop").exists():
            posted = poll(root)
            print("published " + ",".join(posted), flush=True)
            if once or wait_for_stop(root, poll_seconds(sys.argv)):
                return
    finally:
        release_single_instance(pid_path, os.getpid())


if __name__ == "__main__":
    main()
