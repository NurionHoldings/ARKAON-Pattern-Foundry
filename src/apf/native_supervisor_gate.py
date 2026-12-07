"""Protected-side Native reservation and result gate. No production host is installed here."""
from __future__ import annotations

import json
import re
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, closing, contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from typing import Protocol
from uuid import UUID

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .development_orchestrator import HUMAN_ONLY, TaskContract, TaskStatus
from .execution_sandbox import ExecutionSandboxPolicy, prepare_execution_sandbox
from .native_guard_handoff import contract_digest
from .worker_runtime import ExecutionReceipt


class NativeDenied(ValueError):
    pass


def signed_bytes(domain: str, payload: dict) -> bytes:
    return json.dumps([domain, payload], sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def _check_signature(key: Ed25519PublicKey, domain: str, record: dict, signature: bytes) -> None:
    try:
        key.verify(signature, signed_bytes(domain, record))
    except (InvalidSignature, TypeError, ValueError) as error:
        raise NativeDenied("SIGNATURE_REQUIRED") from error


@dataclass(frozen=True)
class NativeConsent:
    request: UUID
    head: str
    task_digest: str
    worker_sid: str
    policy_digest: str
    expires: datetime
    control_epoch: int | None = None

    def payload(self) -> dict:
        record = {
            "request": str(self.request), "head": self.head, "task_digest": self.task_digest,
            "worker_sid": self.worker_sid, "policy_digest": self.policy_digest,
            "expires": self.expires.isoformat(),
        }
        if self.control_epoch is not None:
            record["control_epoch"] = self.control_epoch
        return record


@dataclass(frozen=True)
class NativeProcessReport:
    receipt: ExecutionReceipt
    output_sha256: str


class PreparedNativeProcess(Protocol):
    def launch_once(self) -> NativeProcessReport: ...


class ProtectedNativeHost(Protocol):
    """Trusted adapter, not worker-controlled data. No default or fallback implementation."""

    def prepare(
        self, task: TaskContract, policy: ExecutionSandboxPolicy, *, worker_sid: str, head: str,
    ) -> AbstractContextManager[PreparedNativeProcess]:
        """Check token, filesystem, network and Job; bind a private launch object without starting work."""


class NativeJournal:
    """Dedicated C: Supervisor DB; do not put it in a Worker-writable path."""

    def __init__(self, path: Path, *, owner: Ed25519PublicKey, verifier: Ed25519PublicKey):
        encoding = serialization.Encoding.Raw
        form = serialization.PublicFormat.Raw
        if owner.public_bytes(encoding, form) == verifier.public_bytes(encoding, form):
            raise NativeDenied("DISTINCT_VERIFIER_REQUIRED")
        self.path, self.owner, self.verifier = path, owner, verifier
        with self._transaction() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS native_attempt ("
                "request TEXT PRIMARY KEY, task TEXT NOT NULL UNIQUE, binding BLOB NOT NULL,"
                "receipt BLOB, log_digest TEXT, signature BLOB)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS native_control ("
                "id INTEGER PRIMARY KEY CHECK(id=1), epoch INTEGER NOT NULL, halted INTEGER NOT NULL CHECK(halted IN (0,1)))"
            )
            db.execute("INSERT OR IGNORE INTO native_control VALUES(1,0,0)")

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.path, isolation_level=None)) as db:
            db.execute("PRAGMA synchronous=FULL")
            db.execute("BEGIN IMMEDIATE")
            with db:
                yield db

    @staticmethod
    def _control(db: sqlite3.Connection) -> tuple[int, bool]:
        row = db.execute("SELECT epoch,halted FROM native_control WHERE id=1").fetchone()
        if row is None:
            raise NativeDenied("NATIVE_CONTROL_STATE_MISSING")
        return int(row[0]), bool(row[1])

    def control_state(self) -> tuple[int, bool]:
        with self._transaction() as db:
            return self._control(db)

    def enter_hold(self) -> dict:
        """Only for the trusted, directly authenticated local broker."""
        with self._transaction() as db:
            epoch, halted = self._control(db)
            if not halted:
                db.execute("UPDATE native_control SET epoch=?,halted=1 WHERE id=1", (epoch + 1,))
            return {"epoch": epoch if halted else epoch + 1, "halted": True, "completion_confirmed": False}

    def approve_new_work(self, expected_epoch: int) -> dict:
        """Clear this exact hold after direct confirmation; never resume consumed work."""
        with self._transaction() as db:
            epoch, halted = self._control(db)
            if not halted or type(expected_epoch) is not int or expected_epoch != epoch:
                raise NativeDenied("NATIVE_HOLD_APPROVAL_STALE")
            db.execute("UPDATE native_control SET halted=0 WHERE id=1")
            return {"epoch": epoch, "halted": False, "automatically_restarted": 0}

    def control_snapshot(self) -> dict:
        with self._transaction() as db:
            epoch, halted = self._control(db)
            pending, recorded, verified = db.execute(
                "SELECT coalesce(sum(receipt IS NULL),0),coalesce(sum(receipt IS NOT NULL),0),"
                "coalesce(sum(signature IS NOT NULL),0) FROM native_attempt"
            ).fetchone()
        return {"epoch": epoch, "halted": halted, "unresolved": pending, "receipts": recorded,
                "verified": verified, "running_not_inferred": True, "automatically_restarted": 0}

    def dispatch(
        self, task: TaskContract, consent: NativeConsent, signature: bytes, *,
        observed_head: str, worktree: Path, host: ProtectedNativeHost | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> ExecutionReceipt:
        _check_signature(self.owner, "arkaon.native-consent/v1", consent.payload(), signature)
        now = clock()
        if (
            now.utcoffset() is None or consent.expires.utcoffset() is None or now >= consent.expires
            or re.fullmatch(r"[a-f0-9]{40}", observed_head) is None or consent.head != observed_head
            or task.kind in HUMAN_ONLY or task.status != TaskStatus.RUNNING or task.lease_token is None
            or not task.intent_fingerprint or not task.allowed_paths or not task.requested_operations
            or task.claimed_by != consent.worker_sid or not re.fullmatch(r"S-1-5-21(?:-\d+){4}", consent.worker_sid)
            or consent.task_digest != contract_digest(task)
        ):
            raise NativeDenied("NATIVE_SCOPE_MISMATCH")
        policy, attestation = prepare_execution_sandbox(task, worktree_root=worktree)
        if consent.policy_digest != attestation.policy_digest:
            raise NativeDenied("NATIVE_POLICY_MISMATCH")
        if host is None:
            raise NativeDenied("PROTECTED_HOST_UNAVAILABLE")
        epoch, halted = self.control_state()
        if halted:
            raise NativeDenied("NATIVE_EMERGENCY_HOLD")
        approved_epoch = 0 if consent.control_epoch is None else consent.control_epoch
        if type(approved_epoch) is not int or approved_epoch != epoch:
            raise NativeDenied("NATIVE_FRESH_APPROVAL_REQUIRED")
        binding = consent.payload() | {"task": str(task.task_id), "lease": str(task.lease_token)}
        authenticated_binding = signed_bytes(
            "arkaon.native-binding/v1", binding | {"consent_signature": signature.hex()},
        )
        with host.prepare(task, policy, worker_sid=consent.worker_sid, head=observed_head) as launch:
            try:
                with self._transaction() as db:
                    if self._control(db) != (epoch, False):
                        raise NativeDenied("NATIVE_EMERGENCY_HOLD")
                    if clock() >= consent.expires:
                        raise NativeDenied("NATIVE_CONSENT_EXPIRED")
                    db.execute(
                        "INSERT INTO native_attempt(request,task,binding) VALUES (?,?,?)",
                        (str(consent.request), str(task.task_id), authenticated_binding),
                    )
            except sqlite3.IntegrityError as error:
                raise NativeDenied("NATIVE_ATTEMPT_ALREADY_CONSUMED") from error
            if clock() >= consent.expires:
                raise NativeDenied("NATIVE_CONSENT_EXPIRED")
            if self.control_state() != (epoch, False):
                raise NativeDenied("NATIVE_EMERGENCY_HOLD")
            report = launch.launch_once()
        receipt = report.receipt
        if (
            receipt.task_id != task.task_id or receipt.worker_id != consent.worker_sid
            or receipt.intent_fingerprint != task.intent_fingerprint
            or receipt.status not in {TaskStatus.SUCCEEDED, TaskStatus.FAILED}
            or not set(receipt.touched_paths) <= set(policy.allowed_paths)
            or not re.fullmatch(r"[a-f0-9]{64}", report.output_sha256)
        ):
            raise NativeDenied("NATIVE_RECEIPT_MISMATCH")
        document = binding | {
            "status": receipt.status.value, "paths": receipt.touched_paths,
            "checks": receipt.checks, "failure": receipt.failure_code, "output_sha256": report.output_sha256,
        }
        with self._transaction() as db:
            if self._control(db) != (epoch, False):
                raise NativeDenied("NATIVE_EMERGENCY_HOLD")
            db.execute(
                "UPDATE native_attempt SET receipt=? WHERE request=? AND receipt IS NULL",
                (signed_bytes("arkaon.native-receipt/v1", document), str(consent.request)),
            )
        return receipt

    def pending_recovery(self) -> tuple[str, ...]:
        with self._transaction() as db:
            return tuple(row[0] for row in db.execute(
                "SELECT request FROM native_attempt WHERE receipt IS NULL ORDER BY request"
            ))

    def _report(self, db: sqlite3.Connection, request: str, test_log: str) -> dict:
        row = db.execute("SELECT receipt FROM native_attempt WHERE request=?", (request,)).fetchone()
        if row is None or row[0] is None or json.loads(row[0])[1]["status"] != TaskStatus.SUCCEEDED:
            raise NativeDenied("SUCCESSFUL_NATIVE_RECEIPT_REQUIRED")
        if not re.fullmatch(r"[a-f0-9]{64}", test_log):
            raise NativeDenied("NATIVE_TEST_DIGEST_REQUIRED")
        return {"request": request, "receipt_sha256": sha256(row[0]).hexdigest(), "test_log_sha256": test_log}

    def verification_payload(self, request: UUID, test_log: str) -> dict:
        with self._transaction() as db:
            return self._report(db, str(request), test_log)

    def verify_result(self, request: UUID, test_log: str, signature: bytes) -> None:
        with self._transaction() as db:
            report = self._report(db, str(request), test_log)
            _check_signature(self.verifier, "arkaon.native-verified/v1", report, signature)
            count = db.execute(
                "UPDATE native_attempt SET log_digest=?, signature=? WHERE request=? AND signature IS NULL",
                (test_log, signature, str(request)),
            ).rowcount
            if count != 1:
                raise NativeDenied("NATIVE_RESULT_ALREADY_VERIFIED")

    def outbox(self) -> tuple[dict, ...]:
        with self._transaction() as db:
            rows = db.execute(
                "SELECT request,log_digest,signature FROM native_attempt WHERE signature IS NOT NULL ORDER BY request"
            ).fetchall()
            reports = []
            for request, log, signature in rows:
                report = self._report(db, request, log)
                _check_signature(self.verifier, "arkaon.native-verified/v1", report, signature)
                reports.append(report | {"signature": signature.hex()})
            return tuple(reports)
