"""Read-only development control. This module does not call Cursor or restart the watcher."""
from __future__ import annotations

import html
import json
import subprocess
from datetime import datetime, timezone
from hashlib import sha256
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


def _text(value: object) -> str:
    return html.escape(str(value), quote=True)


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
        "<body>",
        "<h1>개발 관제</h1>",
        "<p>이 화면은 조회용이다. Cursor를 호출하지 않았고 감시기를 재시작하지 않았다.</p>",
        f"<p>Cursor 프로세스: {str(process['cursor_process_running']).lower()}</p>",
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
        f"<p>조회 시각: {_text(host.get('observed_at') or timeline.get('observed_at') or '')}</p>",
        f"<p>관측 출처: {_text(host.get('source') or 'queue')}</p>",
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
        redacted = "[redacted]" if any(token in command.lower() for token in ("token", "secret", "bearer", "password")) else command
        item = {
            "pid": int(record.get("pid") or 0),
            "path": str(record.get("path") or ""),
            "started_at": str(record.get("started_at") or ""),
        }
        if name == "cursor.exe":
            cursors.append(item)
        if name == "agent.exe" or "agent -p" in command.lower():
            agents.append({**item, "command": redacted})
        launched = "development-watch.py" in command and "--state" in command
        collector = any(marker in command for marker in ("Get-CimInstance", "ConvertTo-Json", " -c ", "-c @"))
        if launched and not collector:
            watchers.append({**item, "command": redacted})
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


def watch_timeline(queue: dict, events: list[dict], *, now: datetime, watcher_alive: bool, queue_written_at: str = "") -> dict:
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
    if not watcher_alive or queue.get("stopped"):
        cause = "system-fault"
    elif failures:
        cause = "test-failure" if any("test" in str(item.get("reason") or "") for item in failures) else "system-fault"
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
        "retry_count": len(failures),
        "unprocessed": len(queue.get("unprocessed") or []),
        "development": "verified" if evidence_at else "no verified development evidence",
        "review": "" if not reviews else str(max(reviews, key=lambda item: item["created_at"])["id"]),
        "cursor_called": False,
        "execution_allowed": False,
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
            "state": "receive-only" if watcher else "not-observed",
            "watcher_pid": watcher.get("pid"),
            "running_matches_disk": bool(code.get("running_matches_disk")),
            "last_response_id": timeline.get("last_response_id"),
        },
        "cursor": {
            "state": "development" if host.get("development_process_observed") else ("ide" if host.get("ide_running") else "not-observed"),
            "call_allowed": False,
            "version": readiness.get("version") or "",
        },
    }


def assemble_control(*, queue: dict, records: list[dict], events: list[dict], now: datetime, readiness: dict, source: str, code: dict, queue_written_at: str = "") -> dict:
    host = observe_processes(records, observed_at=_stamp(now), source=source)
    host["code"] = code
    timeline = watch_timeline(queue, events, now=now, watcher_alive=bool(host["watchers"]), queue_written_at=queue_written_at)
    report = control_status(queue, image_names=[str(record.get("name") or "") for record in records])
    report["host"] = host
    report["timeline"] = timeline
    report["parties"] = control_parties(host, timeline, readiness)
    report["readiness"] = readiness
    report["readonly"] = True
    report["cursor_called"] = False
    report["restart_performed"] = False
    report["execution_allowed"] = False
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
        "command": command,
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


def read_process_records() -> list[dict]:
    """Read Cursor, Agent, and the development watcher. Other command lines are not collected."""
    script = (
        "Get-CimInstance Win32_Process | Where-Object { $_.Name -in @('Cursor.exe','agent.exe') -or ($_.CommandLine -like '*development-watch.py*') } "
        "| Select-Object ProcessId,Name,ExecutablePath,CommandLine,@{Name='Started';Expression={$_.CreationDate.ToUniversalTime().ToString('o')}} "
        "| ConvertTo-Json -Compress"
    )
    completed = subprocess.run(
        ["powershell", "-NoProfile", "-Command", script],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if completed.returncode != 0 or not completed.stdout.strip():
        return []
    document = json.loads(completed.stdout)
    rows = document if isinstance(document, list) else [document]
    records = []
    for row in rows:
        started = row.get("Started") or ""
        records.append({
            "pid": int(row.get("ProcessId") or 0),
            "name": str(row.get("Name") or ""),
            "path": str(row.get("ExecutablePath") or ""),
            "started_at": str(started),
            "command": str(row.get("CommandLine") or ""),
        })
    return records
