"""Receive-only development relay. Comment text is never executed."""
from __future__ import annotations

import json
import os
import tempfile
import time
from contextlib import contextmanager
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
KEYS = frozenset({
    "state", "task_id", "repository", "cursor_auto_execute", "branch", "role",
    "source_comment_id", "base_sha", "objective", "allowed_scope", "dependencies",
    "acceptance_criteria", "test_plan", "rollback_plan", "approval_status",
    "budget_limit", "deduplication_key", "expires_at",
})


class RelayError(ValueError):
    pass


def empty_queue() -> dict:
    return {
        "seen_comments": [],
        "tasks": {},
        "history": [],
        "failures": [],
        "used_approvals": [],
        "waiting_comments": [],
        "outbox": [],
        "watermark": 0,
        "watermark_set": False,
        "stopped": False,
        "bridge_queue": [],
        "bridge_seen": [],
        "bridge_watermark_set": False,
        "unverified": [],
        "unprocessed": [],
        "verified_results": [],
        "bridge_pending": [],
        "posted_replies": [],
        "approval_bindings": [],
        "retries": [],
        "code_sha": "",
        "open_work": [
            "Decision V1",
            "Experience DNA",
            "Fundamental DNA",
            "Chameleon",
            "Document Studio",
            "Promotion Engine",
            "Media Vault",
        ],
        "preserved_fields": {},
        "publish_suppressed": False,
        "approval_reservations": [],
        "budget_ledger": {},
        "pilot_cycles": [],
        "pilot_reservations": [],
    }


def load_queue(path: Path) -> dict:
    if not path.is_file():
        return empty_queue()
    document = json.loads(path.read_text(encoding="utf-8"))
    if document.get("schema_version") != "arkaon.development-relay/1":
        raise RelayError("relay queue schema is invalid")
    queue = empty_queue()
    queue.update({key: document[key] for key in queue if key in document})
    extra = {key: value for key, value in document.items() if key not in queue and key != "schema_version"}
    if extra:
        preserved = dict(queue.get("preserved_fields") or {})
        preserved.update(extra)
        queue["preserved_fields"] = preserved
    return queue


def save_queue(path: Path, queue: dict) -> None:
    _atomic_write_json(path, {"schema_version": "arkaon.development-relay/1", **queue})


def _atomic_write_json(path: Path, body: dict) -> None:
    """Replace only after the complete payload reaches a same-directory staging file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=path.parent, prefix=f".{path.name}.", suffix=".tmp",
            mode="w", encoding="utf-8", delete=False,
        ) as staging:
            temporary = Path(staging.name)
            json.dump(body, staging, ensure_ascii=False, indent=2, sort_keys=True)
            staging.flush()
            os.fsync(staging.fileno())
        deadline = time.monotonic() + 2
        while True:
            try:
                temporary.replace(path)
                return
            except OSError as error:
                # The receive-only watcher and local tools may briefly have the old
                # document open using ordinary read handles without FILE_SHARE_DELETE.
                if getattr(error, "winerror", None) not in {32, 33} or time.monotonic() >= deadline:
                    raise
                time.sleep(0.01)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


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


def is_technical_support(blocks: list[dict]) -> bool:
    # A mixed/ambiguous comment containing support must never reach task intake.
    return any(block.get("state") == "TECHNICAL_SUPPORT" for block in blocks)


def technical_support_reference(comment: dict, blocks: list[dict]) -> dict | None:
    """Keep provenance, never an executable task, approval, or selected command."""
    if len(blocks) != 1 or not is_technical_support(blocks):
        return None
    block = blocks[0]
    comment_id = comment.get("id")
    repository, branch = block.get("repository"), block.get("branch")
    if (
        block.get("_duplicate") or block.get("cursor_auto_execute") not in {None, "false"}
        or comment.get("author") not in ALLOWED_AUTHORS
        or branch not in ALLOWED_BRANCHES.get(repository, ()) or not block.get("task_id")
        or type(comment_id) is not int or comment_id <= 0
    ):
        return None
    return {
        "comment_id": comment_id,
        "body_sha256": sha256(comment["body"].encode("utf-8")).hexdigest(),
        "repository": repository, "branch": branch, "task_id": block["task_id"],
        "kind": "reference-only", "execution_allowed": False,
    }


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


def discard_stale_lock_object(lock: Path) -> bool:
    """Delete one stale lock file object. A newer file at the same path is left in place."""
    if os.name != "nt":
        return _discard_posix_lock(lock)
    handle = _open_lock_handle(lock)
    if handle is None:
        return False
    kernel = _kernel()
    try:
        if not _handle_is_stale(kernel, handle):
            return False
        return _mark_delete(kernel, handle)
    finally:
        kernel.CloseHandle(handle)


@contextmanager
def _record_lock(path: Path, *, error_type=RelayError):
    """Keep the legacy lock path so already deployed writers still serialize."""
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = path.with_suffix(".lock")
    deadline = time.monotonic() + 10
    if os.name == "nt":
        kernel = _kernel()
        import ctypes
        from ctypes import wintypes

        invalid = wintypes.HANDLE(-1).value
        kernel.CreateFileW.argtypes = [
            wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
            wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
        ]
        kernel.CreateFileW.restype = wintypes.HANDLE
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel.CloseHandle.restype = wintypes.BOOL
        while True:
            # CREATE_NEW + no sharing prevents a reader/reaper from ever opening
            # this object. FILE_FLAG_DELETE_ON_CLOSE also covers process death.
            handle = kernel.CreateFileW(str(lock), 0x40010000, 0, None, 1, 0x04000080, None)
            if handle not in (None, invalid):
                try:
                    yield
                finally:
                    kernel.CloseHandle(handle)
                return
            status = ctypes.get_last_error()
            if status not in {5, 32, 80, 183, 303}:
                raise ctypes.WinError(status)
            if time.monotonic() >= deadline:
                raise error_type("record lock busy")
            # Only legacy PID lock files are readable by the stale-lock helper.
            discard_stale_lock_object(lock)
            time.sleep(0.01)

    descriptor = None
    while time.monotonic() < deadline:
        try:
            descriptor = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            break
        except FileExistsError:
            if not discard_stale_lock_object(lock):
                time.sleep(0.01)
    if descriptor is None:
        raise error_type("record lock busy")
    token = f"{os.getpid()}\n"
    try:
        os.write(descriptor, token.encode("ascii"))
        yield
    finally:
        os.close(descriptor)
        release_owned_lock(lock, token)


def locked_update(path: Path, change) -> dict:
    """Serialize the whole read/change/replace, including approval consumption."""
    with _record_lock(path):
        queue = load_queue(path)
        change(queue)
        save_queue(path, queue)
        return queue


def _kernel():
    import ctypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    return kernel


def _open_lock_handle(lock: Path):
    import ctypes
    from ctypes import wintypes

    kernel = _kernel()
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.CreateFileW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE,
    ]
    handle = kernel.CreateFileW(str(lock), 0x80010000, 0x00000007, None, 3, 0, None)
    invalid = wintypes.HANDLE(-1).value
    if handle is None or handle == invalid:
        return None
    return handle


def _handle_is_stale(kernel, handle) -> bool:
    text = _read_handle(kernel, handle)
    age = _handle_age(kernel, handle)
    lines = text.splitlines()
    if not lines or not lines[0].strip():
        return age > 2
    try:
        pid = int(lines[0])
    except ValueError:
        return age > 2
    return not _process_alive(pid)


def _read_handle(kernel, handle) -> str:
    from ctypes import wintypes

    kernel.SetFilePointer.restype = wintypes.DWORD
    kernel.ReadFile.restype = wintypes.BOOL
    kernel.SetFilePointer(handle, 0, None, 0)
    buffer = __import__("ctypes").create_string_buffer(256)
    read = wintypes.DWORD()
    if not kernel.ReadFile(handle, buffer, 256, __import__("ctypes").byref(read), None):
        return ""
    return buffer.raw[: read.value].decode("ascii", errors="replace")


def _handle_age(kernel, handle) -> float:
    import ctypes
    from ctypes import wintypes

    class FILETIME(ctypes.Structure):
        _fields_ = [("low", wintypes.DWORD), ("high", wintypes.DWORD)]

    created, accessed, written = FILETIME(), FILETIME(), FILETIME()
    kernel.GetFileTime.restype = wintypes.BOOL
    if not kernel.GetFileTime(handle, ctypes.byref(created), ctypes.byref(accessed), ctypes.byref(written)):
        return 0
    ticks = (written.high << 32) + written.low
    return time.time() - (ticks / 10_000_000 - 11644473600)


def _mark_delete(kernel, handle) -> bool:
    import ctypes
    from ctypes import wintypes

    class FILE_DISPOSITION_INFO(ctypes.Structure):
        _fields_ = [("delete_file", wintypes.BOOLEAN)]

    info = FILE_DISPOSITION_INFO(True)
    kernel.SetFileInformationByHandle.restype = wintypes.BOOL
    return bool(kernel.SetFileInformationByHandle(handle, 4, ctypes.byref(info), ctypes.sizeof(info)))


def release_owned_lock(lock: Path, token: str) -> bool:
    """Delete the lock object that still contains this owner's token."""
    if os.name != "nt":
        try:
            if lock.read_text(encoding="ascii") != token:
                return False
            lock.unlink()
            return True
        except OSError:
            return False
    handle = _open_lock_handle(lock)
    if handle is None:
        return False
    kernel = _kernel()
    try:
        if _read_handle(kernel, handle).replace("\r\n", "\n") != token.replace("\r\n", "\n"):
            return False
        return _mark_delete(kernel, handle)
    finally:
        kernel.CloseHandle(handle)


def _discard_posix_lock(lock: Path) -> bool:
    try:
        descriptor = os.open(str(lock), os.O_RDONLY)
    except OSError:
        return False
    try:
        text = os.read(descriptor, 256).decode("ascii", errors="replace")
        owned = os.fstat(descriptor)
        try:
            current = lock.stat()
        except OSError:
            return False
        if owned.st_ino != current.st_ino or not _lock_is_stale(lock):
            return False
        lock.unlink(missing_ok=True)
        return True
    finally:
        os.close(descriptor)


def ingest(comments: list[dict], queue: dict, *, approval: dict | None = None, now: datetime | None = None, grants: set[str] | None = None) -> list[dict]:
    """Record new task requests. A comment cannot approve itself or start Cursor."""
    if approval is None or now is None or grants is None:
        raise RelayError("operator approval required")
    events = []
    for comment in comments:
        comment_id = int(comment["id"])
        if comment_id in queue["seen_comments"]:
            continue
        blocks = parse_blocks(str(comment.get("body") or ""))
        if is_technical_support(blocks):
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
        for block in blocks:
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
