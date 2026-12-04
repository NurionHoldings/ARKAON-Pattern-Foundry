"""Run an approved ledger task. Cursor is not called until cost is known to be zero."""
from __future__ import annotations

CURSOR_PROBE = {
    "version": "3.32.24",
    "agent_help_is_editor_help": True,
    "non_interactive": False,
    "auth_documented": False,
    "cost_documented": True,
    "official_cli_command": "agent",
    "official_cli_installed": True,
    "official_cli_version": "2026.12.02-8b70b6c",
    "official_print_mode_documented": True,
    "windows_install_documented": True,
    "install_performed": True,
    "account_usage_confirmed": True,
    "additional_cost_known_zero": False,
    "call_allowed": False,
}

ACCOUNT_EVIDENCE = {
    "source_comment_id": 7409492428,
    "plan": "Pro+",
    "price_usd_monthly": 60,
    "plan_kind": "legacy",
    "reset_date": "2026-12-09",
    "cursor_models_remaining_percent": 32,
    "other_models_remaining_percent": 95,
    "on_demand_spending": "disabled",
    "monthly_limit": "disabled",
    "upgrade_allowed": False,
    "overage_billing_blocked": True,
    "headless_flag_present": True,
    "headless_permission_confirmed": False,
    "same_account_linked": True,
    "cli_subscription_tier": "Pro+",
    "call_allowed": False,
}


class MockWorker:
    """A harmless stand-in. It does not start a process or call Cursor."""

    def run(self, task: dict) -> dict:
        return {
            "ok": True,
            "engine": "mock",
            "cursor_called": False,
            "summary": "mock worker finished without changing a repository",
        }


def run_task(queue: dict, task_id: str, worker: MockWorker | None = None) -> dict:
    """Return a status a phone can read. The real Cursor agent is never started."""
    task = queue["tasks"][task_id]
    if CURSOR_PROBE["call_allowed"] or CURSOR_PROBE["additional_cost_known_zero"]:
        raise RuntimeError("Cursor call is not enabled")
    if queue.get("stopped"):
        task["execution"] = "stopped"
        return _report(task, "stopped", {"ok": False, "cursor_called": False, "engine": "mock"})
    task["execution"] = "running"
    outcome = (worker or MockWorker()).run(task)
    if outcome.get("cursor_called"):
        raise RuntimeError("mock worker cannot call Cursor")
    task["execution"] = "result"
    task["result"] = outcome
    return _report(task, "result", outcome)


def _report(task: dict, status: str, outcome: dict) -> dict:
    note = "\n".join((
        f"execution: {status}",
        "cursor_called: false",
        f"engine: {outcome.get('engine') or 'mock'}",
        "추가 비용은 0원으로 확인되지 않아 Cursor agent를 호출하지 않았다.",
        "이 상태는 GitHub 이슈에서 휴대폰으로 조회할 수 있다.",
    ))
    comment = "\n".join((
        f"state: {task['state']}",
        f"task_id: {task['task_id']}",
        f"repository: {task['repository']}",
        f"branch: {task['branch']}",
        "cursor_auto_execute: false",
        note,
    ))
    return {"status": status, "cursor_called": False, "comment": comment, "outcome": outcome}
