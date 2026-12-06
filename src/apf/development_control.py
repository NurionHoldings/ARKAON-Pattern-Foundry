"""Read-only development control. This module does not call Cursor or restart the watcher."""
from __future__ import annotations

import html
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from zoneinfo import ZoneInfo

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


def _text(value: object) -> str:
    return html.escape(str(value), quote=True)


def redact_command(command: str) -> str:
    """Drop a command that carries a credential. The control page and reports use this text."""
    lowered = command.lower()
    markers = ("token", "secret", "bearer", "password", "authorization", "api_key", "ghp_", "github_pat_")
    if any(marker in lowered for marker in markers):
        return "[redacted]"
    return command


def _activity_value(host: dict, key: str, default: object) -> object:
    activity = host.get("activity")
    if isinstance(activity, dict) and key in activity:
        return activity[key]
    return default


def _flag(value: object) -> str:
    if value is None:
        return "query-failed"
    return str(bool(value)).lower()


def status_document(report: dict) -> str:
    """A read-only status page. It has no control that starts Cursor or the watcher."""
    stall = report["stall"]
    process = report["process"]
    handoff = report["handoff"]
    parties = report.get("parties") or {}
    timeline = report.get("timeline") or {}
    host = report.get("host") or {}
    lines = [
        "<!DOCTYPE html>",
        "<html lang=\"ko\"><head><meta charset=\"utf-8\"><title>개발 관제</title></head>",
        "<body style=\"background:#ffffff;color:#111111;font-family:sans-serif\">",
        "<h1>개발 관제</h1>",
        "<p>이 화면은 조회용이다. Cursor를 호출하지 않았고 감시기를 재시작하지 않았다.</p>",
        f"<p>Cursor 프로세스: {_flag(process.get('cursor_process_running'))}</p>",
        f"<p>Cursor IDE: {_flag(_activity_value(host, 'ide', process.get('cursor_process_running')))}</p>",
        f"<p>Agent: {_flag(_activity_value(host, 'agent', False))}</p>",
        f"<p>개발 증거: {_text(timeline.get('development') or 'no verified development evidence')}</p>",
        f"<p>실패 횟수: {timeline.get('failure_count', stall['failures'])}</p>",
        f"<p>재시도 횟수: {timeline.get('retry_count', 0)}</p>",
        f"<p>공식 전달 명령: {handoff['command']} {_text(handoff['version'])}</p>",
        f"<p>호출 허용: {str(handoff['call_allowed']).lower()}</p>",
        f"<p>미전달 응답: {stall['pending_replies']}</p>",
        f"<p>실패: {stall['failures']}</p>",
        f"<p>미처리: {stall['unprocessed']}</p>",
        f"<p>검증되지 않은 진행: {stall['claimed_without_verification']}</p>",
        "<h2>에테르니언</h2>",
        f"<p>{_text((parties.get('eternion') or {}).get('state') or 'not-observed')}</p>",
        "<h2>아르카온</h2>",
        f"<p>{_text((parties.get('arkaon') or {}).get('state') or 'not-observed')}</p>",
        f"<p>감시기 PID: {_text((parties.get('arkaon') or {}).get('watcher_pid') or '')}</p>",
        "<h2>Cursor</h2>",
        f"<p>{_text((parties.get('cursor') or {}).get('state') or ('ide' if process.get('cursor_process_running') else 'not-observed'))}</p>",
        f"<p>Cursor PID 수: {len((report.get('host') or {}).get('cursor_processes') or [])}</p>",
        "<h2>미처리 작업</h2>",
        f"<p>{_text(timeline.get('unprocessed') if timeline else stall['unprocessed'])}</p>",
        "<h2>개발 진행</h2>",
        f"<p>{_text(timeline.get('development') or 'no verified development evidence')}</p>",
        "<h2>승인 대기</h2>",
        f"<p>{_text(timeline.get('cause') or 'not-observed')}</p>",
        "<h2>시험 실패</h2>",
        f"<p>{stall['failures']}</p>",
        "<h2>검수</h2>",
        f"<p>{_text(timeline.get('review') or 'not-submitted-by-this-screen')}</p>",
        f"<p>조회 시각: {_text(host.get('observed_at') or timeline.get('observed_at') or 'unknown')}</p>",
        f"<p>관측 출처: {_text((report.get('observation') or {}).get('source') or host.get('source') or 'unknown')}</p>",
        f"<p>관측 신선도: {_text((report.get('observation') or {}).get('freshness') or 'unknown')}</p>",
        f"<p>하트비트: {_text(timeline.get('heartbeat_at') or 'unknown')}</p>",
        f"<p>개발 증거 시각: {_text(timeline.get('last_evidence_at') or 'unknown')}</p>",
        f"<p>준비 작업: {_text(', '.join((report.get('wave') or {}).get('ready') or []) or 'unknown')}</p>",
        f"<p>보류 작업: {_text(', '.join((report.get('wave') or {}).get('held') or []) or 'unknown')}</p>",
        "<h2>유지 공정</h2>",
        f"<p>{_text(', '.join(report.get('open_work') or []))}</p>",
        "</body></html>",
    ]
    return "\n".join(lines)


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


def _age_seconds(now: datetime, stamp: str) -> int | None:
    if not stamp:
        return None
    created = datetime.fromisoformat(str(stamp))
    if created.tzinfo is None:
        created = created.replace(tzinfo=timezone.utc)
    return int((now - created).total_seconds())


def _stamp(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat()


def observe_processes(records: list[dict], *, observed_at: str, source: str) -> dict:
    """Classify supplied process records. IDE presence is not a development run."""
    cursors = []
    agents = []
    watchers = []
    for record in records:
        name = str(record.get("name") or "").lower()
        command = str(record.get("command") or "")
        item = {
            "pid": int(record.get("pid") or 0),
            "path": str(record.get("path") or ""),
            "started_at": str(record.get("started_at") or ""),
        }
        if name == "cursor.exe":
            cursors.append(item)
        if name == "agent.exe" or "agent -p" in command.lower():
            agents.append({**item, "command": redact_command(command)})
        launched = "development-watch.py" in command and "--state" in command
        collector = any(marker in command for marker in ("Get-CimInstance", "ConvertTo-Json", " -c ", "-c @"))
        if launched and not collector:
            watchers.append({**item, "command": redact_command(command)})
    return {
        "observed_at": observed_at,
        "source": source,
        "cursor_processes": cursors,
        "agent_processes": agents,
        "watchers": watchers,
        "ide_running": bool(cursors),
        "development_process_observed": bool(agents),
        "cursor_called": False,
        "execution_allowed": False,
    }


def watcher_code_version(*, started_at: str, module_mtime: str, queue_keys: list[str], script_sha256: str, head_sha: str) -> dict:
    """The running interpreter keeps modules loaded at start. A newer file is not the running code."""
    disk_changed_after_start = module_mtime > started_at
    schema_current = "bridge_queue" in set(queue_keys)
    return {
        "script_sha256": script_sha256,
        "head_sha": head_sha,
        "disk_changed_after_start": disk_changed_after_start,
        "queue_has_current_schema": schema_current,
        "running_matches_disk": schema_current and not disk_changed_after_start,
        "restart_performed": False,
    }


def watch_timeline(queue: dict, events: list[dict], *, now: datetime, watcher_alive: bool | None, queue_written_at: str = "", poll_seconds: int = 300) -> dict:
    """Classify delay from comments and the queue. This does not post or retry."""
    waiting = {int(item) for item in queue.get("waiting_comments") or []}
    requests = [item for item in events if item.get("role") == "request"]
    responses = [item for item in events if item.get("role") == "response"]
    reviews = [item for item in events if item.get("role") == "review"]
    last_request = max(requests, key=lambda item: item["created_at"], default=None)
    last_response = max(responses, key=lambda item: item["created_at"], default=None)
    waits = []
    for item in requests:
        if int(item["id"]) not in waiting:
            continue
        created = datetime.fromisoformat(str(item["created_at"]))
        waits.append({"comment_id": int(item["id"]), "wait_seconds": int((now - created).total_seconds())})
    failures = list(queue.get("failures") or [])
    retries = list(queue.get("retries") or [])
    age = _age_seconds(now, queue_written_at)
    if watcher_alive is None:
        cause = "process-query-failed"
    elif not watcher_alive or queue.get("stopped"):
        cause = "system-fault"
    elif age is not None and age > poll_seconds * 2:
        cause = "watcher-stall"
    elif not queue.get("tasks") and waiting:
        cause = "approval-wait"
    elif any(not row.get("verified_state") for row in queue.get("bridge_queue") or []):
        cause = "awaiting-evidence"
    else:
        cause = "idle"
    evidence_at = ""
    for row in queue.get("verified_results") or []:
        if row.get("verified") and str(row.get("observed_at") or "") > evidence_at:
            evidence_at = str(row.get("observed_at") or "")
    return {
        "observed_at": _stamp(now),
        "queue_written_at": queue_written_at,
        "last_receive_at": "" if last_request is None else str(last_request["created_at"]),
        "last_receive_id": None if last_request is None else int(last_request["id"]),
        "last_response_at": "" if last_response is None else str(last_response["created_at"]),
        "last_response_id": None if last_response is None else int(last_response["id"]),
        "last_evidence_at": evidence_at,
        "waits": waits,
        "cause": cause,
        "failure_count": len(failures),
        "retry_count": len(retries),
        "unprocessed": len(queue.get("unprocessed") or []),
        "heartbeat_at": queue_written_at or "unknown",
        "development": "verified" if evidence_at else "no verified development evidence",
        "review": "" if not reviews else str(max(reviews, key=lambda item: item["created_at"])["id"]),
        "cursor_called": False,
        "execution_allowed": False,
    }


def observation_record(*, query_ok: bool, source: str, observed_at: str, now: datetime, poll_seconds: int = 300) -> dict:
    """Query failure is unknown. A timestamp is fresh only while it is inside the poll interval."""
    if not query_ok:
        return {"observed_at": "unknown", "source": source or "unknown", "freshness": "unknown", "query": "failed", "age_seconds": "unknown", "cursor_called": False}
    age = _age_seconds(now, observed_at)
    if age is None:
        freshness = "unknown"
    elif age <= poll_seconds:
        freshness = "fresh"
    else:
        freshness = "stale"
    return {"observed_at": observed_at or "unknown", "source": source or "unknown", "freshness": freshness, "query": "ok", "age_seconds": "unknown" if age is None else age, "cursor_called": False}


def reconcile_recorded_reply(queue: dict, *, reply_id: int, source_comment_id: int, task_id: str, kind: str = "waiting") -> dict:
    """Bind a reply id that was published but not recorded. This does not post again."""
    from apf.collaboration_bridge import register_posted_reply

    reply_id = int(reply_id)
    source_comment_id = int(source_comment_id)
    existing = [item for item in queue.get("posted_replies") or [] if int(item.get("reply_id") or -1) == reply_id and item.get("task_id") == task_id]
    if existing:
        return {"recorded": False, "duplicate": True, "reply_id": reply_id, "source_comment_id": source_comment_id, "reason": "duplicate receive", "cursor_called": False, "execution_allowed": False}
    register_posted_reply(queue, reply_id=reply_id, source_comment_id=source_comment_id, task_id=task_id, kind=kind)
    waiting = {int(item) for item in queue.get("waiting_comments") or []}
    waiting.add(source_comment_id)
    queue["waiting_comments"] = sorted(waiting)
    queue["outbox"] = [item for item in queue.get("outbox") or [] if int(item.get("source_comment_id") or -1) != source_comment_id]
    return {"recorded": True, "duplicate": False, "reply_id": reply_id, "source_comment_id": source_comment_id, "reason": "reconciled", "cursor_called": False, "execution_allowed": False}


def publish_then_record(queue: dict, action: dict, *, publish, record) -> dict:
    """Publish is injected. A failed record keeps the returned id and reconciles without a second publish."""
    reply_id = int(publish(action))
    try:
        record(queue, reply_id)
    except Exception:
        queue.setdefault("failures", []).append({"comment_id": int(action.get("source_comment_id") or 0), "reason": "record failed"})
        reconciled = reconcile_recorded_reply(queue, reply_id=reply_id, source_comment_id=int(action["source_comment_id"]), task_id=str(action["task_id"]), kind=str(action.get("kind") or "waiting"))
        reconciled["publish_count"] = 1
        return reconciled
    return {"recorded": True, "duplicate": False, "reply_id": reply_id, "reconciled": False, "publish_count": 1, "cursor_called": False, "execution_allowed": False}


def ready_queue(tasks: list[dict]) -> dict:
    """Independent work stays ready. Only successors of a blocked task are held. A cycle is not a ready queue."""
    nodes: dict[str, dict] = {}
    for task in tasks:
        task_id = str(task.get("task_id") or "").strip()
        if not task_id or task_id in nodes:
            return {"accepted": False, "reason": "task id is required", "ready": [], "held": [], "waiting": [], "cycle": [], "cursor_called": False, "execution_allowed": False}
        nodes[task_id] = {
            "dependencies": [str(item).strip() for item in task.get("dependencies") or [] if str(item).strip()],
            "blocked": bool(task.get("blocked")),
            "complete": bool(task.get("complete") or task.get("verified")),
        }
    visiting: set[str] = set()
    visited: set[str] = set()
    cycle: list[str] = []

    def walk(node: str, stack: list[str]) -> None:
        if node not in nodes or node in visited or cycle:
            return
        if node in visiting:
            cycle.extend(stack[stack.index(node):] + [node])
            return
        visiting.add(node)
        stack.append(node)
        for dependency in nodes[node]["dependencies"]:
            walk(dependency, stack)
        stack.pop()
        visiting.remove(node)
        visited.add(node)

    for task_id in list(nodes):
        walk(task_id, [])
    if cycle:
        return {"accepted": False, "reason": "dependency cycle", "ready": [], "held": [], "waiting": [], "cycle": cycle, "cursor_called": False, "execution_allowed": False}
    held: set[str] = set()
    changed = True
    while changed:
        changed = False
        for task_id, node in nodes.items():
            if task_id in held:
                continue
            if node["blocked"] or any(dependency in held for dependency in node["dependencies"]):
                held.add(task_id)
                changed = True
    ready = []
    waiting = []
    for task_id, node in nodes.items():
        if task_id in held:
            continue
        unfinished = [dependency for dependency in node["dependencies"] if dependency not in nodes or not nodes[dependency]["complete"]]
        if unfinished:
            waiting.append(task_id)
        else:
            ready.append(task_id)
    return {"accepted": True, "reason": "", "ready": sorted(ready), "held": sorted(held), "waiting": sorted(waiting), "cycle": [], "cursor_called": False, "execution_allowed": False}


def separate_heartbeat(*, heartbeat_at: str, evidence_at: str, now: datetime, poll_seconds: int = 300, waiting: bool = False, watcher_alive: bool | None = True, query_ok: bool = True) -> dict:
    """A development-evidence timestamp does not refresh the poll heartbeat."""
    if not query_ok or watcher_alive is None:
        return {"heartbeat_at": "unknown", "evidence_at": evidence_at or "unknown", "heartbeat": "unknown", "cause": "process-query-failed", "cursor_called": False, "execution_allowed": False}
    age = _age_seconds(now, heartbeat_at)
    heartbeat = "unknown" if age is None else ("fresh" if age <= poll_seconds * 2 else "stale")
    if not watcher_alive:
        cause = "system-fault"
    elif heartbeat == "stale":
        cause = "watcher-stall"
    elif waiting:
        cause = "approval-wait"
    else:
        cause = "idle"
    return {"heartbeat_at": heartbeat_at or "unknown", "evidence_at": evidence_at or "unknown", "heartbeat": heartbeat, "cause": cause, "cursor_called": False, "execution_allowed": False}


def bind_execution_evidence(result: dict) -> dict:
    """Repository, branch, full SHA, and test evidence must agree. A co-author line is not that evidence."""
    if str(result.get("co_author") or result.get("coauthored_by") or "").strip():
        return {"verified": False, "reason": "co-author display is not execution evidence", "repository": "unknown", "branch": "unknown", "head_sha": "unknown", "cursor_called": False, "execution_allowed": False}
    reasons = []
    repository = str(result.get("repository") or "").strip()
    branch = str(result.get("branch") or "").strip()
    head = str(result.get("head_sha") or "").strip()
    if not repository:
        reasons.append("repository is required")
    if not branch:
        reasons.append("branch is required")
    if len(head) != 40 or any(char not in "0123456789abcdef" for char in head):
        reasons.append("head sha is not a full commit")
    claimed = str(result.get("claimed_sha") or "").strip()
    if claimed and claimed != head:
        reasons.append("sha mismatch")
    content = result.get("test_evidence")
    evidence = str(result.get("test_evidence_sha256") or "")
    if not isinstance(content, str) or not content or sha256(content.encode("utf-8")).hexdigest() != evidence:
        reasons.append("test evidence does not match its hash")
    return {
        "verified": not reasons,
        "reason": "; ".join(reasons),
        "repository": repository or "unknown",
        "branch": branch or "unknown",
        "head_sha": head or "unknown",
        "cursor_called": False,
        "execution_allowed": False,
    }


def wave_status(*, observation: dict, link: dict, graph: dict, heartbeat: dict, evidence: dict) -> dict:
    """Structured observations. A missing value stays unknown instead of a guessed state."""
    def known(value: object) -> object:
        return "unknown" if value is None or value == "" else value

    accepted = bool(graph.get("accepted"))
    return {
        "observation": observation,
        "source_comment_id": known(link.get("source_comment_id")),
        "reply_id": known(link.get("reply_id")),
        "retry_count": "unknown" if link.get("retry_count") is None else link.get("retry_count"),
        "ready": list(graph.get("ready") or []) if accepted else [],
        "held": list(graph.get("held") or []) if accepted else [],
        "graph_reason": graph.get("reason") or "unknown",
        "heartbeat_at": known(heartbeat.get("heartbeat_at")),
        "evidence_at": known(heartbeat.get("evidence_at")),
        "cause": known(heartbeat.get("cause")),
        "verified": evidence["verified"] if "verified" in evidence else "unknown",
        "evidence_reason": evidence.get("reason") or "unknown",
        "cursor_called": False,
        "execution_allowed": False,
        "activation_performed": False,
    }


def guard_repeat(queue: dict, source_comment_id: int) -> dict:
    """Do not prepare another receive reply for a comment the queue already answered."""
    waiting = {int(item) for item in queue.get("waiting_comments") or []}
    blocked = int(source_comment_id) in waiting
    return {
        "post": not blocked,
        "reason": "already answered" if blocked else "not yet answered",
        "cursor_called": False,
        "execution_allowed": False,
    }


def agent_readiness(*, version: str, installed: bool, approval_mode: str, billing_block_verified: bool, headless_permission_confirmed: bool) -> dict:
    """Record a version query. This does not launch Agent print mode."""
    return {
        "version": version,
        "installed": installed,
        "approval_mode": approval_mode,
        "billing_block_verified": billing_block_verified,
        "additional_cost_usd": 0,
        "headless_permission_confirmed": headless_permission_confirmed,
        "official_usage": "agent --version is a query; agent -p is a call and stays disabled",
        "call_allowed": False,
        "cursor_called": False,
        "query_performed": True,
        "launch_performed": False,
    }


OPERATOR_MONTHLY_LIMIT_KRW = 30000
OPERATOR_DAILY_LIMIT_KRW = 10000
PROPOSED_TASK_LIMIT_KRW = 1000
_BUDGET_BUFFER_BPS = 2000
KST = ZoneInfo("Asia/Seoul")


def conservative_krw(amount: int) -> int:
    """Raise a quote so tax, exchange, and fees cannot push it over the operator cap."""
    if amount < 0:
        raise ValueError("amount cannot be negative")
    return (amount * (10000 + _BUDGET_BUFFER_BPS) + 9999) // 10000


def kst_period_keys(now: datetime) -> dict:
    if now.tzinfo is None:
        raise ValueError("budget time requires a timezone")
    local = now.astimezone(KST)
    return {"month": local.strftime("%Y-%m"), "day": local.strftime("%Y-%m-%d"), "timezone": "Asia/Seoul"}


def assess_budget(*, requested_krw: int, spent_day_krw: int = 0, spent_month_krw: int = 0, reserved_day_krw: int = 0, reserved_month_krw: int = 0, usage_confirmed: bool = False, usage_delayed: bool = False, provider_cap_guaranteed: bool = False, provider_remaining_krw: int | None = None, provider_period: str = "", plan_kind: str = "", on_demand_enabled: bool = False, receipt_authenticated: bool = False, task_limit_krw: int = PROPOSED_TASK_LIMIT_KRW) -> dict:
    """Fail closed unless every cap is known. A passing assessment still does not call Agent."""
    readiness = agent_readiness(version="", installed=True, approval_mode="not-opened", billing_block_verified=False, headless_permission_confirmed=False)
    reserve = conservative_krw(requested_krw)
    reasons = []
    if usage_delayed or not usage_confirmed or provider_remaining_krw is None or not provider_cap_guaranteed:
        reasons.append("usage or provider cap is not confirmed")
    if plan_kind == "legacy" and provider_period not in {"", "monthly"}:
        reasons.append("legacy plan period is monthly")
    if plan_kind == "new" and provider_period not in {"", "weekly"}:
        reasons.append("new plan period is weekly")
    if plan_kind not in {"legacy", "new"}:
        reasons.append("plan kind is unknown")
    if not on_demand_enabled:
        reasons.append("provider additional usage is disabled")
    if requested_krw > task_limit_krw or reserve > task_limit_krw:
        reasons.append("task exceeds the proposed single-task cap")
    if spent_day_krw + reserved_day_krw + reserve > OPERATOR_DAILY_LIMIT_KRW:
        reasons.append("daily operator budget would be exceeded")
    if spent_month_krw + reserved_month_krw + reserve > OPERATOR_MONTHLY_LIMIT_KRW:
        reasons.append("monthly operator budget would be exceeded")
    if provider_remaining_krw is not None and reserve > provider_remaining_krw:
        reasons.append("provider remaining budget would be exceeded")
    if not receipt_authenticated:
        reasons.append("github comment is not an execution receipt")
    reservation_allowed = not reasons
    return {
        "requested_krw": requested_krw,
        "reserve_krw": reserve,
        "charged_krw": 0,
        "reservation_allowed": reservation_allowed,
        "execution_allowed": False,
        "cursor_called": False,
        "call_allowed": readiness["call_allowed"],
        "billing_block_verified": False,
        "prefer_included_subscription": True,
        "reason": "budget accepted for reservation only" if reservation_allowed else "; ".join(reasons),
        "daily_limit_krw": OPERATOR_DAILY_LIMIT_KRW,
        "monthly_limit_krw": OPERATOR_MONTHLY_LIMIT_KRW,
        "task_limit_krw": task_limit_krw,
    }


def account_budget_observation() -> dict:
    """The earlier Pro+ note is not a fresh account read. Missing fields stay unconfirmed."""
    return {
        "plan": "Pro+",
        "plan_kind": "legacy",
        "documented_period": "monthly",
        "new_plan_period": "weekly",
        "source": "prior evidence plus official pricing document",
        "usage_confirmed": False,
        "usage_delayed": False,
        "on_demand_enabled": False,
        "hard_cap_guaranteed": False,
        "auto_topup_enabled": False,
        "provider_remaining_krw": None,
        "cli_auth": "not-queried",
        "cli_invoked": False,
        "billing_block_verified": False,
        "charged_krw": 0,
        "cursor_called": False,
        "execution_allowed": False,
    }


def _budget_state(queue: dict, now: datetime) -> dict:
    keys = kst_period_keys(now)
    ledger = dict(queue.get("budget_ledger") or {})
    if ledger.get("month") != keys["month"] or ledger.get("day") != keys["day"]:
        spent = [item for item in ledger.get("spent") or [] if item.get("month") == keys["month"]]
        return {"month": keys["month"], "day": keys["day"], "spent": spent, "reservations": []}
    return {"month": keys["month"], "day": keys["day"], "spent": list(ledger.get("spent") or []), "reservations": list(ledger.get("reservations") or [])}


def _budget_totals(state: dict) -> dict:
    day = state["day"]
    month = state["month"]
    def total(rows, key, value):
        return sum(int(item.get("reserve_krw") or 0) for item in rows if item.get(key) == value)
    return {
        "spent_day_krw": total(state["spent"], "day", day),
        "spent_month_krw": total(state["spent"], "month", month),
        "reserved_day_krw": total(state["reservations"], "day", day),
        "reserved_month_krw": total(state["reservations"], "month", month),
    }


def reserve_budget(queue: dict, *, task_id: str, requested_krw: int, now: datetime, account: dict, receipt_authenticated: bool = False) -> dict:
    """Reserve inside the queue. The same task cannot reserve twice, and nothing is charged."""
    state = _budget_state(queue, now)
    if any(item.get("task_id") == task_id for item in state["reservations"]) or any(item.get("task_id") == task_id for item in state["spent"]):
        decision = assess_budget(requested_krw=requested_krw, usage_confirmed=False)
        decision["reservation_allowed"] = False
        decision["reason"] = "duplicate budget reservation"
        return decision
    totals = _budget_totals(state)
    decision = assess_budget(requested_krw=requested_krw, receipt_authenticated=receipt_authenticated, **totals, **{
        "usage_confirmed": bool(account.get("usage_confirmed")),
        "usage_delayed": bool(account.get("usage_delayed")),
        "provider_cap_guaranteed": bool(account.get("hard_cap_guaranteed")),
        "provider_remaining_krw": account.get("provider_remaining_krw"),
        "provider_period": str(account.get("documented_period") or ""),
        "plan_kind": str(account.get("plan_kind") or ""),
        "on_demand_enabled": bool(account.get("on_demand_enabled")),
    })
    decision["execution_allowed"] = False
    decision["cursor_called"] = False
    decision["charged_krw"] = 0
    if not decision["reservation_allowed"]:
        return decision
    state["reservations"].append({"task_id": task_id, "day": state["day"], "month": state["month"], "reserve_krw": decision["reserve_krw"], "state": "reserved"})
    queue["budget_ledger"] = state
    decision["reserved"] = True
    return decision


def release_budget(queue: dict, task_id: str) -> dict:
    ledger = dict(queue.get("budget_ledger") or {})
    before = list(ledger.get("reservations") or [])
    ledger["reservations"] = [item for item in before if item.get("task_id") != task_id]
    queue["budget_ledger"] = ledger
    return {"released": len(ledger["reservations"]) != len(before), "charged_krw": 0, "cursor_called": False, "execution_allowed": False}


def settle_budget(queue: dict, task_id: str) -> dict:
    """Move a reservation to spent. Settlement here records the hold and does not pay the provider."""
    ledger = dict(queue.get("budget_ledger") or {})
    reservations = list(ledger.get("reservations") or [])
    chosen = next((item for item in reservations if item.get("task_id") == task_id), None)
    if chosen is None:
        return {"settled": False, "charged_krw": 0, "cursor_called": False, "execution_allowed": False, "reason": "reservation is absent"}
    ledger["reservations"] = [item for item in reservations if item.get("task_id") != task_id]
    spent = list(ledger.get("spent") or [])
    spent.append({**chosen, "state": "settled"})
    ledger["spent"] = spent
    queue["budget_ledger"] = ledger
    return {"settled": True, "charged_krw": 0, "recorded_krw": int(chosen.get("reserve_krw") or 0), "cursor_called": False, "execution_allowed": False}


def control_parties(host: dict, timeline: dict, readiness: dict) -> dict:
    watchers = host.get("watchers") or []
    watcher = next((item for item in watchers if str(item.get("path") or "").lower().endswith("python.exe")), watchers[0] if watchers else {})
    code = host.get("code") or {}
    return {
        "eternion": {
            "state": "request-observed" if timeline.get("last_receive_id") else "not-observed",
            "last_comment_id": timeline.get("last_receive_id"),
            "at": timeline.get("last_receive_at") or "",
        },
        "arkaon": {
            "state": "query-failed" if host.get("query") == "failed" else ("receive-only" if watcher else "not-observed"),
            "watcher_pid": watcher.get("pid"),
            "running_matches_disk": bool(code.get("running_matches_disk")),
            "last_response_id": timeline.get("last_response_id"),
        },
        "cursor": {
            "state": _cursor_state(host),
            "ide": host.get("ide_running"),
            "agent": host.get("development_process_observed"),
            "call_allowed": False,
            "version": readiness.get("version") or "",
        },
    }


def _cursor_state(host: dict) -> str:
    if host.get("query") == "failed" or host.get("ide_running") is None:
        return "query-failed"
    if host.get("development_process_observed"):
        return "agent"
    if host.get("ide_running"):
        return "ide"
    return "not-running"


def assemble_control(*, queue: dict, records: list[dict], events: list[dict], now: datetime, readiness: dict, source: str, code: dict, queue_written_at: str = "", query_ok: bool = True, query_error: str = "") -> dict:
    if not query_ok:
        host = {
            "observed_at": _stamp(now),
            "source": source,
            "query": "failed",
            "error": query_error,
            "cursor_processes": [],
            "agent_processes": [],
            "watchers": [],
            "ide_running": None,
            "development_process_observed": None,
            "activity": {"ide": None, "agent": None, "evidence": False},
            "cursor_called": False,
            "execution_allowed": False,
        }
        watcher_alive = None
    else:
        host = observe_processes(records, observed_at=_stamp(now), source=source)
        host["query"] = "ok"
        host["activity"] = {
            "ide": host["ide_running"],
            "agent": host["development_process_observed"],
            "evidence": any(row.get("verified") for row in queue.get("verified_results") or []),
        }
        watcher_alive = bool(host["watchers"])
    host["code"] = code
    timeline = watch_timeline(queue, events, now=now, watcher_alive=watcher_alive, queue_written_at=queue_written_at)
    report = control_status(queue, image_names=[str(record.get("name") or "") for record in records])
    report["host"] = host
    report["timeline"] = timeline
    report["parties"] = control_parties(host, timeline, readiness)
    report["readiness"] = readiness
    report["readonly"] = True
    report["cursor_called"] = False
    report["restart_performed"] = False
    report["execution_allowed"] = False
    report["open_work"] = list(queue.get("open_work") or [])
    report["observation"] = observation_record(query_ok=query_ok, source=source, observed_at=queue_written_at, now=now)
    if not query_ok:
        report["process"] = {**report["process"], "cursor_process_running": None, "agent_process_running": None}
    return report


def prepare_cutover(*, pid: int, script: Path, queue_path: Path, backup_dir: Path, command: str, head_sha: str, grants_path: Path | None = None) -> dict:
    """Copy the queue and grant file, then hash the copies. The live process stays running."""
    plan = prepare_restart(pid=pid, script=script, queue_path=queue_path, backup_path=backup_dir / "queue.json")
    grants_source = grants_path.read_bytes() if grants_path is not None and grants_path.is_file() else b""
    grants_backup = backup_dir / "grants.json"
    grants_backup.write_bytes(grants_source)
    queue_hash = sha256((backup_dir / "queue.json").read_bytes()).hexdigest()
    grants_hash = sha256(grants_backup.read_bytes()).hexdigest()
    if queue_hash != sha256(queue_path.read_bytes() if queue_path.is_file() else b"{}").hexdigest():
        raise RuntimeError("queue backup hash does not match")
    plan.update({
        "command": redact_command(command),
        "command_sha256": sha256(command.encode("utf-8")).hexdigest(),
        "head_sha": head_sha,
        "queue_sha256": queue_hash,
        "grants_sha256": grants_hash,
        "grants_present": bool(grants_source),
        "single_instance": True,
        "rollback": "restore the backup over the queue only after a failed replacement has stopped; do not stop the current process",
        "trial_ready": False,
        "restart_performed": False,
        "cursor_called": False,
    })
    return plan


def read_process_records() -> dict:
    """Read Cursor, Agent, and the development watcher. A failed query is not an empty process list."""
    script = (
        "Get-CimInstance Win32_Process | Where-Object { $_.Name -in @('Cursor.exe','agent.exe') -or ($_.CommandLine -like '*development-watch.py*') } "
        "| Select-Object ProcessId,Name,ExecutablePath,CommandLine,@{Name='Started';Expression={$_.CreationDate.ToUniversalTime().ToString('o')}} "
        "| ConvertTo-Json -Compress"
    )
    try:
        completed = subprocess.run(
            ["powershell", "-NoProfile", "-Command", script],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        return {"ok": False, "error": type(error).__name__, "records": []}
    if completed.returncode != 0 or not completed.stdout.strip():
        return {"ok": False, "error": "query-failed", "records": []}
    try:
        document = json.loads(completed.stdout)
    except json.JSONDecodeError:
        return {"ok": False, "error": "query-failed", "records": []}
    rows = document if isinstance(document, list) else [document]
    records = []
    for row in rows:
        records.append({
            "pid": int(row.get("ProcessId") or 0),
            "name": str(row.get("Name") or ""),
            "path": str(row.get("ExecutablePath") or ""),
            "started_at": str(row.get("Started") or ""),
            "command": redact_command(str(row.get("CommandLine") or "")),
        })
    return {"ok": True, "error": "", "records": records}


def isolated_state(path: Path, live_path: Path) -> None:
    """A trial watcher must not use the state directory of the running watcher."""
    if path.resolve() == live_path.resolve():
        raise RuntimeError("the live watcher state is reserved until cutover approval")


_ACTIVATION_FIELDS = (
    "task_id", "comment_id", "body_sha256", "repository", "branch", "expires_at",
    "expected_pid", "expected_started_at", "expected_sha",
)


def _denied(reason: str, *, replace_flag: bool) -> dict:
    return {
        "replace_flag": bool(replace_flag),
        "operator_approved": False,
        "live_replacement_allowed": False,
        "expected_pid": None,
        "expected_sha": "",
        "digest": "",
        "reason": reason,
        "payload_sha256_matches": False,
        "operator_authenticated": False,
        "activation_performed": False,
        "cursor_called": False,
    }


def bind_activation_approval(*, task_id: str, comment_id: int, body: str, repository: str, branch: str, expires_at: str, expected_pid: int, expected_started_at: str, expected_sha: str) -> dict:
    """Bind one activation grant. The digest covers the process and the code, not only a role label."""
    payload = {
        "task_id": str(task_id),
        "comment_id": int(comment_id),
        "body_sha256": sha256(str(body).encode("utf-8")).hexdigest(),
        "repository": repository,
        "branch": branch,
        "expires_at": expires_at,
        "expected_pid": int(expected_pid),
        "expected_started_at": str(expected_started_at),
        "expected_sha": str(expected_sha),
    }
    payload["digest"] = sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
    return payload


def load_grant_document(document: object) -> list[dict]:
    """Accept only the existing grant ledger. A free-form approval object is rejected."""
    if not isinstance(document, dict) or document.get("schema_version") != "arkaon.development-grants/1":
        raise RuntimeError("approval is not in the local store")
    return [item for item in document.get("approvals") or [] if isinstance(item, dict)]


def screen_activation_grant(*, replace_flag: bool, grants: list[dict], used: list, observed: dict, identity: dict, now: datetime, task_id: str) -> dict:
    """Check one ledger grant against the process and the code. This does not stop a process."""
    matched = [item for item in grants if str(item.get("task_id") or "") == str(task_id)]
    if len(matched) != 1:
        reason = "replace flag is not operator approval" if replace_flag and not grants else "approval is not in the local store"
        if not replace_flag and not grants:
            reason = "live replacement is not approved"
        return _denied(reason, replace_flag=replace_flag)
    approval = matched[0]
    try:
        payload = {key: approval[key] for key in _ACTIVATION_FIELDS}
        payload["comment_id"] = int(payload["comment_id"])
        payload["expected_pid"] = int(payload["expected_pid"])
    except (KeyError, TypeError, ValueError):
        return _denied("approval is not in the local store", replace_flag=replace_flag)
    digest = sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
    if approval.get("digest") != digest or len(str(approval.get("digest") or "")) != 64:
        return _denied("approval changed", replace_flag=replace_flag)
    if digest in {str(item) for item in used}:
        return _denied("approval already used", replace_flag=replace_flag)
    expires = datetime.fromisoformat(str(payload["expires_at"]))
    if expires.tzinfo is None or expires <= now:
        return _denied("approval expired", replace_flag=replace_flag)
    if int(observed.get("pid") or -1) != payload["expected_pid"] or str(observed.get("started_at") or "") != str(payload["expected_started_at"]):
        return _denied("watcher identity changed", replace_flag=replace_flag)
    if not identity.get("files_match_head"):
        return _denied("imported code does not match HEAD", replace_flag=replace_flag)
    if not identity.get("sha_matches") or identity.get("head_sha") != payload["expected_sha"]:
        return _denied("code identity does not match", replace_flag=replace_flag)
    matched_hash = _denied("sha256 match is not operator authentication", replace_flag=replace_flag)
    matched_hash["payload_sha256_matches"] = True
    matched_hash["digest"] = digest
    matched_hash["expected_pid"] = payload["expected_pid"]
    matched_hash["expected_sha"] = payload["expected_sha"]
    return matched_hash


def activation_scope_digest(*, task_id: str, expected_pid: int, expected_started_at: str, expected_sha: str) -> str:
    payload = {
        "task_id": str(task_id),
        "expected_pid": int(expected_pid),
        "expected_started_at": str(expected_started_at),
        "expected_sha": str(expected_sha),
    }
    return sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def lookup_owner_approval(ledger: object, receipt_document: dict, *, source_commit_sha: str, expected_request_id: str, expected_scope_digest: str) -> dict:
    """A self-hashed grants file is not this lookup. The owner ledger must contain the receipt."""
    from apf.self_improvement_execution import ApprovalExecutionError, parse_approval_receipt

    if not isinstance(ledger, dict) or ledger.get("schema_version") != "apf.owner-approval-ledger/1.0":
        return _denied("approval is not in the owner ledger", replace_flag=False)
    try:
        receipt = parse_approval_receipt(receipt_document, source_commit_sha=source_commit_sha)
    except ApprovalExecutionError:
        return _denied("approval is not in the owner ledger", replace_flag=False)
    if receipt.request_id != expected_request_id or receipt.scope_digest != expected_scope_digest:
        return _denied("approval scope does not match", replace_flag=False)
    digest = receipt.digest()
    found = next((item for item in ledger.get("entries") or [] if isinstance(item, dict) and item.get("receipt_digest") == digest and item.get("request_id") == receipt.request_id), None)
    if found is None:
        return _denied("approval is not in the owner ledger", replace_flag=False)
    canonical = receipt.canonical_document()
    if any(found.get(key) != value for key, value in canonical.items()):
        return _denied("approval changed", replace_flag=False)
    decision = _denied("owner ledger authenticated", replace_flag=False)
    decision["operator_authenticated"] = True
    decision["digest"] = digest
    return decision


def owner_scope_allows(decision: dict, receipt_document: dict, *, path: str, operation: str) -> dict:
    """The ledger path list and operation list are the ACL. A matching digest alone does not widen them."""
    if not decision.get("operator_authenticated"):
        return decision
    paths = [str(item) for item in receipt_document.get("allowed_paths") or []]
    operations = [str(item) for item in receipt_document.get("allowed_operations") or []]
    if path not in paths:
        return _denied("approval path is outside the ledger", replace_flag=False)
    if operation not in operations:
        return _denied("approval operation is outside the ledger", replace_flag=False)
    allowed = dict(decision)
    allowed["scope_allowed"] = True
    allowed["reason"] = "owner ledger scope matches"
    return allowed


def consume_activation(queue: dict, digest: str) -> None:
    """Record one use. A second use of the same digest is rejected."""
    if digest in {str(item) for item in queue.get("used_approvals") or []}:
        raise RuntimeError("approval already used")
    queue.setdefault("used_approvals", []).append(digest)


LIVE_WATCHER_PID = 22348


def run_cutover(*, queue_path: Path, backup: dict, observed: dict, expected_pid: int, expected_started_at: str, operator: dict, stop, start, health, live_path: Path | None = None, state_path: Path | None = None, reserved_pids: set[int] | None = None, terminate=None, crash_at: str = "") -> dict:
    """Reserve, stop, start, confirm, or restore. The live watcher pid is refused before any of those steps."""
    from apf.development_relay import RelayError, load_queue, locked_update, save_queue

    outcome = {
        "activation_performed": False,
        "stopped": False,
        "started": False,
        "approval_consumed": False,
        "recovered": False,
        "cursor_called": False,
        "execution_allowed": False,
        "payload_sha256_matches": bool(operator.get("payload_sha256_matches")),
        "operator_authenticated": bool(operator.get("operator_authenticated")),
        "reason": "",
    }
    reserved = {int(item) for item in reserved_pids or set()}
    reserved.add(LIVE_WATCHER_PID)
    if int(observed.get("pid") or 0) in reserved:
        outcome["reason"] = "the live watcher is reserved" if int(observed.get("pid") or 0) == LIVE_WATCHER_PID else "the reserved watcher is not stopped"
        return outcome
    if live_path is not None and state_path is not None and Path(state_path).resolve() == Path(live_path).resolve():
        outcome["reason"] = "the live watcher state is reserved"
        return outcome
    if not operator.get("operator_authenticated"):
        outcome["reason"] = str(operator.get("reason") or "sha256 match is not operator authentication")
        return outcome
    if int(observed.get("pid") or -1) != int(expected_pid) or str(observed.get("started_at") or "") != str(expected_started_at):
        outcome["reason"] = "watcher identity changed"
        return outcome
    digest = str(operator.get("digest") or "")
    if len(digest) != 64:
        outcome["reason"] = "approval is not in the owner ledger"
        return outcome

    def reserve(queue: dict) -> None:
        used = {str(item) for item in queue.get("used_approvals") or []}
        reservations = list(queue.get("approval_reservations") or [])
        if digest in used:
            raise RelayError("approval already used")
        if any(isinstance(item, dict) and item.get("digest") == digest and item.get("state") == "reserved" for item in reservations):
            raise RelayError("approval already reserved")
        reservations.append({"digest": digest, "state": "reserved"})
        queue["approval_reservations"] = reservations

    try:
        locked_update(queue_path, reserve)
    except RelayError as error:
        outcome["reason"] = str(error)
        return outcome
    try:
        if crash_at == "after-reserve":
            raise RuntimeError("crash after reserve")
        stop(int(expected_pid))
        outcome["stopped"] = True
        new_pid = int(start())
        outcome["started"] = True
        outcome["new_pid"] = new_pid
        if not health(new_pid):
            if terminate is not None:
                terminate(new_pid)
            raise RuntimeError("new watcher failed")

        def confirm(queue: dict) -> None:
            consume_activation(queue, digest)
            queue["approval_reservations"] = [
                item for item in queue.get("approval_reservations") or []
                if not (isinstance(item, dict) and item.get("digest") == digest)
            ]

        locked_update(queue_path, confirm)
        outcome["approval_consumed"] = True
        outcome["reason"] = "isolated cutover confirmed"
        return outcome
    except Exception:
        current = load_queue(queue_path)
        restored = recover_queue(backup, current)
        restored["approval_reservations"] = [
            item for item in restored.get("approval_reservations") or []
            if not (isinstance(item, dict) and item.get("digest") == digest)
        ]
        restored["used_approvals"] = [item for item in restored.get("used_approvals") or [] if str(item) != digest]
        save_queue(queue_path, restored)
        outcome["recovered"] = True
        outcome["approval_consumed"] = False
        outcome["reason"] = "new watcher failed and the queue was restored"
        return outcome


PILOT_CYCLE_LIMIT = 2
PILOT_FRESHNESS_SECONDS = 1200


INCLUDED_MODEL = "composer-2.5"


def included_usage_gate(*, approval_mode: str, on_demand_enabled: bool | None, usage_confirmed: bool, cursor_remaining_percent: int | None, other_remaining_percent: int | None, observed_at: str, now: datetime, files_match_head: bool, head_sha: str, expected_sha: str, selected_model: str = "", fast: bool = False) -> dict:
    """Use the included subscription only. A paid reservation is not opened from this gate."""
    reasons = []
    if approval_mode != "allowlist":
        reasons.append("cli approval mode is not allowlist")
    if on_demand_enabled is not False:
        reasons.append("on-demand is not confirmed off")
    if not usage_confirmed or not isinstance(cursor_remaining_percent, int) or not isinstance(other_remaining_percent, int):
        reasons.append("included usage is not confirmed")
    elif cursor_remaining_percent <= 0:
        reasons.append("included usage is exhausted")
    try:
        observed = datetime.fromisoformat(observed_at)
        age = (now - observed).total_seconds() if observed.tzinfo is not None else None
    except (TypeError, ValueError):
        age = None
    if age is None or age < 0 or age > PILOT_FRESHNESS_SECONDS:
        reasons.append("included usage confirmation is stale")
    if not files_match_head or head_sha != expected_sha or len(str(head_sha)) != 40:
        reasons.append("code identity does not match")
    return {
        "included_path": not reasons,
        "paid_reservation": False,
        "additional_cost_krw": 0,
        "selected_model": selected_model,
        "fast": bool(fast),
        "reasons": reasons,
    }


def pilot_scope_digest(*, task_id: str, expected_pid: int, expected_started_at: str, expected_sha: str, expires_at: str, max_uses: int) -> str:
    """Bind the watcher, the code, the expiry, and the use count. A later edit breaks this digest."""
    payload = {
        "task_id": str(task_id),
        "expected_pid": int(expected_pid),
        "expected_started_at": str(expected_started_at),
        "expected_sha": str(expected_sha),
        "expires_at": str(expires_at),
        "max_uses": int(max_uses),
    }
    return sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def pilot_ledger_path() -> Path:
    root = os.environ.get("LOCALAPPDATA") or str(Path.home())
    return Path(root) / "ARKAON" / "pilot-execution-ledger.json"


def _pilot_entry(ledger: object, request_id: str) -> dict | None:
    if not isinstance(ledger, dict):
        return None
    matches = [item for item in ledger.get("entries") or [] if isinstance(item, dict) and item.get("request_id") == request_id]
    return matches[0] if len(matches) == 1 else None


def pilot_preflight(*, usage: dict, ledger: object, receipt_document: dict | None, source_commit_sha: str, expected_request_id: str, expected_scope_digest: str, now: datetime, paths: list[str], operations: list[str]) -> dict:
    """Read expiry, process identity, and the use count from the owner ledger. Caller arguments cannot supply them."""
    reasons = list(usage.get("reasons") or [])
    authenticated = False
    entry = _pilot_entry(ledger, expected_request_id)
    if receipt_document is None or entry is None:
        reasons.append("approval is not in the owner ledger")
    else:
        decision = lookup_owner_approval(ledger, receipt_document, source_commit_sha=source_commit_sha, expected_request_id=expected_request_id, expected_scope_digest=str(entry.get("scope_digest") or ""))
        authenticated = bool(decision.get("operator_authenticated"))
        if not authenticated:
            reasons.append(str(decision.get("reason") or "approval is not in the owner ledger"))
        else:
            for path in paths:
                for operation in operations:
                    scoped = owner_scope_allows(decision, receipt_document, path=path, operation=operation)
                    if not scoped.get("scope_allowed"):
                        reasons.append(str(scoped.get("reason") or "approval scope does not match"))
        binding = ("expires_at", "expected_pid", "expected_started_at", "expected_sha", "max_uses")
        if any(entry.get(key) in (None, "") for key in binding):
            reasons.append("approval binding is incomplete")
        else:
            try:
                digest = pilot_scope_digest(task_id=expected_request_id, expected_pid=int(entry["expected_pid"]), expected_started_at=str(entry["expected_started_at"]), expected_sha=str(entry["expected_sha"]), expires_at=str(entry["expires_at"]), max_uses=int(entry["max_uses"]))
                expires = datetime.fromisoformat(str(entry["expires_at"]))
                consumed = int(entry.get("consumed") or 0)
                maximum = int(entry["max_uses"])
            except (TypeError, ValueError):
                digest = ""
                expires = None
                consumed = PILOT_CYCLE_LIMIT
                maximum = 0
            if digest != str(entry.get("scope_digest") or "") or digest != expected_scope_digest:
                reasons.append("approval scope does not match")
            if expires is None or expires.tzinfo is None or expires <= now:
                reasons.append("approval expired")
            if maximum != PILOT_CYCLE_LIMIT or consumed >= maximum or consumed < 0:
                reasons.append("approval use count is exhausted")
            if str(entry.get("model") or "") != INCLUDED_MODEL or bool(entry.get("fast")) or usage.get("selected_model") != INCLUDED_MODEL or bool(usage.get("fast")):
                reasons.append("selected model is outside the included pool")
    unique = list(dict.fromkeys(reasons))
    allowed = not unique
    return {
        "operator_authenticated": authenticated,
        "included_cycle_allowed": allowed and "RUN_INCLUDED_CYCLE" in operations,
        "live_replacement_allowed": allowed and "WATCHER_REPLACE" in operations,
        "live_call_allowed": allowed and "RUN_INCLUDED_CYCLE" in operations,
        "cursor_called": False,
        "additional_cost_krw": 0,
        "paid_reservation": False,
        "reason": "pilot preflight passed" if allowed else "; ".join(unique),
    }


def operator_next_action(reason: str) -> str:
    """One operator step. The execution entry reads the ledger and does not write it."""
    text = str(reason or "")
    if "approval is not in the owner ledger" in text or "approval binding is incomplete" in text or "approval scope does not match" in text:
        return "승인 화면의 영수증을 로컬 승인 원장에 직접 저장하라"
    if "included usage" in text or "on-demand" in text:
        return "포함 사용량 재조회가 성공한 뒤 같은 실행 진입점을 다시 실행하라"
    if "selected model" in text:
        return "포함 풀의 Composer 2.5를 선택한 뒤 같은 실행 진입점을 다시 실행하라"
    if "approval expired" in text or "approval use count" in text:
        return "만료되지 않고 횟수가 남은 영수증을 로컬 승인 원장에 직접 저장하라"
    return "실행 진입점 execute_included_cycles 가 승인 원장을 읽은 뒤에만 호출한다"


def operator_approval_page(document: dict) -> str:
    """Show the receipt the operator must save. This page does not write the ledger."""
    body = json.dumps(document, ensure_ascii=False, indent=2, sort_keys=True)
    path = str(pilot_ledger_path())
    return "\n".join((
        "<!DOCTYPE html>",
        "<html lang=\"ko\"><head><meta charset=\"utf-8\"><title>로컬 승인</title></head>",
        "<body style=\"background:#ffffff;color:#111111;font-family:sans-serif\">",
        "<h1>로컬 승인</h1>",
        "<p>이 화면은 승인 파일을 저장하지 않는다.</p>",
        f"<p>저장 경로: {_text(path)}</p>",
        "<p>실행 진입점: execute_included_cycles</p>",
        "<p>운영자가 아래 영수증을 그 경로에 직접 저장한 뒤에만 호출이 가능하다.</p>",
        f"<pre>{_text(body)}</pre>",
        "</body></html>",
    ))


def run_pilot_cycles(queue: dict, tasks: list[dict], worker, *, backup: dict, armed: bool) -> dict:
    """Run at most two isolated cycles. The second starts only after the first is verified, then automatic execution stops."""
    calls = []
    if not armed or queue.get("pilot_stopped"):
        return {"completed": 0, "auto_execute": False, "cursor_called": False, "additional_cost_krw": 0, "recovered": False, "reason": "automatic execution is stopped", "calls": calls}
    for task in tasks[:PILOT_CYCLE_LIMIT]:
        task_id = str(task.get("task_id") or "")
        known = [item for item in queue.get("pilot_cycles") or [] if isinstance(item, dict)]
        if any(item.get("task_id") == task_id for item in known) or any(item.get("task_id") == task_id for item in queue.get("pilot_reservations") or []):
            queue["pilot_stopped"] = True
            return {"completed": len(known), "auto_execute": False, "cursor_called": False, "additional_cost_krw": 0, "recovered": False, "reason": "duplicate pilot cycle", "calls": calls}
        if known and not known[-1].get("verified"):
            return {"completed": len(known), "auto_execute": False, "cursor_called": False, "additional_cost_krw": 0, "recovered": False, "reason": "previous cycle is not verified", "calls": calls}
        if task.get("crash_before"):
            restored = recover_queue(backup, queue)
            queue.clear()
            queue.update(restored)
            queue["pilot_stopped"] = True
            return {"completed": len(queue.get("pilot_cycles") or []), "auto_execute": False, "cursor_called": False, "additional_cost_krw": 0, "recovered": True, "reason": "pilot crashed and the queue was restored", "calls": calls}
        queue.setdefault("pilot_reservations", []).append({"task_id": task_id, "state": "reserved"})
        outcome = worker(task)
        calls.append(task_id)
        if outcome.get("cursor_called"):
            queue["pilot_reservations"] = [item for item in queue.get("pilot_reservations") or [] if item.get("task_id") != task_id]
            queue["pilot_stopped"] = True
            return {"completed": len(queue.get("pilot_cycles") or []), "auto_execute": False, "cursor_called": True, "additional_cost_krw": 0, "recovered": False, "reason": "mock worker called Cursor and was stopped", "calls": calls}
        if not outcome.get("ok") or not outcome.get("verified"):
            restored = recover_queue(backup, queue)
            restored["pilot_reservations"] = [item for item in restored.get("pilot_reservations") or [] if item.get("task_id") != task_id]
            queue.clear()
            queue.update(restored)
            queue["pilot_stopped"] = True
            return {"completed": len(queue.get("pilot_cycles") or []), "auto_execute": False, "cursor_called": False, "additional_cost_krw": 0, "recovered": True, "reason": "pilot cycle failed and the queue was restored", "calls": calls}
        queue["pilot_reservations"] = [item for item in queue.get("pilot_reservations") or [] if item.get("task_id") != task_id]
        queue.setdefault("pilot_cycles", []).append({"task_id": task_id, "verified": True, "head_sha": str(outcome.get("head_sha") or ""), "cursor_called": False, "additional_cost_krw": 0})
    queue["pilot_stopped"] = True
    return {"completed": len(queue.get("pilot_cycles") or []), "auto_execute": False, "cursor_called": False, "additional_cost_krw": 0, "recovered": False, "reason": "pilot cycles finished and automatic execution stopped", "calls": calls}


def exchange_watcher(*, preflight: dict, observed: dict, expected_pid: int, expected_started_at: str, backup_matches: bool, stop, start, health, terminate, queue: dict, backup: dict, restart=None) -> dict:
    """Stop the observed watcher only after preflight allows that pid. Failure restarts the previous watcher and terminates only the new pid."""
    if not preflight.get("live_replacement_allowed"):
        return {"stopped": False, "started": False, "recovered": False, "cursor_called": False, "restarted_pid": None, "reason": str(preflight.get("reason") or "live replacement is not approved")}
    identity = confirm_watcher_identity(observed, expected_pid=expected_pid)
    if not identity["same_process"] or str(observed.get("started_at") or "") != str(expected_started_at):
        return {"stopped": False, "started": False, "recovered": False, "cursor_called": False, "restarted_pid": None, "reason": "watcher identity changed"}
    if not backup_matches:
        return {"stopped": False, "started": False, "recovered": False, "cursor_called": False, "restarted_pid": None, "reason": "watcher backup does not match"}
    stopped = []
    new_pid = None
    try:
        stop(int(expected_pid))
        stopped.append(int(expected_pid))
        new_pid = int(start())
        if not health(new_pid):
            if terminate is not None:
                terminate(new_pid)
            raise RuntimeError("new watcher failed")
        return {"stopped": True, "started": True, "new_pid": new_pid, "recovered": False, "cursor_called": False, "restarted_pid": None, "reason": "watcher exchange confirmed"}
    except Exception:
        restarted = None
        restart_healthy = False
        if stopped:
            if restart is None:
                note = "previous watcher was not restarted"
            else:
                restarted = int(restart())
                restart_healthy = bool(health(restarted))
                note = "previous watcher restarted" if restart_healthy else "previous watcher restart failed"
        else:
            note = "previous watcher was not stopped"
        restored = recover_queue(backup, queue)
        queue.clear()
        queue.update(restored)
        return {"stopped": bool(stopped), "started": False, "recovered": True, "cursor_called": False, "terminated_old": False, "restarted_pid": restarted, "restart_healthy": restart_healthy, "reason": "watcher exchange failed and the queue was restored; " + note}


def official_included_command(prompt: str, *, model: str = INCLUDED_MODEL) -> list[str]:
    """The official CLI shape for one included-pool call. This function does not launch it."""
    if model != INCLUDED_MODEL:
        raise RuntimeError("selected model is outside the included pool")
    command = ["agent", "--print", "--model", model, "--output-format", "text", prompt]
    if {"--force", "--yolo", "--trust", "--auto-review"} & set(command):
        raise RuntimeError("security bypass is not allowed")
    return command


def verify_cycle_evidence(result: dict, *, expected_sha: str) -> bool:
    """The adapter's own cursor_called flag is not evidence. Tests, SHA, and zero extra cost are."""
    if result.get("adapter") != "official-cli":
        return False
    if str(result.get("head_sha") or "") != expected_sha or len(expected_sha) != 40:
        return False
    if result.get("tests_passed") is not True:
        return False
    if int(result.get("additional_cost_krw") or 0) != 0:
        return False
    return True


def _mutate_pilot_ledger(path: Path, change) -> None:
    from apf.self_improvement_execution import _atomic_json, _exclusive_lock

    lock_path = path.with_suffix(path.suffix + ".lock")
    descriptor = _exclusive_lock(lock_path, "PILOT_LEDGER_BUSY")
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
        change(document)
        _atomic_json(path, document)
    finally:
        os.close(descriptor)
        lock_path.unlink(missing_ok=True)


def reserve_pilot_use(path: Path, request_id: str, task_id: str) -> dict:
    """Reserve one of the two persisted attempts. A second reservation of the same task is refused."""
    result = {"reserved": False, "reason": "approval is not in the owner ledger"}

    def change(document: dict) -> None:
        entry = _pilot_entry(document, request_id)
        if entry is None:
            return
        consumed = int(entry.get("consumed") or 0)
        reservations = [item for item in entry.get("reservations") or [] if isinstance(item, dict)]
        if consumed + len(reservations) >= int(entry.get("max_uses") or 0):
            result["reason"] = "approval use count is exhausted"
            return
        if any(item.get("task_id") == task_id for item in reservations):
            result["reason"] = "duplicate pilot cycle"
            return
        reservations.append({"task_id": task_id, "state": "reserved"})
        entry["reservations"] = reservations
        result["reserved"] = True
        result["reason"] = "pilot attempt reserved"

    _mutate_pilot_ledger(path, change)
    return result


def confirm_pilot_use(path: Path, request_id: str, task_id: str) -> dict:
    result = {"consumed": False}

    def change(document: dict) -> None:
        entry = _pilot_entry(document, request_id)
        if entry is None:
            return
        reservations = [item for item in entry.get("reservations") or [] if isinstance(item, dict)]
        if not any(item.get("task_id") == task_id for item in reservations):
            return
        entry["reservations"] = [item for item in reservations if item.get("task_id") != task_id]
        entry["consumed"] = int(entry.get("consumed") or 0) + 1
        result["consumed"] = True

    _mutate_pilot_ledger(path, change)
    return result


def release_pilot_use(path: Path, request_id: str, task_id: str) -> dict:
    """Drop a reservation after a crash or a failed result. The consumed count stays unchanged."""
    result = {"released": False}

    def change(document: dict) -> None:
        entry = _pilot_entry(document, request_id)
        if entry is None:
            return
        before = [item for item in entry.get("reservations") or [] if isinstance(item, dict)]
        entry["reservations"] = [item for item in before if item.get("task_id") != task_id]
        result["released"] = len(entry["reservations"]) != len(before)

    _mutate_pilot_ledger(path, change)
    return result


def execute_included_cycles(*, ledger_path: Path, tasks: list[dict], usage_reader, adapter, verifier, now: datetime, backup: dict) -> dict:
    """Recheck included usage before every live call. The ledger is read and consumed, never created here."""
    calls = []
    if not ledger_path.is_file():
        reason = "approval is not in the owner ledger"
        return {"completed": 0, "cursor_called": False, "additional_cost_krw": 0, "calls": calls, "reason": reason, "operator_action": operator_next_action(reason), "entry": "execute_included_cycles"}
    for task in list(tasks)[:PILOT_CYCLE_LIMIT]:
        task_id = str(task.get("task_id") or "")
        try:
            reading = usage_reader()
        except Exception:
            reading = {}
        usage = included_usage_gate(
            approval_mode=str(reading.get("approval_mode") or ""),
            on_demand_enabled=reading.get("on_demand_enabled"),
            usage_confirmed=bool(reading.get("usage_confirmed")),
            cursor_remaining_percent=reading.get("cursor_remaining_percent"),
            other_remaining_percent=reading.get("other_remaining_percent"),
            observed_at=str(reading.get("observed_at") or ""),
            now=now,
            files_match_head=bool(reading.get("files_match_head")),
            head_sha=str(reading.get("head_sha") or ""),
            expected_sha=str(reading.get("expected_sha") or ""),
            selected_model=str(reading.get("selected_model") or ""),
            fast=bool(reading.get("fast")),
        )
        try:
            ledger = json.loads(ledger_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            ledger = None
        entry = _pilot_entry(ledger, str(reading.get("request_id") or task.get("request_id") or ""))
        preflight = pilot_preflight(
            usage=usage,
            ledger=ledger,
            receipt_document=reading.get("receipt"),
            source_commit_sha=str(reading.get("source_commit_sha") or ""),
            expected_request_id=str(reading.get("request_id") or ""),
            expected_scope_digest=str(entry.get("scope_digest") or "") if entry else "",
            now=now,
            paths=list(reading.get("paths") or []),
            operations=list(reading.get("operations") or []),
        )
        if not preflight["live_call_allowed"]:
            return {"completed": len(calls), "cursor_called": False, "additional_cost_krw": 0, "calls": calls, "reason": preflight["reason"], "operator_action": operator_next_action(preflight["reason"]), "entry": "execute_included_cycles"}
        reserved = reserve_pilot_use(ledger_path, str(reading.get("request_id") or ""), task_id)
        if not reserved["reserved"]:
            return {"completed": len(calls), "cursor_called": False, "additional_cost_krw": 0, "calls": calls, "reason": reserved["reason"], "operator_action": operator_next_action(reserved["reason"]), "entry": "execute_included_cycles"}
        if task.get("crash_after_reserve"):
            release_pilot_use(ledger_path, str(reading.get("request_id") or ""), task_id)
            restored = recover_queue(backup, {"pilot_cycles": list(calls)})
            return {"completed": len(calls), "cursor_called": bool(calls), "additional_cost_krw": 0, "calls": calls, "recovered": True, "restored_cycles": restored.get("pilot_cycles"), "reason": "pilot crashed and the reservation was released", "operator_action": "", "entry": "execute_included_cycles"}
        outcome = adapter(task)
        if not verifier(outcome):
            release_pilot_use(ledger_path, str(reading.get("request_id") or ""), task_id)
            return {"completed": len(calls), "cursor_called": bool(outcome.get("cursor_called")), "additional_cost_krw": 0, "calls": calls, "reason": "pilot result was not independently verified", "operator_action": "", "entry": "execute_included_cycles"}
        confirm_pilot_use(ledger_path, str(reading.get("request_id") or ""), task_id)
        calls.append({"task_id": task_id, "cursor_called": True, "verified": True, "head_sha": str(outcome.get("head_sha") or ""), "additional_cost_krw": 0})
    return {"completed": len(calls), "cursor_called": bool(calls), "additional_cost_krw": 0, "auto_execute": False, "calls": calls, "reason": "pilot cycles finished and automatic execution stopped", "operator_action": "", "entry": "execute_included_cycles"}


def controller_capabilities(*, blocked: str = "") -> list[dict]:
    """Twelve control functions. A blocked function does not remove the others."""
    rows = [
        ("상태 인식", "observe_processes, read_process_records, watcher_code_version", "실행 중 프로세스의 메모리 모듈은 읽지 않는다", "src/apf/development_control.py", "Win32 process query", "query failure stays process-query-failed", "keep the last observation"),
        ("교신", "plan_watch, publish, guard_repeat", "운영 프로세스는 수신 전용 구코드다", "scripts/development-watch.py", "GitHub issue 191", "fixture null cannot fetch", "leave waiting_comments unchanged when publish fails"),
        ("공정 관리", "empty_queue open_work, collaboration_bridge", "일곱 공정은 이름만 유지되고 구현이 끝나지 않았다", "src/apf/development_relay.py", "queue schema", "open_work survives load", "recover_queue unions current records"),
        ("작업 배정", "plan_watch, development_executor.run_task", "Cursor 배정은 호출 금지를 유지한다", "src/apf/development_watch.py", "receive-only queue", "cursor_called stays false", "do not drop unprocessed rows"),
        ("판단", "judge_case, plan_cycle, evaluate_judgments", "판단 정확도는 검증된 성과가 아니다", "src/apf/collaboration_bridge.py", "experience store", "fixed cases stay hold or prevent", "do not apply a judgment as execution"),
        ("정체 감지", "watch_timeline, analyze_stall", "정체는 마지막 기록 시각이며 프로세스 종료와 구분된다", "src/apf/development_control.py", "queue mtime and poll interval", "stale write is watcher-stall", "do not restart from a stall classification"),
        ("복구", "recover_queue, locked_update, prepare_restart", "복구 절차는 격리 시험에서만 실행한다", "src/apf/development_control.py", "backup bytes", "new records survive a failed cutover", "union backup with records written after it"),
        ("권한 통제", "lookup_owner_approval, run_cutover, claim_single_instance", "SHA256 일치는 운영자 인증이 아니다", "src/apf/self_improvement_execution.py", "owner approval ledger", "forged grants and reuse are refused", "release the reservation without consuming it"),
        ("비용 통제", "agent_readiness, CURSOR_PROBE", "billing_block_verified는 false다", "src/apf/development_executor.py", "local policy", "additional_cost_usd stays 0", "do not launch a paid call"),
        ("성과 검증", "self_review, verified_results", "design_score와 AUDIT_PASS 문장은 완료가 아니다", "src/apf/collaboration_bridge.py", "git commit evidence", "verified_state requires evidence", "keep claimed_state separate from verified_state"),
        ("경험 학습", "record_experience, reuse_lesson, learning_report", "학습 정확도는 unverified다", "src/apf/collaboration_engine.py", "experience DNA fields", "reuse changes only the defined cases", "do not treat a lesson as an approval"),
        ("통합 관제", "assemble_control, status_document, control_parties", "관제 화면은 조회이고 실행 버튼이 없다", "src/apf/development_control.py", "the eleven functions above", "secrets render as redacted", "stop only the temporary page server"),
    ]
    return [
        {
            "name": name,
            "existing": existing,
            "gap": gap,
            "files": files,
            "dependencies": dependencies,
            "test": test,
            "recovery": recovery,
            "blocked": name == blocked,
            "continues": name != blocked,
            "evidence_is_not_a_claimed_state": True,
        }
        for name, existing, gap, files, dependencies, test, recovery in rows
    ]


def execution_module_paths(repo: Path) -> list[str]:
    """The watcher script and every imported apf module are the code that would run."""
    root = repo.resolve()
    paths = []
    script = root / "scripts" / "development-watch.py"
    if script.is_file():
        paths.append("scripts/development-watch.py")
    for module in list(sys.modules.values()):
        file = getattr(module, "__file__", None)
        if not file:
            continue
        resolved = Path(file).resolve()
        try:
            relative = resolved.relative_to(root).as_posix()
        except ValueError:
            continue
        if relative.startswith("src/apf/") and relative.endswith(".py"):
            paths.append(relative)
    return sorted(set(paths))


def live_entry_decision(argv: list[str], repo: Path, *, now: datetime | None = None, identity: dict | None = None, observed: dict | None = None, grants: list[dict] | None = None, used: list | None = None) -> dict:
    """Decide whether the live directory may be opened. A failed check returns before that directory is used."""
    replace_flag = "--replace-live" in argv
    moment = now or datetime.now(timezone.utc)
    if grants is None:
        try:
            grants = _grants_from_argv(argv)
        except RuntimeError as error:
            return _denied(str(error), replace_flag=replace_flag)
    if not grants:
        reason = "replace flag is not operator approval" if replace_flag else "live replacement is not approved"
        return _denied(reason, replace_flag=replace_flag)
    task_id = str(grants[0].get("task_id") or "") if len(grants) == 1 else ""
    expected = str(grants[0].get("expected_sha") or "") if len(grants) == 1 else ""
    checked = identity if identity is not None else read_worktree_identity(repo, expected, execution_module_paths(repo))
    if not checked.get("files_match_head"):
        return _denied("imported code does not match HEAD", replace_flag=replace_flag)
    supplied = ""
    if "--code-sha" in argv:
        supplied = str(argv[argv.index("--code-sha") + 1])
    if supplied and supplied != checked.get("head_sha"):
        return _denied("supplied code sha does not match HEAD", replace_flag=replace_flag)
    watcher = observed if observed is not None else _observed_watcher()
    if watcher is None:
        return _denied("process-query-failed", replace_flag=replace_flag)
    return screen_activation_grant(
        replace_flag=replace_flag,
        grants=grants,
        used=list(used or []),
        observed=watcher,
        identity=checked,
        now=moment,
        task_id=task_id,
    )


def _grants_from_argv(argv: list[str]) -> list[dict]:
    flag = "--grants" if "--grants" in argv else ("--approval" if "--approval" in argv else "")
    if not flag:
        return []
    path = Path(argv[argv.index(flag) + 1])
    if not path.is_file():
        return []
    return load_grant_document(json.loads(path.read_text(encoding="utf-8")))


def _observed_watcher() -> dict | None:
    query = read_process_records()
    if not query.get("ok"):
        return None
    rows = [
        row for row in query.get("records") or []
        if str(row.get("path") or "").lower().endswith("python.exe")
        and "development-watch.py" in str(row.get("command") or "")
        and "--state" in str(row.get("command") or "")
    ]
    if len(rows) != 1:
        return {"pid": 0, "started_at": ""}
    return {"pid": int(rows[0]["pid"]), "started_at": str(rows[0]["started_at"])}


def require_live_entry(decision: dict, directory: Path) -> dict:
    """Create the live directory only after the gate allows it."""
    if not decision.get("live_replacement_allowed"):
        raise RuntimeError(str(decision.get("reason") or "live replacement is not approved"))
    directory.mkdir(parents=True, exist_ok=True)
    return decision


def load_fixture_document(document: object) -> list:
    """A fixture must be a comment list. Null is not permission to contact GitHub."""
    if not isinstance(document, list):
        raise RuntimeError("a fixture cannot fall back to GitHub")
    return document


def begin_delivery(queue: dict, action: dict, *, already_posted: bool) -> dict:
    """Count a retry only when an earlier publish failure exists. The first attempt is not a retry."""
    source = int(action.get("source_comment_id") or 0)
    if already_posted:
        return {"attempt": False, "reason": "already answered", "retry": False}
    failures = [
        item for item in queue.get("failures") or []
        if int(item.get("comment_id") or -1) == source and item.get("reason") == "publish failed"
    ]
    if failures:
        queue.setdefault("retries", []).append({"source_comment_id": source, "attempt": len(failures)})
    return {"attempt": True, "reason": "publish", "retry": bool(failures)}


def note_publish_failure(queue: dict, action: dict) -> None:
    queue.setdefault("failures", []).append({
        "comment_id": int(action.get("source_comment_id") or 0),
        "reason": "publish failed",
    })


def replacement_authorization(*, replace_flag: bool, approval: dict | None, observed: dict | None = None, identity: dict | None = None, now: datetime | None = None, used: list | None = None) -> dict:
    """A command flag or a free-form JSON file is not an operator grant."""
    if not isinstance(approval, dict) or "digest" not in approval:
        reason = "replace flag is not operator approval" if replace_flag else "approval is not in the local store"
        return _denied(reason, replace_flag=replace_flag)
    return screen_activation_grant(
        replace_flag=replace_flag,
        grants=[approval],
        used=list(used or []),
        observed=observed or {},
        identity=identity or {},
        now=now or datetime.now(timezone.utc),
        task_id=str(approval.get("task_id") or ""),
    )


def publish_allowed(*, fixture: bool, requested: bool) -> bool:
    """A fixture run cannot post to GitHub, even when publishing was requested."""
    if fixture:
        return False
    return bool(requested)


def compare_git_identity(*, head_sha: str, expected_sha: str, committed: dict, worktree: dict) -> dict:
    """The executed SHA is the Git object id. A caller-supplied label is not that id."""
    names = sorted(set(committed) | set(worktree))
    mismatched = [path for path in names if committed.get(path) != worktree.get(path)]
    return {
        "head_sha": head_sha,
        "expected_sha": expected_sha,
        "sha_matches": bool(expected_sha) and head_sha == expected_sha,
        "files_match_head": bool(committed) and not mismatched,
        "mismatched": mismatched,
        "activation_performed": False,
    }


def read_worktree_identity(repo: Path, expected_sha: str, paths: list[str]) -> dict:
    """Hash the checked-out files against HEAD. This does not start or stop a process."""
    head = _git(repo, ["rev-parse", "HEAD"])
    committed = {rel: _git(repo, ["rev-parse", f"HEAD:{rel}"]) for rel in paths}
    worktree = {rel: _git(repo, ["hash-object", "--", rel]) for rel in paths}
    return compare_git_identity(head_sha=head, expected_sha=expected_sha, committed=committed, worktree=worktree)


def _git(repo: Path, args: list[str]) -> str:
    completed = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=True)
    return completed.stdout.strip()


def confirm_backup_hash(queue_path: Path, backup_path: Path) -> dict:
    source = queue_path.read_bytes() if queue_path.is_file() else b""
    copy = backup_path.read_bytes() if backup_path.is_file() else b""
    source_hash = sha256(source).hexdigest()
    copy_hash = sha256(copy).hexdigest()
    return {
        "bytes": len(source),
        "queue_sha256": source_hash,
        "backup_sha256": copy_hash,
        "matches": source == copy and bool(source),
        "activation_performed": False,
    }


def confirm_watcher_identity(record: dict, *, expected_pid: int) -> dict:
    """Record the running watcher. This does not stop it."""
    pid = int(record.get("pid") or 0)
    started = str(record.get("started_at") or "")
    path = str(record.get("path") or "")
    return {
        "pid": pid,
        "started_at": started,
        "path": path,
        "pid_matches": pid == int(expected_pid) and pid > 0,
        "same_process": pid == int(expected_pid) and bool(started) and bool(path),
        "stopped": False,
        "activation_performed": False,
    }


def recover_queue(backup: dict, current: dict) -> dict:
    """Keep records written after the backup. Recovery does not drop the newer queue."""
    from apf.development_relay import empty_queue

    merged = empty_queue()
    merged.update(current or {})
    for key in ("waiting_comments", "used_approvals", "seen_comments", "failures", "unprocessed", "retries", "posted_replies", "bridge_queue", "verified_results", "approval_bindings", "approval_reservations", "pilot_cycles", "pilot_reservations"):
        merged[key] = _union(backup.get(key), (current or {}).get(key))
    preserved = dict(backup.get("preserved_fields") or {})
    preserved.update((current or {}).get("preserved_fields") or {})
    merged["preserved_fields"] = preserved
    if not merged.get("open_work"):
        merged["open_work"] = list(empty_queue()["open_work"])
    return merged


def _union(left: object, right: object) -> list:
    result = []
    seen = set()
    for item in list(left or []) + list(right or []):
        marker = json.dumps(item, sort_keys=True, ensure_ascii=False) if isinstance(item, (dict, list)) else str(item)
        if marker in seen:
            continue
        seen.add(marker)
        result.append(item)
    return result


def first_poll_plan(queue: dict, source_comment_id: int, *, code_sha: str) -> dict:
    """Describe the first isolated poll. This function does not publish to GitHub."""
    guard = guard_repeat(queue, source_comment_id)
    return {
        "code_sha": code_sha,
        "github_post": False,
        "post_when_approved": guard["post"],
        "reason": guard["reason"],
        "steps": [
            "run once with an isolated state directory and --no-publish",
            "confirm the process wrote this code sha",
            "confirm the live watcher pid is still the only publisher",
            "publish only after cutover approval and only if this comment is not already answered",
        ],
        "cursor_called": False,
        "restart_performed": False,
        "execution_allowed": False,
    }


def single_task_handoff_plan(*, task_id: str, version: str) -> dict:
    """Reserve one future Agent call. Nothing is launched here."""
    return {
        "task_id": task_id,
        "version": version,
        "official_usage": "agent --version is a query; a later approved call would be one agent -p task and would not change this code",
        "approval_mode": "not-opened",
        "billing_block_verified": False,
        "additional_cost_usd": 0,
        "ready": False,
        "call_allowed": False,
        "cursor_called": False,
        "launch_performed": False,
    }
