"""Poll issue 191. Comment text is data. This process does not start Cursor."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from math import ceil
from pathlib import Path
from random import randint

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from apf.collaboration_engine import POLL_SECONDS  # noqa: E402
from apf.development_control import (  # noqa: E402
    begin_delivery,
    isolated_state,
    live_entry_decision,
    load_fixture_document,
    note_publish_failure,
    publish_allowed,
    read_worktree_identity,
    require_live_entry,
    run_cutover,
    execution_module_paths,
)
from apf.development_relay import _process_alive, locked_update  # noqa: E402
from apf.development_watch import (  # noqa: E402
    COMMENT_ENDPOINT as ISSUE,
    ConditionalCommentReader,
    ConditionalReadDeferred,
    claim_single_instance,
    conditional_receive_delay,
    normalize_comment_rows,
    plan_watch,
    release_single_instance,
)



class GitHubReadError(RuntimeError):
    """A receive failure may retry on the next tick without advancing the queue."""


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
    live = _live_state()
    if "--fixture" in argv and resolved == live:
        raise RuntimeError("a fixture cannot use the live watcher state")
    if resolved == live:
        decision = live_entry_decision(argv, ROOT)
        require_live_entry(decision, resolved)
    else:
        isolated_state(resolved, live)
        resolved.mkdir(parents=True, exist_ok=True)
    return resolved


def _live_state() -> Path:
    root = Path(os.environ.get("LOCALAPPDATA") or tempfile_root())
    return (root / "ARKAON" / "development-watch-receive").resolve()


def tempfile_root() -> str:
    return str(Path.home())


def poll_seconds(argv: list[str]) -> int:
    if "--poll" in argv:
        return max(5, int(argv[argv.index("--poll") + 1]))
    return max(5, int(os.environ.get("ARKAON_WATCH_POLL_SECONDS") or POLL_SECONDS))


def gh_bin() -> str:
    return os.environ.get("ARKAON_GH") or "gh"


def fetch_comments() -> list[dict]:
    try:
        completed = subprocess.run(
            [gh_bin(), "api", "--paginate", "--slurp", ISSUE],
            check=True,
            capture_output=True,
            timeout=30,
        )
        pages = json.loads(completed.stdout.decode("utf-8"))
        if not isinstance(pages, list) or any(not isinstance(page, list) for page in pages):
            raise ValueError("unexpected GitHub comment pagination response")
        return [comment for page in pages for comment in normalize_comment_rows(page)]
    except (AttributeError, KeyError, TypeError, ValueError, OSError, subprocess.SubprocessError):
        raise GitHubReadError("GitHub comment read failed") from None


def publish(comment: str) -> int:
    completed = subprocess.run(
        [gh_bin(), "api", "--method", "POST", ISSUE, "--input", "-"],
        input=json.dumps({"body": comment}, ensure_ascii=False).encode("utf-8"),
        check=True,
        capture_output=True,
        timeout=30,
    )
    return int(json.loads(completed.stdout.decode("utf-8"))["id"])


def poll(root: Path, *, comments: list[dict] | None = None, publish_enabled: bool = True, code_sha: str = "") -> list[str]:
    queue_path = root / "queue.json"
    if comments is not None:
        publish_enabled = False
    else:
        comments = fetch_comments()
    pending: list[dict] = []

    def receive(queue: dict) -> None:
        queue["watcher_pid"] = os.getpid()
        if code_sha:
            queue["code_sha"] = code_sha
        pending.extend(plan_watch(comments, queue, [], datetime.now(timezone.utc), receive_only=True))

    locked_update(queue_path, receive)
    if code_sha:
        (root / "code_sha.txt").write_text(code_sha + "\n", encoding="ascii")
    if not publish_enabled:
        def hold(queue: dict) -> None:
            queue["outbox"] = list(pending)
            queue["publish_suppressed"] = True
        locked_update(queue_path, hold)
        return []
    published: list[str] = []
    for action in pending:
        fresh = fetch_comments()
        existing = _already_returned(fresh, action)
        if existing is not None:
            _record(queue_path, action, existing)
            continue

        def mark_attempt(queue: dict, current: dict = action) -> None:
            begin_delivery(queue, current, already_posted=False)

        locked_update(queue_path, mark_attempt)
        try:
            comment_id = publish(action["body"])
        except (OSError, subprocess.SubprocessError, RuntimeError):
            def mark_failure(queue: dict, current: dict = action) -> None:
                note_publish_failure(queue, current)

            locked_update(queue_path, mark_failure)
            continue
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


def run_receive_loop(
    root: Path, *, interval: int, once: bool, comments: list[dict] | None,
    publish_enabled: bool, code_sha: str, conditional_reader: ConditionalCommentReader | None = None,
) -> None:
    """Receive the next request without waiting for any particular author."""
    if conditional_reader is not None:
        if publish_enabled or comments is not None:
            raise RuntimeError("conditional reads are for isolated, no-publish trials")
        isolated_state(root, _live_state())
    failures = 0
    while not (root / "stop").exists():
        delay = interval
        started = time.monotonic()
        try:
            batch = conditional_reader.read()[0] if conditional_reader is not None else comments
            posted = poll(root, comments=batch, publish_enabled=publish_enabled, code_sha=code_sha)
        except ConditionalReadDeferred as error:
            if once:
                raise
            failures += 1
            delay = conditional_receive_delay(
                failures, retry_after=error.retry_after, jitter_seconds=randint(0, 5),
            )
            print("receive-deferred: conditional GitHub read failed", flush=True)
        except GitHubReadError:
            if once:
                raise
            print("receive-deferred: GitHub comment read failed", flush=True)
        else:
            if conditional_reader is not None:
                failures = 0
                delay = max(0, ceil(conditional_receive_delay(0) - (time.monotonic() - started)))
                print("received: conditional snapshot stored in isolated queue", flush=True)
            else:
                print("published " + ",".join(posted), flush=True)
        if once or wait_for_stop(root, delay):
            return


def _refuse_stop(_pid: int) -> None:
    raise RuntimeError("stop was called")


def main() -> None:
    if "--cutover" in sys.argv:
        outcome = run_cutover(
            queue_path=Path("unused"),
            backup={},
            observed={"pid": 22348, "started_at": ""},
            expected_pid=22348,
            expected_started_at="",
            operator={"operator_authenticated": True, "digest": "0" * 64},
            stop=_refuse_stop,
            start=_refuse_stop,
            health=lambda _pid: False,
        )
        raise RuntimeError(outcome["reason"])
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
        if root.resolve() == _live_state().resolve():
            code_sha = read_worktree_identity(ROOT, "", execution_module_paths(ROOT))["head_sha"]
        elif "--code-sha" in sys.argv:
            code_sha = sys.argv[sys.argv.index("--code-sha") + 1]
        else:
            code_sha = ""
        fixture = None
        if "--fixture" in sys.argv:
            document = json.loads(Path(sys.argv[sys.argv.index("--fixture") + 1]).read_text(encoding="utf-8"))
            fixture = load_fixture_document(document)
        publish_enabled = publish_allowed(fixture=fixture is not None, requested="--no-publish" not in sys.argv)
        if not publish_enabled and fixture is None:
            raise RuntimeError("an isolated watcher requires a local fixture")
        run_receive_loop(
            root, interval=poll_seconds(sys.argv), once=once, comments=fixture,
            publish_enabled=publish_enabled, code_sha=code_sha,
        )
    finally:
        release_single_instance(pid_path, os.getpid())


if __name__ == "__main__":
    main()
