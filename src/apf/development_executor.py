"""Run an approved ledger task. Cursor is not called until cost is known to be zero."""
from __future__ import annotations

import json
import os
import re
import subprocess
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from threading import Event
from time import monotonic
from typing import Callable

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


_MANIFEST = ".asv-local-task.json"
_PROMPT = (
    "Read .asv-local-task.json in this isolated workspace. Perform only the approved task "
    "and file changes. Do not publish, deploy, invoke another agent, or change configuration outside scope."
)
_EXECUTION_TIMEOUT_SECONDS = 600


class DispatchBlocked(RuntimeError):
    pass


@dataclass(frozen=True)
class _PreparedLaunch:
    workspace: Path
    isolation_root: Path
    journal: object
    head: str
    pid: int
    started_at: str
    observed_scope: dict
    terminate_tree: Callable[[subprocess.Popen], None]


def _protected_launch_host(_task_id: str) -> _PreparedLaunch:
    # Only a protected local installer may supply a host that verifies the enrolled
    # owner journal, fresh included usage, provider billing block, native RUN policy,
    # immutable manifest, and OS containment/teardown before returning a workspace.
    # The current checkout has no such integration. No caller/CLI/remote toggle.
    raise DispatchBlocked("protected Windows launch host and provider cost evidence unavailable")


def _task_digest(workspace: Path, task_id: str, intent_digest: str) -> str:
    path = workspace / _MANIFEST
    if path.resolve(strict=True) != path or not path.is_file():
        raise DispatchBlocked("protected task manifest is unavailable")
    with path.open("rb") as stream:
        raw = stream.read(65537)
    if len(raw) > 65536:
        raise DispatchBlocked("protected task manifest exceeds size limit")
    try:
        manifest = json.loads(raw)
        if (
            set(manifest) != {"task_id", "intent_digest", "instructions"}
            or manifest["task_id"] != task_id or manifest["intent_digest"] != intent_digest
            or not isinstance(manifest["instructions"], str) or not manifest["instructions"].strip()
        ):
            raise ValueError("unexpected manifest")
    except (KeyError, TypeError, ValueError):
        raise DispatchBlocked("protected task manifest does not match local scope") from None
    # Bind the actual protected file bytes, not a GitHub body or its deduplication key.
    return sha256(raw).hexdigest()


def _cursor_argv(node: Path, entry: Path, workspace: Path, model: str) -> list[str]:
    from apf.supervisor_activation import MODELS

    if model not in MODELS:
        raise DispatchBlocked("model is not an allowed normal-speed GPT-6.2 model")
    return [str(node), str(entry), "--print", "--sandbox", "enabled",
            "--model", model, "--workspace", str(workspace), "--", _PROMPT]


def _run_cursor_process(
    argv: list[str], workspace: Path, env: dict[str, str], *,
    terminate_tree: Callable[[subprocess.Popen], None], cancel: Event,
) -> dict:
    """Run the pinned invocation inside an already contained host; discard both streams."""
    started = monotonic()
    spawned = False
    code = None
    status = "launch-error"
    if cancel.is_set():
        return {"status": "cancelled", "exit_code": None, "elapsed_ms": 0, "spawned": False}
    try:
        process = subprocess.Popen(
            argv, cwd=workspace, env=env, shell=False, stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        spawned = True
        deadline = started + _EXECUTION_TIMEOUT_SECONDS
        while True:
            remaining = deadline - monotonic()
            if cancel.is_set() or remaining <= 0:
                status = "cancelled" if cancel.is_set() else "timeout"
                try:
                    terminate_tree(process)
                    code = process.wait(timeout=5)
                except (OSError, RuntimeError, subprocess.SubprocessError):
                    status = "cleanup-unverified"
                break
            try:
                code = process.wait(timeout=min(remaining, 0.25))
            except subprocess.TimeoutExpired:
                continue
            status = "exited" if code == 0 else "exit-error"
            break
    except (OSError, RuntimeError, subprocess.SubprocessError):
        status = "cleanup-unverified" if spawned else "launch-error"
        if spawned:
            try:
                terminate_tree(process)
            except (OSError, RuntimeError, subprocess.SubprocessError):
                pass
    return {"status": status, "exit_code": code, "elapsed_ms": round((monotonic() - started) * 1000),
            "spawned": spawned}


def dispatch_local_task(task_id: str, *, cancel: Event | None = None) -> dict:
    """Local-only bridge. The receive-only watcher has no entry into this function."""
    if not isinstance(task_id, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,127}", task_id):
        raise DispatchBlocked("invalid local task identifier")
    cancel = cancel if cancel is not None else Event()
    if cancel.is_set():
        return {"status": "cancelled-before-consumption", "attempted": False, "actual_cost_krw": None}
    host = _protected_launch_host(task_id)
    from apf.cli_readiness_probe import _ENV_KEYS, _installed_bundle

    workspace = host.workspace.resolve(strict=True)
    root = host.isolation_root.resolve(strict=True)
    if workspace != host.workspace or not workspace.is_dir() or root not in workspace.parents:
        raise DispatchBlocked("workspace is outside the protected isolation root")
    digest = _task_digest(workspace, task_id, host.observed_scope["intent_digest"])
    node, entry = _installed_bundle()
    argv = _cursor_argv(node, entry, workspace, host.observed_scope["model"])
    env = {key: os.environ[key] for key in _ENV_KEYS if key in os.environ}
    if cancel.is_set():
        return {"status": "cancelled-before-consumption", "attempted": False, "actual_cost_krw": None}
    ordinal = host.journal.consume_before_launch(
        digest, head=host.head, pid=host.pid, started_at=host.started_at,
        now=datetime.now(timezone.utc), observed_scope=host.observed_scope, require_process_receipt=True,
    )
    outcome = _run_cursor_process(argv, workspace, env, terminate_tree=host.terminate_tree, cancel=cancel)
    receipt = host.journal.record_process_receipt(ordinal, outcome)
    return {**outcome, "ordinal": ordinal, "attempted": True, "actual_cost_krw": None,
            "process_receipt_sha256": receipt, "verified": False}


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
