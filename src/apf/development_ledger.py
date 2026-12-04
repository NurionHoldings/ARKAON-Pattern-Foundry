"""GitHub development ledger. A comment does not start Cursor."""
from __future__ import annotations

import json
from hashlib import sha256

SCHEMA = "arkaon.development-ledger/1"
REPOSITORIES = (
    "NurionHoldings/ARKAON-Pattern-Foundry",
    "NurionHoldings/ARKAON-Document-Studio",
    "NurionHoldings/ARKAON-Promotion-Engine",
    "NurionHoldings/topgunkorea",
)
TRANSITIONS = {
    "TASK_REQUEST": frozenset({"TASK_ACCEPTED"}),
    "TASK_ACCEPTED": frozenset({"IMPLEMENTING"}),
    "IMPLEMENTING": frozenset({"TESTING"}),
    "TESTING": frozenset({"REVIEW_REQUEST"}),
    "REVIEW_REQUEST": frozenset({"REVIEW"}),
    "REVIEW": frozenset({"NEXT_TASK", "FIX_REQUEST"}),
    "FIX_REQUEST": frozenset({"TASK_ACCEPTED"}),
    "NEXT_TASK": frozenset({"TASK_REQUEST"}),
}
FORBIDDEN = (
    "main_merge_allowed",
    "production_deploy_allowed",
    "payment_allowed",
    "external_post_allowed",
    "model_download_allowed",
)


class LedgerError(ValueError):
    pass


def digest(document: dict) -> str:
    encoded = json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    return sha256(encoded).hexdigest()


def validate(document: dict) -> dict:
    if document.get("schema_version") != SCHEMA:
        raise LedgerError("unsupported ledger schema")
    if document.get("repository") not in REPOSITORIES:
        raise LedgerError("repository is outside the ledger")
    if document.get("state") not in TRANSITIONS:
        raise LedgerError("unknown ledger state")
    task_id = str(document.get("task_id") or "").strip()
    if not task_id:
        raise LedgerError("task id is required")
    for key in FORBIDDEN:
        if document.get(key) is not False:
            raise LedgerError(f"{key} must stay false")
    if document.get("cursor_auto_execute") is not False:
        raise LedgerError("a GitHub comment cannot start Cursor")
    return document


def advance(document: dict, state: str) -> dict:
    current = validate(document)
    if state not in TRANSITIONS[current["state"]]:
        raise LedgerError(f"{current['state']} cannot move to {state}")
    updated = dict(current)
    updated["state"] = state
    updated["scope_digest"] = digest({key: updated[key] for key in sorted(updated) if key != "scope_digest"})
    return updated


def comment(document: dict, note: str) -> str:
    current = validate(document)
    return "\n".join((
        f"state: {current['state']}",
        f"task_id: {current['task_id']}",
        f"repository: {current['repository']}",
        "cursor_auto_execute: false",
        note.strip(),
    ))
