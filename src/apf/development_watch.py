"""Receive granted GitHub tasks. A comment is never executed and Cursor is never started."""
from __future__ import annotations

from datetime import datetime

from apf.development_executor import CURSOR_PROBE
from apf.development_relay import grant, ingest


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
    return "\n".join((
        "state: REVIEW_REQUEST",
        f"task_id: {task['task_id']}",
        f"repository: {task['repository']}",
        f"branch: {task['branch']}",
        "cursor_auto_execute: false",
        "execution: blocked",
        "cursor_called: false",
        "공식 agent CLI가 이 PC에 설치되어 있지 않다.",
        "계정 사용량이 기존 구독 안에서 추가 비용 0원인지 확인되지 않아 자동 실행은 시작하지 않았다.",
        "모의 결과는 이 작업의 완료가 아니다.",
    ))
