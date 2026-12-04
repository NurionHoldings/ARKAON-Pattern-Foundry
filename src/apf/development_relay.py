"""Receive-only development relay. Comment text is never executed."""
from __future__ import annotations

import json
import os
import time
from datetime import datetime
from hashlib import sha256
from pathlib import Path

from apf.development_ledger import LedgerError, validate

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
            current["_duplicate"] = True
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


def grant(store: set[str], approval: dict) -> str:
    """Record a local approval. A GitHub comment cannot call this."""
    digest = str(approval.get("digest") or "")
    if len(digest) != 64:
        raise RelayError("approval is not in the local store")
    store.add(digest)
    return digest


def save_grants(path: Path, approvals: list[dict]) -> None:
    """Persist operator grants. The file is not a GitHub comment and is not committed."""
    path.parent.mkdir(parents=True, exist_ok=True)
    body = {"schema_version": "arkaon.development-grants/1", "approvals": approvals}
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(body, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    temporary.replace(path)


def load_grants(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    document = json.loads(path.read_text(encoding="utf-8"))
    if document.get("schema_version") != "arkaon.development-grants/1":
        raise RelayError("grant store schema is invalid")
    return [item for item in document.get("approvals") or [] if isinstance(item, dict)]


def _process_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name != "nt":
        try:
            os.kill(pid, 0)
        except OSError:
            return False
        return True
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    handle = kernel.OpenProcess(0x1000, False, pid)
    if not handle:
        return ctypes.get_last_error() == 5
    code = wintypes.DWORD()
    ok = kernel.GetExitCodeProcess(handle, ctypes.byref(code))
    kernel.CloseHandle(handle)
    return bool(ok) and code.value == 259


def _lock_is_stale(lock: Path) -> bool:
    try:
        lines = lock.read_text(encoding="utf-8").splitlines()
        age = time.time() - lock.stat().st_mtime
    except OSError:
        return False
    if not lines:
        return age > 2
    try:
        pid = int(lines[0])
    except ValueError:
        return age > 2
    return not _process_alive(pid)


def locked_update(path: Path, change) -> dict:
    """Apply one queue change under an exclusive lock and replace the file atomically."""
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = path.with_suffix(".lock")
    descriptor = None
    for _ in range(200):
        if lock.exists() and _lock_is_stale(lock):
            try:
                lock.unlink()
            except OSError:
                pass
        try:
            descriptor = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(descriptor, f"{os.getpid()}\n".encode("ascii"))
            break
        except FileExistsError:
            time.sleep(0.01)
    if descriptor is None:
        raise RelayError("queue lock busy")
    try:
        queue = load_queue(path)
        change(queue)
        save_queue(path, queue)
        return queue
    finally:
        os.close(descriptor)
        for _ in range(20):
            try:
                lock.unlink(missing_ok=True)
                break
            except OSError:
                time.sleep(0.01)


def ingest(comments: list[dict], queue: dict, *, approval: dict | None = None, now: datetime | None = None, grants: set[str] | None = None) -> list[dict]:
    """Record new task requests. A comment cannot approve itself or start Cursor."""
    if approval is None or now is None or grants is None:
        raise RelayError("operator approval required")
    events = []
    for comment in comments:
        comment_id = int(comment["id"])
        if comment_id in queue["seen_comments"]:
            continue
        try:
            approval_digest = _screen_approval(queue, approval, comment, now)
        except RelayError as error:
            _fail(queue, comment_id, str(error))
            continue
        if approval_digest not in grants:
            _fail(queue, comment_id, "approval is not in the local store")
            continue
        queue["seen_comments"].append(comment_id)
        author = str(comment.get("author") or "")
        if author not in ALLOWED_AUTHORS:
            _fail(queue, comment_id, "author is not allowed")
            continue
        if queue["stopped"]:
            _fail(queue, comment_id, "emergency stop")
            continue
        for block in parse_blocks(str(comment.get("body") or "")):
            if block.get("_duplicate"):
                _fail(queue, comment_id, "duplicate field")
                continue
            try:
                document, observed = _document(block)
            except (LedgerError, KeyError, ValueError) as error:
                _fail(queue, comment_id, str(error))
                continue
            branch = document["branch"]
            allowed = ALLOWED_BRANCHES.get(document["repository"], frozenset())
            task_id = document["task_id"]
            if observed == "NEXT_TASK" or observed == "TASK_REQUEST":
                if not branch or branch == "main" or branch not in allowed:
                    _fail(queue, comment_id, "branch is not allowed")
                    continue
            elif branch and (branch == "main" or branch not in allowed):
                _fail(queue, comment_id, "branch is not allowed")
                continue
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
            if (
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
