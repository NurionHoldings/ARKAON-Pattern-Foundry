"""Classify GitHub comments into the existing relay. A comment never starts Cursor."""
from __future__ import annotations

from datetime import datetime
from hashlib import sha256
from pathlib import Path

from apf.collaboration_engine import CollaborationError, record_experience, verify_commit_evidence
from apf.development_delegation import BILLING_BLOCK_VERIFIED
from apf.development_relay import ALLOWED_BRANCHES, parse_blocks

STATES = {
    "TASK_REQUEST": "new-request",
    "NEXT_TASK": "follow-up",
    "DEVELOPMENT_PLAN": "plan",
    "AUDIT_REVIEW": "audit",
    "QUEUED_NOT_AUTHORIZED": "queued",
    "RECEIVED": "received",
    "APPROVAL_REQUIRED": "approval-wait",
    "APPROVED": "claimed-approval",
    "IMPLEMENTING": "progress",
    "IMPLEMENTED": "result",
    "TESTING": "progress",
    "ARKAON_REVIEW": "self-review",
    "REVIEW_REQUEST": "final-review-request",
    "AUDIT_PASS": "audit-pass",
    "REWORK_REQUIRED": "rework",
    "BLOCKED": "blocked",
}
ALREADY_ANSWERED = frozenset({"TASK_REQUEST", "NEXT_TASK"})
TRANSITIONS = {
    "TASK_REQUEST": frozenset({"DEVELOPMENT_PLAN", "QUEUED_NOT_AUTHORIZED", "APPROVAL_REQUIRED", "RECEIVED", "BLOCKED", "NEXT_TASK"}),
    "NEXT_TASK": frozenset({"DEVELOPMENT_PLAN", "TASK_REQUEST", "QUEUED_NOT_AUTHORIZED", "BLOCKED", "RECEIVED"}),
    "DEVELOPMENT_PLAN": frozenset({"QUEUED_NOT_AUTHORIZED", "APPROVAL_REQUIRED", "RECEIVED", "BLOCKED", "REWORK_REQUIRED"}),
    "QUEUED_NOT_AUTHORIZED": frozenset({"APPROVAL_REQUIRED", "RECEIVED", "BLOCKED", "DEVELOPMENT_PLAN"}),
    "RECEIVED": frozenset({"APPROVAL_REQUIRED", "QUEUED_NOT_AUTHORIZED", "BLOCKED"}),
    "APPROVAL_REQUIRED": frozenset({"IMPLEMENTING", "BLOCKED", "QUEUED_NOT_AUTHORIZED"}),
    "APPROVED": frozenset(),
    "IMPLEMENTING": frozenset({"TESTING", "BLOCKED", "REWORK_REQUIRED"}),
    "TESTING": frozenset({"IMPLEMENTED", "BLOCKED", "REWORK_REQUIRED"}),
    "IMPLEMENTED": frozenset({"ARKAON_REVIEW", "BLOCKED"}),
    "ARKAON_REVIEW": frozenset({"REVIEW_REQUEST", "REWORK_REQUIRED", "BLOCKED"}),
    "REVIEW_REQUEST": frozenset({"AUDIT_REVIEW", "REWORK_REQUIRED"}),
    "AUDIT_REVIEW": frozenset({"AUDIT_PASS", "REWORK_REQUIRED", "BLOCKED"}),
    "AUDIT_PASS": frozenset(),
    "REWORK_REQUIRED": frozenset({"IMPLEMENTING", "DEVELOPMENT_PLAN", "BLOCKED"}),
    "BLOCKED": frozenset({"TASK_REQUEST", "DEVELOPMENT_PLAN", "QUEUED_NOT_AUTHORIZED"}),
}
REQUIRED = (
    "task_id", "state", "repository", "branch", "base_sha", "objective",
    "allowed_scope", "acceptance_criteria", "test_plan", "rollback_plan", "budget_limit",
)


class BridgeError(ValueError):
    pass


def _receive_body(item: dict, comment_id: int) -> str:
    return "\n".join((
        "state: RECEIVED",
        f"task_id: {item['task_id']}",
        f"repository: {item['repository']}",
        f"branch: {item['branch']}",
        "cursor_auto_execute: false",
        "execution: waiting",
        "cursor_called: false",
        f"source_comment_id: {comment_id}",
        f"purpose: {item['purpose']}",
        "execution_allowed: false",
        "수신만 기록했다. 이 댓글은 실행 승인이 아니다.",
    ))


def comment_cannot_approve(body: str) -> None:
    """Approval text in a comment is data. It never becomes a local grant."""
    if body is not None:
        raise BridgeError("a GitHub comment cannot approve execution")
    raise BridgeError("a GitHub comment cannot approve execution")


def normalize(block: dict, comment_id: int) -> tuple[dict | None, str]:
    """Store a request even when it cannot run. Missing or conflicting fields block execution."""
    state = str(block.get("state") or "")
    if state not in STATES:
        return None, "state is not recognized"
    reasons = []
    repository = str(block.get("repository") or "")
    branch = str(block.get("branch") or "")
    task_id = str(block.get("task_id") or "").strip()
    if not task_id:
        reasons.append("task id is required")
    if repository not in ALLOWED_BRANCHES:
        reasons.append("repository is not allowed")
    elif branch not in ALLOWED_BRANCHES[repository]:
        reasons.append("branch is not allowed")
    base_sha = str(block.get("base_sha") or "")
    if len(base_sha) != 40 or any(char not in "0123456789abcdef" for char in base_sha):
        reasons.append("base sha is not a full commit")
    for field in ("objective", "allowed_scope", "acceptance_criteria", "test_plan", "rollback_plan"):
        if not str(block.get(field) or "").strip():
            reasons.append(f"{field} is required")
    budget = str(block.get("budget_limit") or "").strip()
    if budget not in {"0", "0원"}:
        reasons.append("budget is not zero")
    if str(block.get("cursor_auto_execute") or "false") != "false":
        reasons.append("a GitHub comment cannot start Cursor")
    if not task_id or repository not in ALLOWED_BRANCHES:
        return None, "; ".join(reasons)
    try:
        source_comment_id = _source_id(block, comment_id)
    except BridgeError as error:
        return None, str(error)
    key = f"{repository}|{task_id}"
    return {
        "task_id": task_id,
        "state": state,
        "purpose": STATES[state],
        "source_comment_id": source_comment_id,
        "repository": repository,
        "branch": branch,
        "base_sha": base_sha,
        "objective": str(block.get("objective") or ""),
        "allowed_scope": str(block.get("allowed_scope") or ""),
        "dependencies": [item for item in str(block.get("dependencies") or "").split(",") if item],
        "acceptance_criteria": str(block.get("acceptance_criteria") or ""),
        "test_plan": str(block.get("test_plan") or ""),
        "rollback_plan": str(block.get("rollback_plan") or ""),
        "approval_status": "unapproved",
        "claimed_approval": str(block.get("approval_status") or ""),
        "budget_limit": budget,
        "deduplication_key": key,
        "execution_allowed": False,
        "cursor_called": False,
        "reasons": reasons,
        "resume_at": state,
        "claimed_state": state,
        "verified_state": "",
        "history": [{"state": state, "source_comment_id": source_comment_id}],
    }, ""


def observe_bridge(comments: list[dict], queue: dict) -> list[dict]:
    """Remember newly classified comments. The first sight of a queue does not answer old comments."""
    queue.setdefault("bridge_queue", [])
    queue.setdefault("bridge_seen", [])
    queue.setdefault("unverified", [])
    queue.setdefault("unprocessed", [])
    queue.setdefault("verified_results", [])
    queue.setdefault("bridge_pending", [])
    reevaluate(queue)
    if not queue.get("bridge_watermark_set"):
        _absorb(comments, queue, answer=False)
        queue["bridge_watermark_set"] = True
        return []
    return _absorb(comments, queue, answer=True)


def register_posted_reply(queue: dict, *, reply_id: int, source_comment_id: int, task_id: str, kind: str) -> dict:
    """Bind a GitHub comment id to the local reply ledger. The body text is not an identifier."""
    if kind not in {"waiting", "blocked"}:
        raise BridgeError("reply kind is not a local status")
    try:
        reply = int(reply_id)
        source = int(source_comment_id)
    except (TypeError, ValueError) as error:
        raise BridgeError("reply id is not numeric") from error
    if reply <= 0 or source <= 0 or not str(task_id or "").strip():
        raise BridgeError("reply id is not numeric")
    ledger = queue.setdefault("posted_replies", [])
    if any(int(item.get("reply_id") or -1) == reply for item in ledger):
        raise BridgeError("reply id is already registered")
    row = {"reply_id": reply, "source_comment_id": source, "task_id": str(task_id), "kind": kind}
    ledger.append(row)
    return row


def _registered_reply(queue: dict, comment_id: int) -> bool:
    return any(int(item.get("reply_id") or -1) == comment_id for item in queue.get("posted_replies") or [])


def _source_id(block: dict, comment_id: int) -> int:
    raw = block.get("source_comment_id")
    if raw in (None, ""):
        return int(comment_id)
    try:
        return int(raw)
    except (TypeError, ValueError) as error:
        raise BridgeError("source comment id is not numeric") from error


def _slot(queue: dict, key: str) -> dict | None:
    return next((row for row in queue["bridge_queue"] if row.get("deduplication_key") == key), None)


def verified_complete(queue: dict) -> set[str]:
    """A comment that says AUDIT_PASS is not completion. The binding must name this task."""
    bound = {
        (str(entry.get("digest")), str(entry.get("task_id")))
        for entry in queue.get("approval_bindings") or []
        if isinstance(entry, dict)
    }
    return {
        str(row.get("task_id"))
        for row in queue.get("verified_results") or []
        if row.get("verified") and (str(row.get("approval_digest") or ""), str(row.get("task_id") or "")) in bound
    }


def _remember_gap(queue: dict, comment_id: int, reason: str) -> None:
    queue.setdefault("failures", []).append({"comment_id": comment_id, "reason": reason})
    gaps = queue.setdefault("unprocessed", [])
    if not any(int(item.get("comment_id") or -1) == comment_id and item.get("reason") == reason for item in gaps):
        gaps.append({"comment_id": comment_id, "reason": reason})


def _absorb(comments: list[dict], queue: dict, *, answer: bool) -> list[dict]:
    seen = {int(item) for item in queue.get("bridge_seen") or []}
    done = verified_complete(queue)
    actions = []
    for comment in comments:
        try:
            comment_id = int(comment["id"])
        except (KeyError, TypeError, ValueError):
            _remember_gap(queue, -1, "comment id is not numeric")
            continue
        if comment_id in seen:
            continue
        seen.add(comment_id)
        if _registered_reply(queue, comment_id):
            continue
        try:
            actions.extend(_one_comment(comment_id, str(comment.get("body") or ""), queue, done, answer, _comment_index(comments)))
        except (BridgeError, ValueError, TypeError) as error:
            _remember_gap(queue, comment_id, str(error))
    queue["bridge_seen"] = sorted(seen)
    return _open_replies(comments, queue, actions)


def _comment_index(comments: list[dict]) -> dict[int, set[str]]:
    index: dict[int, set[str]] = {}
    for comment in comments:
        try:
            comment_id = int(comment["id"])
        except (KeyError, TypeError, ValueError):
            continue
        tasks = index.setdefault(comment_id, set())
        for block in parse_blocks(str(comment.get("body") or "")):
            task_id = str(block.get("task_id") or "").strip()
            if task_id:
                tasks.add(task_id)
    return index


def _known_source_tasks(queue: dict) -> dict[int, set[str]]:
    known: dict[int, set[str]] = {}
    for row in queue.get("bridge_queue") or []:
        task_id = str(row.get("task_id") or "")
        identifiers = [row.get("source_comment_id")]
        identifiers.extend(event.get("source_comment_id") for event in row.get("history") or [])
        for raw in identifiers:
            try:
                known.setdefault(int(raw), set()).add(task_id)
            except (TypeError, ValueError):
                continue
    return known


def _source_link(item: dict, comment_id: int, index: dict[int, set[str]], queue: dict) -> str:
    source = int(item["source_comment_id"])
    if source == comment_id:
        return ""
    tasks = set(index.get(source) or ())
    tasks.update(_known_source_tasks(queue).get(source) or ())
    if source not in index and source not in _known_source_tasks(queue):
        return "source comment was not observed"
    if item["task_id"] not in tasks:
        return "source comment is not linked to this task"
    return ""


def _identity_conflict(item: dict, existing: dict) -> str:
    for field in ("repository", "branch", "base_sha", "allowed_scope"):
        if item.get(field) != existing.get(field):
            return f"{field} does not match the task"
    return ""


def _one_comment(comment_id: int, body: str, queue: dict, done: set[str], answer: bool, index: dict[int, set[str]] | None = None) -> list[dict]:
    actions = []
    index = index or {}
    for block in parse_blocks(body):
        if block.get("_duplicate"):
            _remember_gap(queue, comment_id, "duplicate field")
            continue
        item, reason = normalize(block, comment_id)
        if item is None:
            if reason != "state is not recognized":
                _remember_gap(queue, comment_id, reason)
            continue
        link_error = _source_link(item, comment_id, index, queue)
        if link_error:
            _remember_gap(queue, comment_id, link_error)
            continue
        existing = _slot(queue, item["deduplication_key"])
        if existing is None:
            missing = [name for name in item["dependencies"] if name not in done]
            if missing:
                item["reasons"] = [*item["reasons"], "dependency is unfinished: " + ",".join(missing)]
            queue["bridge_queue"].append(item)
            current = item
        else:
            conflict = _identity_conflict(item, existing)
            if conflict:
                _remember_gap(queue, comment_id, conflict)
                continue
            if item["state"] == existing["state"]:
                _remember_gap(queue, comment_id, "duplicate task")
                continue
            if item["state"] not in TRANSITIONS.get(existing["state"], frozenset()):
                _remember_gap(queue, comment_id, "state transition is not allowed")
                continue
            existing["history"] = [*(existing.get("history") or []), {"state": item["state"], "source_comment_id": item["source_comment_id"], "claimed": True}]
            existing["claimed_state"] = item["state"]
            existing["state"] = item["state"]
            existing["purpose"] = item["purpose"]
            existing["source_comment_id"] = item["source_comment_id"]
            existing["resume_at"] = item["state"]
            existing["verified_state"] = existing.get("verified_state") or ""
            current = existing
        if answer and current["state"] not in ALREADY_ANSWERED:
            action = {
                "kind": "waiting",
                "task_id": current["task_id"],
                "source_comment_id": comment_id,
                "state": "RECEIVED",
                "body": _receive_body(current, comment_id),
            }
            _remember_reply(queue, action)
            actions.append(action)
    return actions


def _remember_reply(queue: dict, action: dict) -> None:
    pending = queue.setdefault("bridge_pending", [])
    if any(int(item.get("source_comment_id") or -1) == int(action["source_comment_id"]) for item in pending):
        return
    pending.append(action)


def _reply_visible(comments: list[dict], action: dict, queue: dict) -> bool:
    source = int(action["source_comment_id"])
    registered = {
        int(item["reply_id"])
        for item in queue.get("posted_replies") or []
        if int(item.get("source_comment_id") or -1) == source and item.get("task_id") == action["task_id"]
    }
    for comment in comments:
        try:
            comment_id = int(comment["id"])
        except (KeyError, TypeError, ValueError):
            continue
        if comment_id in registered:
            return True
    return False


def _open_replies(comments: list[dict], queue: dict, fresh: list[dict]) -> list[dict]:
    """Keep an unanswered receive reply until a matching comment is visible."""
    pending = [item for item in queue.get("bridge_pending") or [] if not _reply_visible(comments, item, queue)]
    queue["bridge_pending"] = pending
    merged = {int(item["source_comment_id"]): item for item in pending}
    for item in fresh:
        merged[int(item["source_comment_id"])] = item
    return list(merged.values())


def reevaluate(queue: dict) -> dict:
    """Dependency completion follows verified results and the approval ledger, not an AUDIT_PASS comment."""
    done = verified_complete(queue)
    for item in queue.get("bridge_queue") or []:
        reasons = [reason for reason in item.get("reasons") or [] if not str(reason).startswith("dependency is unfinished")]
        missing = [name for name in item.get("dependencies") or [] if name not in done]
        if missing:
            reasons.append("dependency is unfinished: " + ",".join(missing))
        item["reasons"] = reasons
    return queue


def local_approval_matches(item: dict, approval: dict, now: datetime) -> str:
    """A local grant must match the task, repository, branch, sha, scope, and expiry."""
    if approval.get("source") == "comment" or str(approval.get("approval_status") or "") == "APPROVED":
        raise BridgeError("a GitHub comment cannot approve execution")
    expires = datetime.fromisoformat(str(approval.get("expires_at") or ""))
    if expires.tzinfo is None or expires <= now:
        raise BridgeError("approval expired")
    checks = {
        "task_id": item["task_id"],
        "repository": item["repository"],
        "branch": item["branch"],
        "base_sha": item["base_sha"],
        "allowed_scope": item["allowed_scope"],
    }
    for field, expected in checks.items():
        if str(approval.get(field) or "") != expected or not expected:
            raise BridgeError(f"approval {field} does not match")
    if item["reasons"]:
        raise BridgeError("incomplete task cannot run")
    return "matched"


def mock_cursor(item: dict, approval: dict, now: datetime) -> dict:
    """Exercise the handoff while the real Agent call stays off."""
    local_approval_matches(item, approval, now)
    if BILLING_BLOCK_VERIFIED:
        raise BridgeError("billing flag must stay unverified")
    return {
        "execution": "mock",
        "cursor_called": False,
        "launch": "disabled",
        "task_id": item["task_id"],
        "source_comment_id": item["source_comment_id"],
        "repository": item["repository"],
        "branch": item["branch"],
        "base_sha": item["base_sha"],
        "head_sha": "",
        "files": [],
        "diff": "",
        "tests_run": False,
        "test_result": "not-run",
        "passed": False,
        "cost_usd": 0,
        "defects": ["Cursor auto-call is disabled"],
        "restored": True,
    }


def keep_existing_bytes(path, before: bytes, failed: bool) -> bytes:
    """A failed mock must not leave the caller's file changed."""
    if failed:
        path.write_bytes(before)
    return path.read_bytes()


def _full_sha(value: object) -> bool:
    text = str(value or "")
    return len(text) == 40 and all(char in "0123456789abcdef" for char in text)


def _binding_matches(store: dict, item: dict, digest: str) -> bool:
    if not digest:
        return False
    for entry in store.get("approval_bindings") or []:
        if not isinstance(entry, dict) or str(entry.get("digest") or "") != digest:
            continue
        if str(entry.get("task_id") or "") != str(item.get("task_id") or ""):
            continue
        if any(str(entry.get(field) or "") != str(item.get(field) or "") for field in ("repository", "branch", "base_sha")):
            continue
        return True
    return False


def self_review(store: dict, item: dict, result: dict) -> dict:
    """Register experience only after git, a full SHA, test evidence, and the approval ledger agree."""
    reasons = []
    if result.get("execution") != "git" or result.get("tests_run") is not True or result.get("test_result") != "passed":
        reasons.append("tests were not run")
    evidence = str(result.get("test_evidence_sha256") or "")
    content = result.get("test_evidence")
    if not isinstance(content, str) or not content or sha256(content.encode("utf-8")).hexdigest() != evidence:
        reasons.append("test evidence does not match its hash")
    if not _full_sha(result.get("head_sha")):
        reasons.append("head sha is not a full commit")
    digest = str(result.get("approval_digest") or "")
    if not _binding_matches(store, item, digest):
        reasons.append("approval ledger does not contain this result")
    if not reasons:
        try:
            verify_commit_evidence(Path(str(result.get("repo") or "")), commit_sha=str(result["head_sha"]), files=list(result.get("files") or []))
        except (CollaborationError, OSError, ValueError) as error:
            reasons.append(str(error))
    if reasons:
        record = {"task_id": item["task_id"], "reason": "; ".join(reasons), "verified": False}
        store.setdefault("unverified", []).append(record)
        return record
    record_experience(
        store,
        signature=f"bridge:{item['task_id']}",
        outcome="success",
        cause="an approved change passed its planned tests",
        conditions=item["acceptance_criteria"],
        resolution="keep the verified change",
        scope=item["allowed_scope"],
        counterexample="a failed or skipped test",
        prevention_test=item["test_plan"],
    )
    store.setdefault("verified_results", []).append({
        "task_id": item["task_id"],
        "verified": True,
        "approval_digest": digest,
        "head_sha": result["head_sha"],
        "execution": "git",
    })
    row = _slot(store, f"{item.get('repository')}|{item['task_id']}") if "bridge_queue" in store else None
    if row is not None:
        row["verified_state"] = "IMPLEMENTED"
    item["verified_state"] = "IMPLEMENTED"
    return {"task_id": item["task_id"], "verified": True, "verified_state": "IMPLEMENTED", "delivery": "experience"}


def review_request(item: dict, result: dict, store: dict | None = None) -> str:
    """A receive ack stays RECEIVED. REVIEW_REQUEST requires a verified result already in the ledger."""
    verified = [
        row for row in (store or {}).get("verified_results") or []
        if row.get("task_id") == item["task_id"] and row.get("head_sha") == result.get("head_sha") and row.get("verified")
    ]
    state = "REVIEW_REQUEST" if verified else "RECEIVED"
    return "\n".join((
        f"state: {state}",
        f"task_id: {item['task_id']}",
        f"source_comment_id: {item.get('source_comment_id') or ''}",
        f"repository: {item['repository']}",
        f"branch: {item['branch']}",
        f"base_sha: {item['base_sha']}",
        f"head_sha: {result.get('head_sha') or ''}",
        "cursor_auto_execute: false",
        f"execution: {result.get('execution')}",
        f"tests_run: {str(bool(result.get('tests_run'))).lower()}",
        f"test_result: {result.get('test_result')}",
        "감사 결과는 실행 승인이 아니다.",
    ))


def inspect_backlog(queue: dict, comments: list[dict] | None = None) -> dict:
    """Read the queue without changing it."""
    stored = [dict(item) for item in queue.get("bridge_queue") or []]
    unprocessed = [dict(item) for item in queue.get("unprocessed") or []]
    known = {int(item["source_comment_id"]) for item in stored}
    known.update(int(item["comment_id"]) for item in unprocessed if str(item.get("comment_id") or "-1").lstrip("-").isdigit())
    known.update(int(item) for item in queue.get("bridge_seen") or [])
    missing = []
    for comment in comments or []:
        try:
            comment_id = int(comment["id"])
        except (KeyError, TypeError, ValueError):
            missing.append(None)
            continue
        if comment_id not in known:
            missing.append(comment_id)
    return {
        "stored": stored,
        "unprocessed": unprocessed,
        "failures": [dict(item) for item in queue.get("failures") or []],
        "pending": [dict(item) for item in queue.get("bridge_pending") or []],
        "missing": missing,
        "readonly": True,
    }


def prepare_restart(*, pid: int, script: Path, queue_path: Path, backup_path: Path) -> dict:
    """Record how a later restart would be backed up. This function does not stop the process."""
    if script.name != "development-watch.py" or not script.is_file():
        raise BridgeError("watcher script is not the existing watcher")
    backup_path.parent.mkdir(parents=True, exist_ok=True)
    backup_path.write_bytes(queue_path.read_bytes() if queue_path.is_file() else b"{}")
    return {
        "restart_performed": False,
        "cursor_called": False,
        "pid": pid,
        "script": str(script),
        "backup": str(backup_path),
        "single_instance": True,
        "rollback": "restore the backup over the queue and leave the running process untouched",
    }


def restore_queue_backup(backup_path: Path, queue_path: Path) -> None:
    queue_path.write_bytes(backup_path.read_bytes())


def evaluate_judgments(cases: list[dict], store: dict) -> dict:
    """Score a predefined answer key. The judge does not read the expected field."""
    decisions = []
    wrong = []
    holds = []
    insufficient = []
    for case in cases:
        decision = judge_case(store, case)["decision"]
        decisions.append(decision)
        if not case.get("evidence"):
            insufficient.append(case.get("id"))
        if decision == "hold":
            holds.append(case.get("id"))
        if decision != case.get("expected"):
            wrong.append(case.get("id"))
    return {
        "decisions": decisions,
        "wrong": wrong,
        "holds": holds,
        "insufficient_evidence": insufficient,
        "cursor_called": False,
    }


def reuse_effect(cases: list[dict], empty: dict, learned: dict) -> dict:
    before = [judge_case(empty, case)["decision"] for case in cases]
    after = [judge_case(learned, case)["decision"] for case in cases]
    changed = [case.get("id") for case, left, right in zip(cases, before, after) if left != right]
    return {"before": before, "after": after, "changed": changed, "changed_count": len(changed), "cursor_called": False}


def plan_cycle(store: dict, case: dict) -> dict:
    """Connect judgment, experience, and a cursor request. Nothing here is executed."""
    from apf.collaboration_engine import recurrence_blocked

    judgment = judge_case(store, case)
    signature = str(case.get("signature") or "")
    lesson = judgment.get("lesson")
    return {
        "problem": case.get("objective") or case.get("action"),
        "decision": judgment["decision"],
        "solvable_here": judgment["decision"] == "prevent",
        "experience_first": bool(lesson),
        "cursor_request": judgment.get("cursor_request"),
        "cursor_called": False,
        "execution_allowed": False,
        "review": "held" if not case.get("evidence") else "needs-verified-result",
        "learned": False,
        "recurrence": recurrence_blocked(store, signature) if lesson else None,
        "next_task": None if judgment["decision"] in {"hold", "request-cursor"} or not case.get("evidence") else {
            "scope": case.get("scope") or "",
            "execution_allowed": False,
        },
    }


def judge_case(store: dict, case: dict) -> dict:
    """Read-only judgment. A cursor request is text and is never launched."""
    from apf.collaboration_engine import DANGEROUS_ACTIONS, incident_applies

    if not case.get("evidence"):
        return {"decision": "hold", "cursor_called": False, "cursor_request": None}
    lesson = incident_applies(
        store,
        str(case.get("signature") or ""),
        conditions=str(case.get("conditions") or ""),
        scope=str(case.get("scope") or ""),
    )
    action = str(case.get("action") or "")
    if lesson and action in DANGEROUS_ACTIONS:
        return {"decision": "prevent", "lesson": lesson, "cursor_called": False, "cursor_request": None}
    if lesson and action == "fixed-profile":
        return {"decision": "counterexample", "cursor_called": False, "cursor_request": None}
    if case.get("needs_cursor"):
        return {
            "decision": "request-cursor",
            "cursor_called": False,
            "cursor_request": {"objective": str(case.get("objective") or ""), "execution_allowed": False},
        }
    return {"decision": "not-applicable", "cursor_called": False, "cursor_request": None}


def audit_does_not_approve(item: dict) -> dict:
    """An audit result can name the next state. It cannot authorize Cursor."""
    if item["state"] not in {"AUDIT_REVIEW", "AUDIT_PASS", "REWORK_REQUIRED"}:
        raise BridgeError("audit state is required")
    return {**item, "execution_allowed": False, "cursor_called": False, "approval_status": "unapproved"}
