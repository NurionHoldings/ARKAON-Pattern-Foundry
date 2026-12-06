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
        f"<p>조회 시각: {_text(host.get('observed_at') or timeline.get('observed_at') or '')}</p>",
        f"<p>관측 출처: {_text(host.get('source') or 'queue')}</p>",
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


def replacement_authorization(*, replace_flag: bool, approval: dict | None) -> dict:
    """A command flag does not approve replacement. Both the flag and an operator record are required."""
    record = approval or {}
    approved = (
        record.get("approved") is True
        and bool(record.get("task_id"))
        and record.get("expected_pid") is not None
        and bool(record.get("expected_sha"))
    )
    allowed = bool(replace_flag) and approved
    if replace_flag and not approved:
        reason = "replace flag is not operator approval"
    elif approved and not replace_flag:
        reason = "operator approval does not select the live directory by itself"
    elif not allowed:
        reason = "live replacement is not approved"
    else:
        reason = "operator approval and replace flag are both present"
    return {
        "replace_flag": bool(replace_flag),
        "operator_approved": approved,
        "live_replacement_allowed": allowed,
        "expected_pid": record.get("expected_pid"),
        "expected_sha": str(record.get("expected_sha") or ""),
        "reason": reason,
        "activation_performed": False,
        "cursor_called": False,
    }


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
    for key in ("waiting_comments", "used_approvals", "seen_comments", "failures", "unprocessed", "retries", "posted_replies", "bridge_queue", "verified_results", "approval_bindings"):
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
