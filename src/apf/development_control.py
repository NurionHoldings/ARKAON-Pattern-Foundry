"""Read-only development control. This module does not call Cursor or restart the watcher."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from apf.collaboration_bridge import inspect_backlog, mock_cursor, prepare_restart, self_review
from apf.development_executor import ACCOUNT_EVIDENCE, CURSOR_PROBE


def cursor_running(image_names: list[str]) -> dict:
    """Report whether a supplied process list contains Cursor. The list is not a launch."""
    names = {str(name).lower() for name in image_names}
    return {
        "cursor_process_running": "cursor.exe" in names,
        "agent_process_running": "agent.exe" in names,
        "cursor_called": False,
        "execution_allowed": False,
    }


def classify_activity(queue: dict) -> dict:
    """A status comment is not development progress. Verified state comes from evidence."""
    rows = list(queue.get("bridge_queue") or [])
    return {
        "claimed": [row.get("claimed_state") or row.get("state") for row in rows],
        "verified": [row.get("verified_state") or "" for row in rows],
        "cursor_called": any(bool(row.get("cursor_called")) for row in rows),
        "execution_allowed": False,
    }


def handoff_interface() -> dict:
    """The official interface is the installed agent CLI. Calling it stays disabled."""
    return {
        "command": CURSOR_PROBE["official_cli_command"],
        "version": CURSOR_PROBE["official_cli_version"],
        "print_mode_documented": CURSOR_PROBE["official_print_mode_documented"],
        "headless_permission_confirmed": ACCOUNT_EVIDENCE["headless_permission_confirmed"],
        "call_allowed": False,
        "mock_only": True,
        "cursor_called": False,
    }


def analyze_stall(queue: dict) -> dict:
    rows = list(queue.get("bridge_queue") or [])
    return {
        "pending_replies": len(queue.get("bridge_pending") or []),
        "failures": len(queue.get("failures") or []),
        "unprocessed": len(queue.get("unprocessed") or []),
        "unverified": len(queue.get("unverified") or []),
        "claimed_without_verification": sum(1 for row in rows if row.get("claimed_state") and not row.get("verified_state")),
        "cursor_called": False,
    }


def control_status(queue: dict, comments: list[dict] | None = None, *, image_names: list[str] | None = None) -> dict:
    backlog = inspect_backlog(queue, comments)
    return {
        "backlog": backlog,
        "activity": classify_activity(queue),
        "stall": analyze_stall(queue),
        "handoff": handoff_interface(),
        "process": cursor_running(image_names or []),
        "readonly": True,
        "cursor_called": False,
        "restart_performed": False,
    }


def status_document(report: dict) -> str:
    """A static status page. It does not start a server or a watcher."""
    stall = report["stall"]
    process = report["process"]
    handoff = report["handoff"]
    return "\n".join((
        "<!DOCTYPE html>",
        "<html lang=\"ko\"><head><meta charset=\"utf-8\"><title>개발 관제</title></head>",
        "<body>",
        "<h1>개발 관제</h1>",
        "<p>이 화면은 조회용이다. Cursor를 호출하지 않았고 감시기를 재시작하지 않았다.</p>",
        f"<p>Cursor 프로세스: {str(process['cursor_process_running']).lower()}</p>",
        f"<p>공식 전달 명령: {handoff['command']} {handoff['version']}</p>",
        f"<p>호출 허용: {str(handoff['call_allowed']).lower()}</p>",
        f"<p>미전달 응답: {stall['pending_replies']}</p>",
        f"<p>실패: {stall['failures']}</p>",
        f"<p>미처리: {stall['unprocessed']}</p>",
        f"<p>검증되지 않은 진행: {stall['claimed_without_verification']}</p>",
        "</body></html>",
    ))


def mock_handoff(item: dict, approval: dict, now: datetime) -> dict:
    result = mock_cursor(item, approval, now)
    result["interface"] = handoff_interface()
    return result


def collect_result(store: dict, item: dict, result: dict) -> dict:
    reviewed = self_review(store, item, result)
    reviewed["cursor_called"] = False
    return reviewed


def linux_trial_plan() -> dict:
    """State how Linux can run without opening a pull request. This function does not run it."""
    return {
        "promotion_engine": {
            "method": "a push to feat/** runs safety-tests without a pull request",
            "evidence_run": 47600119706,
            "result": "52 passed",
        },
        "foundry": {
            "method": "CI runs on main push and pull_request only",
            "feature_branch_push_runs_ci": False,
            "pull_request_opened": False,
            "local_wsl": False,
        },
        "document_studio": {
            "method": "browser tests run on develop push and pull_request only",
            "feature_branch_push_runs_ci": False,
            "pull_request_opened": False,
        },
        "os_policy_changed": False,
        "executed_here": False,
    }


def prepare_replacement(*, pid: int, script: Path, queue_path: Path, backup_path: Path) -> dict:
    plan = prepare_restart(pid=pid, script=script, queue_path=queue_path, backup_path=backup_path)
    plan["steps"] = [
        "copy the queue to the backup",
        "leave the running watcher untouched",
        "replace the script only after a separate restart approval",
        "restore the backup if the new process fails before its first successful poll",
    ]
    plan["restart_performed"] = False
    plan["cursor_called"] = False
    return plan
