"""Classify GitHub comments into the existing relay. A comment never starts Cursor."""
from __future__ import annotations

from datetime import datetime

from apf.collaboration_engine import record_experience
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
REQUIRED = (
    "task_id", "state", "repository", "branch", "base_sha", "objective",
    "allowed_scope", "acceptance_criteria", "test_plan", "rollback_plan", "budget_limit",
)


class BridgeError(ValueError):
    pass


def _receive_body(item: dict, comment_id: int) -> str:
    return "\n".join((
        "state: REVIEW_REQUEST",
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
    key = str(block.get("deduplication_key") or f"{repository}|{task_id}")
    return {
        "task_id": task_id,
        "state": state,
        "purpose": STATES[state],
        "source_comment_id": int(block.get("source_comment_id") or comment_id),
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
    }, ""


def observe_bridge(comments: list[dict], queue: dict) -> list[dict]:
    """Remember newly classified comments. The first sight of a queue does not answer old comments."""
    queue.setdefault("bridge_queue", [])
    queue.setdefault("bridge_seen", [])
    queue.setdefault("unverified", [])
    if not queue.get("bridge_watermark_set"):
        _absorb(comments, queue, answer=False)
        queue["bridge_watermark_set"] = True
        return []
    return _absorb(comments, queue, answer=True)


def _absorb(comments: list[dict], queue: dict, *, answer: bool) -> list[dict]:
    seen = {int(item) for item in queue.get("bridge_seen") or []}
    known = {item.get("deduplication_key") for item in queue["bridge_queue"]}
    done = {item["task_id"] for item in queue["bridge_queue"] if item.get("state") == "AUDIT_PASS"}
    actions = []
    for comment in comments:
        comment_id = int(comment["id"])
        if comment_id in seen:
            continue
        seen.add(comment_id)
        for block in parse_blocks(str(comment.get("body") or "")):
            if block.get("_duplicate"):
                queue["failures"].append({"comment_id": comment_id, "reason": "duplicate field"})
                continue
            item, reason = normalize(block, comment_id)
            if item is None:
                if reason != "state is not recognized":
                    queue["failures"].append({"comment_id": comment_id, "reason": reason})
                continue
            if item["deduplication_key"] in known:
                queue["failures"].append({"comment_id": comment_id, "reason": "duplicate task"})
                continue
            missing = [name for name in item["dependencies"] if name not in done]
            if missing:
                item["reasons"] = [*item["reasons"], "dependency is unfinished: " + ",".join(missing)]
            known.add(item["deduplication_key"])
            queue["bridge_queue"].append(item)
            if answer and item["state"] not in ALREADY_ANSWERED:
                actions.append({
                    "kind": "waiting",
                    "task_id": item["task_id"],
                    "source_comment_id": comment_id,
                    "state": item["state"],
                    "body": _receive_body(item, comment_id),
                })
    queue["bridge_seen"] = sorted(seen)
    return actions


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


def self_review(store: dict, item: dict, result: dict) -> dict:
    """Only a real passing test becomes experience. An unrun test stays unverified."""
    if result.get("tests_run") is not True or result.get("test_result") != "passed":
        record = {"task_id": item["task_id"], "reason": "tests were not run", "verified": False}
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
    return {"task_id": item["task_id"], "verified": True, "delivery": "experience"}


def review_request(item: dict, result: dict) -> str:
    """Ask Eternian to audit. This text is not an execution approval."""
    return "\n".join((
        "state: REVIEW_REQUEST",
        f"task_id: {item['task_id']}",
        f"source_comment_id: {item['source_comment_id']}",
        f"repository: {item['repository']}",
        f"branch: {item['branch']}",
        f"base_sha: {item['base_sha']}",
        f"head_sha: {result.get('head_sha') or ''}",
        "cursor_auto_execute: false",
        f"execution: {result['execution']}",
        f"tests_run: {str(bool(result.get('tests_run'))).lower()}",
        f"test_result: {result.get('test_result')}",
        "감사 결과는 실행 승인이 아니다.",
    ))


def audit_does_not_approve(item: dict) -> dict:
    """An audit result can name the next state. It cannot authorize Cursor."""
    if item["state"] not in {"AUDIT_REVIEW", "AUDIT_PASS", "REWORK_REQUIRED"}:
        raise BridgeError("audit state is required")
    return {**item, "execution_allowed": False, "cursor_called": False, "approval_status": "unapproved"}
