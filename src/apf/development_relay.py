"""Receive-only development relay. Comment text is never executed."""
from __future__ import annotations

import json
from datetime import datetime
from hashlib import sha256
from pathlib import Path

from apf.development_ledger import REPOSITORIES, LedgerError, validate

ALLOWED_AUTHORS = frozenset({"NurionHoldings"})
ALLOWED_BRANCHES = {
    "NurionHoldings/ARKAON-Pattern-Foundry": frozenset({"feat/image-quality-guard"}),
    "NurionHoldings/ARKAON-Document-Studio": frozenset({"feat/design-quality-v4"}),
    "NurionHoldings/ARKAON-Promotion-Engine": frozenset({"feat/promotion-network-v4"}),
    "NurionHoldings/topgunkorea": frozenset(),
}
KEYS = frozenset({"state", "task_id", "repository", "cursor_auto_execute", "branch", "role"})


class RelayError(ValueError):
    pass


def empty_queue() -> dict:
    return {
        "seen_comments": [],
        "tasks": {},
        "history": [],
        "failures": [],
        "used_approvals": [],
        "stopped": False,
    }


def load_queue(path: Path) -> dict:
    if not path.is_file():
        return empty_queue()
    document = json.loads(path.read_text(encoding="utf-8"))
    if document.get("schema_version") != "arkaon.development-relay/1":
        raise RelayError("relay queue schema is invalid")
    queue = empty_queue()
    queue.update({key: document[key] for key in queue if key in document})
    return queue


def save_queue(path: Path, queue: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    body = {"schema_version": "arkaon.development-relay/1", **queue}
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(body, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    temporary.replace(path)


def bind_approval(*, task_id: str, comment_id: int, body: str, repository: str, branch: str, expires_at: str) -> dict:
    """Bind one local approval to one comment. A role label is not part of the binding."""
    payload = {
        "task_id": str(task_id),
        "comment_id": int(comment_id),
        "body_sha256": sha256(str(body).encode("utf-8")).hexdigest(),
        "repository": repository,
        "branch": branch,
        "expires_at": expires_at,
    }
    payload["digest"] = sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
    return payload


def _screen_approval(queue: dict, approval: dict, comment: dict, now: datetime) -> str:
    fields = ("task_id", "comment_id", "body_sha256", "repository", "branch", "expires_at")
    try:
        payload = {key: approval[key] for key in fields}
    except (KeyError, TypeError) as error:
        raise RelayError("approval changed") from error
    digest = sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
    if approval.get("digest") != digest or digest in queue["used_approvals"]:
        raise RelayError("approval changed" if approval.get("digest") != digest else "approval already used")
    expires = datetime.fromisoformat(str(payload["expires_at"]))
    if expires.tzinfo is None or expires <= now:
        raise RelayError("approval expired")
    if int(payload["comment_id"]) != int(comment["id"]):
        raise RelayError("approval comment changed")
    if payload["body_sha256"] != sha256(str(comment.get("body") or "").encode("utf-8")).hexdigest():
        raise RelayError("approval body changed")
    return digest


def stop(queue: dict) -> dict:
    queue["stopped"] = True
    return queue


def parse_blocks(body: str) -> list[dict]:
    """Keep known keys only. Extra lines, including commands, are discarded."""
    blocks = []
    current = None
    for raw in str(body or "").splitlines():
        if ":" not in raw:
            continue
        key, value = raw.split(":", 1)
        key = key.strip()
        if key not in KEYS:
            continue
        if key == "state":
            if current:
                blocks.append(current)
            current = {}
        if current is None:
            continue
        if key in current:
            continue
        current[key] = value.strip()
    if current:
        blocks.append(current)
    return blocks


def _fail(queue: dict, comment_id: int, reason: str) -> None:
    queue["failures"].append({"comment_id": comment_id, "reason": reason})


def _document(block: dict) -> tuple[dict, str]:
    observed = block.get("state") or ""
    state = "TASK_REQUEST" if observed == "NEXT_TASK" else observed
    if block.get("cursor_auto_execute") not in {None, "false"}:
        raise LedgerError("a GitHub comment cannot start Cursor")
    document = {
        "schema_version": "arkaon.development-ledger/1",
        "task_id": block.get("task_id"),
        "repository": block.get("repository"),
        "state": state,
        "main_merge_allowed": False,
        "production_deploy_allowed": False,
        "payment_allowed": False,
        "external_post_allowed": False,
        "model_download_allowed": False,
        "cursor_auto_execute": False,
        "branch": block.get("branch") or "",
        "observed_state": observed,
    }
    return validate(document), observed


def ingest(comments: list[dict], queue: dict, *, operator_approved: bool = False, approval: dict | None = None, now: datetime | None = None) -> list[dict]:
    """Record new task requests. A comment cannot change an existing task or start Cursor."""
    if approval is None and operator_approved is not True:
        raise RelayError("operator approval required")
    if approval is not None and now is None:
        raise RelayError("approval expiry required")
    events = []
    for comment in comments:
        comment_id = int(comment["id"])
        if comment_id in queue["seen_comments"]:
            continue
        queue["seen_comments"].append(comment_id)
        author = str(comment.get("author") or "")
        if author not in ALLOWED_AUTHORS:
            _fail(queue, comment_id, "author is not allowed")
            continue
        if queue["stopped"]:
            _fail(queue, comment_id, "emergency stop")
            continue
        approval_digest = ""
        if approval is not None:
            try:
                approval_digest = _screen_approval(queue, approval, comment, now)
            except RelayError as error:
                _fail(queue, comment_id, str(error))
                continue
        for block in parse_blocks(str(comment.get("body") or "")):
            try:
                document, observed = _document(block)
            except (LedgerError, KeyError, ValueError) as error:
                _fail(queue, comment_id, str(error))
                continue
            branch = document["branch"]
            allowed = ALLOWED_BRANCHES.get(document["repository"], frozenset())
            if branch and (branch == "main" or branch not in allowed):
                _fail(queue, comment_id, "branch is not allowed")
                continue
            task_id = document["task_id"]
            if observed != "NEXT_TASK" and observed != "TASK_REQUEST":
                queue["history"].append({
                    "comment_id": comment_id,
                    "task_id": task_id,
                    "observed_state": observed,
                })
                continue
            if task_id in queue["tasks"]:
                _fail(queue, comment_id, "task already exists")
                continue
            if approval is not None and (
                approval.get("task_id") != task_id
                or approval.get("repository") != document["repository"]
                or approval.get("branch") != branch
            ):
                _fail(queue, comment_id, "approval task changed")
                continue
            if approval_digest:
                queue["used_approvals"].append(approval_digest)
            stored = dict(document)
            stored["role_label"] = block.get("role") or ""
            queue["tasks"][task_id] = stored
            queue["history"].append({
                "comment_id": comment_id,
                "task_id": task_id,
                "observed_state": observed,
                "stored_state": document["state"],
                "role_label": stored["role_label"],
            })
            events.append(stored)
    return events
