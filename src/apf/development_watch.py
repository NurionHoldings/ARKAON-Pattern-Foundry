"""Receive granted GitHub tasks. A comment is never executed and Cursor is never started."""
from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

from apf.collaboration_bridge import observe_bridge
from apf.development_executor import CURSOR_PROBE
from apf.development_relay import grant, ingest, parse_blocks


def receive_granted(comments: list[dict], queue: dict, approvals: list[dict], now: datetime) -> list[dict]:
    """Ingest only a comment that already has one persisted local grant."""
    if CURSOR_PROBE["call_allowed"] or CURSOR_PROBE["additional_cost_known_zero"]:
        raise RuntimeError("Cursor call is not enabled")
    digests: set[str] = set()
    for approval in approvals:
        grant(digests, approval)
    events = []
    for comment in comments:
        matched = [item for item in approvals if int(item.get("comment_id") or -1) == int(comment["id"])]
        if len(matched) != 1:
            continue
        events.extend(ingest([comment], queue, approval=matched[0], now=now, grants=digests))
    return events


def blocked_comment(task: dict) -> str:
    """Tell a phone the task was received and why execution did not start."""
    lines = [
        "state: BLOCKED",
        f"task_id: {task['task_id']}",
        f"repository: {task['repository']}",
        f"branch: {task['branch']}",
        "cursor_auto_execute: false",
        "execution: blocked",
        "cursor_called: false",
        "Cursor Agent는 호출하지 않았다.",
        "모의 결과는 이 작업의 완료가 아니다.",
    ]
    source = task.get("source_comment_id")
    if source:
        lines.append(f"source_comment_id: {source}")
    return "\n".join(lines)


def waiting_comment(block: dict, comment_id: int) -> str:
    """Return a receive-only status. This does not create or consume an approval."""
    return "\n".join((
        "state: RECEIVED",
        f"task_id: {block.get('task_id')}",
        f"repository: {block.get('repository')}",
        f"branch: {block.get('branch') or ''}",
        "cursor_auto_execute: false",
        "execution: waiting",
        "cursor_called: false",
        f"source_comment_id: {comment_id}",
        "로컬 승인이 없어 수신 대기만 반환한다. 승인 파일은 만들지 않았고 승인을 소비하지 않았다.",
        "Cursor Agent는 호출하지 않았다.",
        "수신 대기는 개발 완료가 아니다.",
    ))


def plan_watch(comments: list[dict], queue: dict, approvals: list[dict], now: datetime, *, receive_only: bool = False) -> list[dict]:
    """Choose status comments. GitHub text is data and is never executed."""
    if not queue.get("watermark_set"):
        queue["watermark"] = max((int(item["id"]) for item in comments), default=0)
        queue["watermark_set"] = True
    if receive_only:
        approvals = []
    else:
        receive_granted(comments, queue, approvals, now)
    actions = []
    tasks = {} if receive_only else queue["tasks"]
    for task_id, task in tasks.items():
        if task.get("reported"):
            continue
        source = _source_id(queue, task)
        task["source_comment_id"] = source
        found = _returned_comment(comments, task_id, source, "blocked", queue)
        if found is not None:
            task["reported"] = True
            task["result_comment_id"] = found
            task["execution"] = "blocked"
            continue
        actions.append({
            "kind": "blocked",
            "task_id": task_id,
            "source_comment_id": source,
            "state": "pending",
            "body": blocked_comment(task),
        })
    granted_ids = {int(item.get("comment_id") or -1) for item in approvals}
    waiting = {int(item) for item in queue.get("waiting_comments") or []}
    watermark = int(queue.get("watermark") or 0)
    for comment in comments:
        comment_id = int(comment["id"])
        if comment_id <= watermark or comment_id in queue["seen_comments"] or comment_id in waiting:
            continue
        if comment_id in granted_ids:
            continue
        block = _request_block(str(comment.get("body") or ""))
        if block is None:
            continue
        found = _returned_comment(comments, str(block.get("task_id")), comment_id, "waiting", queue)
        if found is not None:
            waiting.add(comment_id)
            continue
        actions.append({
            "kind": "waiting",
            "task_id": block.get("task_id"),
            "source_comment_id": comment_id,
            "state": "pending",
            "body": waiting_comment(block, comment_id),
        })
    queue["waiting_comments"] = sorted(waiting)
    actions.extend(observe_bridge(comments, queue))
    queue["outbox"] = actions
    return actions


def claim_single_instance(pid_path: Path, pid: int, alive) -> bool:
    """Keep one watcher. A dead pid file can be replaced. A live pid cannot."""
    if pid_path.exists():
        try:
            current = int(pid_path.read_text(encoding="ascii").strip())
        except (OSError, ValueError):
            current = 0
        if current != pid and alive(current):
            return False
        try:
            pid_path.unlink()
        except OSError:
            return False
    try:
        descriptor = os.open(str(pid_path), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError:
        return False
    os.write(descriptor, f"{pid}\n".encode("ascii"))
    os.close(descriptor)
    return True


def release_single_instance(pid_path: Path, pid: int) -> None:
    try:
        current = int(pid_path.read_text(encoding="ascii").strip())
    except (OSError, ValueError):
        return
    if current == pid:
        pid_path.unlink(missing_ok=True)


def _request_block(body: str) -> dict | None:
    for block in parse_blocks(body):
        if block.get("_duplicate"):
            return None
        if block.get("state") in {"TASK_REQUEST", "NEXT_TASK"} and block.get("task_id") and block.get("repository"):
            return block
    return None


def _source_id(queue: dict, task: dict) -> int:
    if task.get("source_comment_id"):
        return int(task["source_comment_id"])
    for item in reversed(queue["history"]):
        if item.get("task_id") == task["task_id"] and item.get("comment_id"):
            return int(item["comment_id"])
    return 0


def _returned_comment(comments: list[dict], task_id: str, source_comment_id: int, execution: str, queue: dict) -> int | None:
    """A copied status sentence is not our reply. The local ledger must name the registered comment id."""
    kind = "blocked" if execution == "blocked" else "waiting"
    registered = {
        int(item["reply_id"])
        for item in queue.get("posted_replies") or []
        if item.get("task_id") == task_id
        and int(item.get("source_comment_id") or -1) == int(source_comment_id)
        and item.get("kind") == kind
    }
    for comment in comments:
        try:
            comment_id = int(comment["id"])
        except (KeyError, TypeError, ValueError):
            continue
        if comment_id in registered:
            return comment_id
    return None
