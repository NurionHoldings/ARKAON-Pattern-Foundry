"""Shared collaboration cycle. A comment is data, and this module does not start Cursor."""
from __future__ import annotations

import json
from pathlib import Path

from apf.development_delegation import ALLOWED, BILLING_BLOCK_VERIFIED

SCHEMA = "arkaon.collaboration/1"
STORE_SCHEMA = "arkaon.collaboration-store/1"
POLL_SECONDS = 300
REQUESTERS = frozenset({"requester-eternion", "requester-arkaon"})
IMPLEMENTER = "implementer"
AUDITOR = "auditor"
TRANSITIONS = {
    "TASK_REQUEST": frozenset({"TASK_ACCEPTED"}),
    "TASK_ACCEPTED": frozenset({"IMPLEMENTING"}),
    "IMPLEMENTING": frozenset({"TESTING"}),
    "TESTING": frozenset({"REVIEW_REQUEST"}),
    "REVIEW_REQUEST": frozenset({"AUDIT_REVIEW"}),
    "AUDIT_REVIEW": frozenset({"NEXT_TASK", "FIX_REQUEST"}),
    "FIX_REQUEST": frozenset({"IMPLEMENTING"}),
    "NEXT_TASK": frozenset(),
}
HOLD_FALSE = (
    "main_merge_allowed",
    "production_deploy_allowed",
    "payment_allowed",
    "external_post_allowed",
    "model_download_allowed",
    "cursor_auto_execute",
)
IMPLEMENT_STATES = frozenset({"TASK_ACCEPTED", "IMPLEMENTING", "TESTING", "REVIEW_REQUEST"})
AUDIT_STATES = frozenset({"AUDIT_REVIEW", "FIX_REQUEST", "NEXT_TASK"})


class CollaborationError(ValueError):
    pass


def open_request(*, requester: str, task_id: str, repository: str, branch: str, comment_id: int, objective: str) -> dict:
    if requester not in REQUESTERS:
        raise CollaborationError("requester role is required")
    if branch == "main" or branch not in ALLOWED.get(repository, frozenset()):
        raise CollaborationError("branch is not allowed")
    if not str(objective).strip():
        raise CollaborationError("objective is required")
    document = {
        "schema_version": SCHEMA,
        "task_id": task_id,
        "comment_id": int(comment_id),
        "repository": repository,
        "branch": branch,
        "objective": objective.strip(),
        "requester": requester,
        "state": "TASK_REQUEST",
        "acted": [requester],
        "poll_seconds": POLL_SECONDS,
        "cursor_called": False,
        "cursor_auto_execute": False,
        "main_merge_allowed": False,
        "production_deploy_allowed": False,
        "payment_allowed": False,
        "external_post_allowed": False,
        "model_download_allowed": False,
        "approved_by_requester": False,
    }
    return _frozen(document)


def discover(finding: str, *, repository: str, branch: str, comment_id: int) -> dict:
    """Arkaon may report a problem. The report does not approve itself."""
    return open_request(
        requester="requester-arkaon",
        task_id="discover-" + _signature(finding),
        repository=repository,
        branch=branch,
        comment_id=comment_id,
        objective=finding,
    )


def transition(document: dict, state: str, *, actor: str) -> dict:
    current = _frozen(document)
    if state not in TRANSITIONS[current["state"]]:
        raise CollaborationError(f"{current['state']} cannot move to {state}")
    _require_actor(current, state, actor)
    updated = dict(current)
    updated["state"] = state
    updated["acted"] = [*current["acted"], actor]
    updated["cursor_called"] = False
    updated["approved_by_requester"] = False
    return _frozen(updated)


def cursor_handoff(document: dict) -> dict:
    """Describe the future CLI handoff. Billing stays closed, so nothing is launched."""
    _frozen(document)
    return {
        "ready": False,
        "cursor_called": False,
        "poll_seconds": POLL_SECONDS,
        "billing_block_verified": BILLING_BLOCK_VERIFIED,
        "reason": "billing block is not verified" if not BILLING_BLOCK_VERIFIED else "agent call is not enabled",
    }


def launch(packet: dict) -> None:
    if packet.get("cursor_called") or packet.get("ready") or not BILLING_BLOCK_VERIFIED:
        raise CollaborationError("agent call is not enabled")
    raise CollaborationError("agent call is not enabled")


def record_experience(store: dict, *, signature: str, outcome: str, lesson: str) -> dict:
    if outcome not in {"success", "failure"}:
        raise CollaborationError("experience outcome is invalid")
    experiences = [*store.get("experiences", []), {
        "signature": signature,
        "outcome": outcome,
        "lesson": lesson,
        "prevent": outcome == "failure",
    }]
    store["experiences"] = experiences
    return store


def recurrence_blocked(store: dict, signature: str) -> str | None:
    for item in store.get("experiences") or []:
        if item.get("signature") == signature and item.get("prevent"):
            return str(item.get("lesson") or "")
    return None


def accept_once(store: dict, document: dict) -> dict:
    key = f"{document['task_id']}:{document['comment_id']}"
    seen = [str(item) for item in store.get("seen") or []]
    if key in seen:
        raise CollaborationError("work already accepted")
    if int(document.get("poll_seconds") or 0) != POLL_SECONDS:
        raise CollaborationError("intake interval is not 300 seconds")
    store.setdefault("tasks", {})[document["task_id"]] = document
    store["seen"] = [*seen, key]
    store["poll_seconds"] = POLL_SECONDS
    return store


def mock_cycle(document: dict, store: dict, *, failure_signature: str | None = None) -> dict:
    """Walk one collaboration cycle with a mock implementer. Cursor is not started."""
    _frozen(document)
    lesson = recurrence_blocked(store, failure_signature or "")
    if failure_signature and lesson is not None:
        return {
            "execution": "prevented",
            "cursor_called": False,
            "engine": "mock",
            "task_id": document["task_id"],
            "lesson": lesson,
            "states": [document["state"]],
        }
    states = [document["state"]]
    current = document
    for state, actor in (
        ("TASK_ACCEPTED", IMPLEMENTER),
        ("IMPLEMENTING", IMPLEMENTER),
        ("TESTING", IMPLEMENTER),
        ("REVIEW_REQUEST", IMPLEMENTER),
        ("AUDIT_REVIEW", AUDITOR),
        ("NEXT_TASK", AUDITOR),
    ):
        current = transition(current, state, actor=actor)
        states.append(current["state"])
    handoff = cursor_handoff(current)
    result = {
        "execution": "mock",
        "cursor_called": False,
        "engine": "mock",
        "task_id": current["task_id"],
        "repository": current["repository"],
        "state": current["state"],
        "states": states,
        "handoff": handoff,
    }
    record_experience(store, signature=f"mock:{current['task_id']}", outcome="success", lesson="mock cycle is not delivery")
    _append_result(store, result)
    store.setdefault("tasks", {})[current["task_id"]] = current
    return result


def save_store(path: Path, store: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    body = {"schema_version": STORE_SCHEMA, "experiences": [], "results": [], "seen": [], "tasks": {}, **store}
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(body, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    temporary.replace(path)


def load_store(path: Path) -> dict:
    if not path.is_file():
        return {"schema_version": STORE_SCHEMA, "experiences": [], "results": [], "seen": [], "tasks": {}}
    document = json.loads(path.read_text(encoding="utf-8"))
    if document.get("schema_version") != STORE_SCHEMA:
        raise CollaborationError("collaboration store schema is invalid")
    return document


def resume(path: Path, task_id: str) -> dict:
    """Continue a saved cycle once. A finished result is not written again."""
    store = load_store(path)
    existing = [item for item in store.get("results") or [] if item.get("task_id") == task_id]
    if existing:
        return {**existing[-1], "resumed": True, "duplicated": False}
    current = dict(store.get("tasks", {})[task_id])
    state = _next_state(current["state"])
    advanced = transition(current, state, actor=_actor_for(state))
    store["tasks"][task_id] = advanced
    result = {
        "execution": "recovered",
        "cursor_called": False,
        "engine": "mock",
        "task_id": task_id,
        "state": advanced["state"],
        "duplicated": False,
    }
    _append_result(store, result)
    save_store(path, store)
    return result


def _next_state(state: str) -> str:
    order = {
        "TASK_REQUEST": "TASK_ACCEPTED",
        "TASK_ACCEPTED": "IMPLEMENTING",
        "IMPLEMENTING": "TESTING",
        "TESTING": "REVIEW_REQUEST",
        "REVIEW_REQUEST": "AUDIT_REVIEW",
        "FIX_REQUEST": "IMPLEMENTING",
    }
    if state not in order:
        raise CollaborationError("cycle is already closed")
    return order[state]


def _actor_for(state: str) -> str:
    if state in AUDIT_STATES:
        return AUDITOR
    return IMPLEMENTER


def _append_result(store: dict, result: dict) -> None:
    results = store.setdefault("results", [])
    if any(item.get("task_id") == result["task_id"] and item.get("state") == result.get("state") for item in results):
        raise CollaborationError("result already recorded")
    results.append(result)


def _require_actor(document: dict, state: str, actor: str) -> None:
    if actor in REQUESTERS or actor == document["requester"]:
        raise CollaborationError("requester cannot implement or verify")
    if state in IMPLEMENT_STATES and actor != IMPLEMENTER:
        raise CollaborationError("implementer role is required")
    if state in AUDIT_STATES and actor != AUDITOR:
        raise CollaborationError("auditor role is required")
    if state in AUDIT_STATES and (IMPLEMENTER in document["acted"] and actor == IMPLEMENTER):
        raise CollaborationError("auditor must be independent")
    if state in AUDIT_STATES and document["requester"] in document["acted"] and actor == document["requester"]:
        raise CollaborationError("auditor must be independent")


def _frozen(document: dict) -> dict:
    if document.get("schema_version") != SCHEMA:
        raise CollaborationError("unsupported collaboration schema")
    for key in HOLD_FALSE:
        if document.get(key) is not False:
            raise CollaborationError(f"{key} must stay false")
    if document.get("approved_by_requester") is not False:
        raise CollaborationError("requester cannot approve the work")
    return document


def _signature(text: str) -> str:
    kept = "".join(ch for ch in text.lower() if ch.isalnum())[:24]
    return kept or "finding"
