"""Read-only approval lookup. Never grants execution or consumes an approval."""
from contextlib import closing
from datetime import datetime
import json
import sqlite3

from .supervisor_activation import (
    REQUEST_ID, ActivationDenied, verify_owner, challenge, _json,
)


def lookup(journal, expected_scope: dict, *, now: datetime) -> dict:
    """Trusted local caller supplies exact canonical scope, not mobile input."""
    result = {"status": "UNAVAILABLE", "execution_allowed": False,
              "cursor_tool_approval": False, "additional_cost_limit_krw": 0}
    try:
        if now.utcoffset() is None or not journal.path.is_file():
            return result
        with closing(sqlite3.connect(journal.path.resolve().as_uri() + "?mode=ro",
                                     uri=True, timeout=2)) as db:
            db.execute("BEGIN")
            row = db.execute("SELECT scope, assertion FROM approval WHERE request=?",
                             (REQUEST_ID,)).fetchone()
            if row is None:
                return dict(result, status="NO_APPROVAL")
            scope, assertion = map(json.loads, row)
            if db.execute("SELECT 1 FROM revocation WHERE request=?",
                          (REQUEST_ID,)).fetchone():
                return dict(result, status="REVOKED")
            verify_owner(scope, assertion, credential_id=journal.credential_id,
                         public_key_der=journal.public_key_der, now=now)
            if scope.get("version") != 2 or len(scope["task_digests"]) != 1:
                return dict(result, status="SINGLE_SCOPE_REQUIRED")
            if db.execute("SELECT 1 FROM attempt WHERE request=?",
                          (REQUEST_ID,)).fetchone():
                return dict(result, status="CONSUMED_OR_UNCERTAIN")
            if _json(scope) != _json(expected_scope):
                fields = ("repository", "branch", "head", "paths", "intent_digest",
                          "task_digests", "model", "operations", "expires_at")
                changed = [key for key in fields if scope.get(key) != expected_scope.get(key)]
                return dict(result, status="SCOPE_CHANGED", changed_fields=changed)
            return dict(result, status="MATCHED_UNUSED", scope_digest=challenge(scope).hex())
    except (ActivationDenied, sqlite3.Error, OSError, ValueError, TypeError,
            KeyError, AttributeError):
        return result


def mobile_draft(result: dict) -> dict:
    """Redacted status only. No authentication endpoint or network sender."""
    allowed = {"NO_APPROVAL", "REVOKED", "SINGLE_SCOPE_REQUIRED",
               "CONSUMED_OR_UNCERTAIN", "SCOPE_CHANGED", "MATCHED_UNUSED", "UNAVAILABLE"}
    status = result.get("status")
    if status not in allowed:
        status = "UNAVAILABLE"
    return {"schema": "arkaon.mobile-review-draft/v1", "status": status,
            "needs_review": status != "MATCHED_UNUSED",
            "execution_allowed": False, "sent": False,
            "additional_cost_limit_krw": 0}


def classify_tasks(tasks: list[dict]) -> dict:
    """Advisory only: unknown dependencies or write overlap block candidates.
    Trusted scheduler must independently verify paths, dependencies and authority.
    """
    from pathlib import PurePosixPath
    ids = [t["id"] for t in tasks]
    if len(set(ids)) != len(ids):
        raise ValueError("DUPLICATE_TASK")
    ready, waiting = [], []
    occupied = set()
    for task in tasks:
        paths = task.get("paths", [])
        if not paths or any(not isinstance(p, str) or not p or
                            PurePosixPath(p).is_absolute() or
                            any(x in ("", ".", "..") for x in p.split("/")) or
                            "\\" in p or ":" in p for p in paths):
            waiting.append(task["id"])
            continue
        keys = {p.casefold() for p in paths}
        if (task.get("kind") != "read-only-review" or
                task.get("dependencies") != [] or
                task.get("approval_pending") is not False or
                occupied.intersection(keys)):
            waiting.append(task["id"])
        else:
            ready.append(task["id"])
            occupied.update(keys)
    return {"review_candidates": ready, "waiting": waiting, "execution_allowed": False}
