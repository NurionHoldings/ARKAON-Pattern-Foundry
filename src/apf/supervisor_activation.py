"""Local owner consent and attempt journal; no process-launch or billing authority."""
from __future__ import annotations

import argparse
import base64
import html
import json
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path, PurePosixPath
from secrets import token_hex
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey


REQUEST_ID = "ASV-GPT62-OWNER-ACTIVATION-V1"
MODELS = ("gpt-6.2-sol-medium", "gpt-6.2-astra-medium")
POOL = "other-models"
REPOSITORY = "NurionHoldings/ARKAON-Pattern-Foundry"
BRANCH = "feat/image-quality-guard"
MAX_ATTEMPTS = 2
RP_ID = "localhost"
PORT = 4196
ORIGIN = f"http://{RP_ID}:{PORT}"
OPERATIONS = ("RUN_INCLUDED_CYCLE", "WATCHER_REPLACE", "WATCHER_RECOVER")
NO_LIVE_PROVIDER = (
    "미확인: GPT-6.2 Other Models 실시간 잔여량과 0원 실행 보증, "
    "격리된 CLI 실행기 및 운영자 신뢰 키의 설치가 확인되지 않았습니다."
)


class ActivationDenied(ValueError):
    pass


def _utc(text: str) -> datetime:
    value = datetime.fromisoformat(text)
    if value.utcoffset() is None:
        raise ActivationDenied("timezone required")
    return value.astimezone(timezone.utc)


def _json(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()


def _b64(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def _decode(value: str) -> bytes:
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", value):
        raise ActivationDenied("invalid WebAuthn encoding")
    return base64.b64decode(value + "=" * (-len(value) % 4), b"-_", validate=True)


def build_scope(*, model: str, head: str, pid: int, started_at: str, expires_at: str,
                paths: tuple[str, ...], task_digests: tuple[str, ...], nonce: str | None = None,
                intent_digest: str | None = None, operations: tuple[str, ...] | None = None) -> dict:
    scoped = intent_digest is not None or operations is not None
    if scoped and (
        not isinstance(intent_digest, str) or not re.fullmatch(r"[0-9a-f]{64}", intent_digest)
        or not operations or len(set(operations)) != len(operations)
        or not set(operations) <= set(OPERATIONS) or "RUN_INCLUDED_CYCLE" not in operations
    ):
        raise ActivationDenied("invalid scoped authority")
    if nonce is None:
        nonce = token_hex(32)
    safe_paths = (
        paths and len(set(paths)) == len(paths)
        and all(re.fullmatch(r"(?:src/apf|tests)/[a-zA-Z0-9_./-]+\.py", path)
                and all(part not in {".", "..", ""} for part in path.split("/"))
                and PurePosixPath(path).as_posix() == path for path in paths)
    )
    if not (
        model in MODELS and re.fullmatch(r"[0-9a-f]{40}", head)
        and type(pid) is int and pid > 0 and safe_paths
        and len(set(task_digests)) == len(task_digests)
        and (1 <= len(task_digests) <= MAX_ATTEMPTS if scoped else len(task_digests) == MAX_ATTEMPTS)
        and all(re.fullmatch(r"[0-9a-f]{64}", digest) for digest in task_digests)
        and re.fullmatch(r"[0-9a-f]{64}", nonce)
    ):
        raise ActivationDenied("invalid pilot scope")
    scope = {
        "version": 1, "request_id": REQUEST_ID, "source_comment": 7452033575,
        "repository": REPOSITORY, "branch": BRANCH, "model": model, "fast": False,
        "pool": POOL, "additional_cost_krw": 0, "max_attempts": MAX_ATTEMPTS,
        "head": head, "pid": pid, "started_at": _utc(started_at).isoformat(),
        "expires_at": _utc(expires_at).isoformat(), "paths": sorted(paths),
        "operations": list(OPERATIONS), "task_digests": list(task_digests), "nonce": nonce,
    }
    if scoped:
        from apf.development_control import (
            OPERATOR_DAILY_LIMIT_KRW, OPERATOR_MONTHLY_LIMIT_KRW, PAID_PILOT_TASK_TARGET_KRW,
        )

        scope.update(
            version=2, operations=sorted(operations), intent_digest=intent_digest,
            max_attempts=len(task_digests), revocation_scope="entire-signed-scope",
            budget={"mode": "included-only", "day_krw": OPERATOR_DAILY_LIMIT_KRW,
                    "month_krw": OPERATOR_MONTHLY_LIMIT_KRW, "target_krw": PAID_PILOT_TASK_TARGET_KRW},
        )
    return scope


def challenge(scope: dict) -> bytes:
    return sha256(b"ARKAON-SUPERVISOR-OWNER/v1\0" + _json(scope)).digest()


def revocation_challenge(scope: dict) -> bytes:
    return sha256(b"ARKAON-SUPERVISOR-REVOKE/v1\0" + challenge(scope)).digest()


def result_payload(evidence: dict) -> bytes:
    return b"ARKAON-SUPERVISOR-VERIFIED-RESULT/v1\0" + _json(evidence)


def _verify_assertion(expected: bytes, assertion: dict, *, credential_id: bytes,
                      public_key_der: bytes) -> None:
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    try:
        raw_client = _decode(assertion["clientDataJSON"])
        client = json.loads(raw_client)
        auth = _decode(assertion["authenticatorData"])
        if (
            _decode(assertion["id"]) != credential_id
            or client.get("type") != "webauthn.get" or client.get("origin") != ORIGIN
            or client.get("crossOrigin", False) is not False
            or client.get("challenge") != _b64(expected)
            or len(auth) < 37 or auth[:32] != sha256(RP_ID.encode()).digest()
            or auth[32] & 0x05 != 0x05
        ):
            raise ActivationDenied("Windows owner assertion did not match the approval")
        key = serialization.load_der_public_key(public_key_der)
        if not isinstance(key, ec.EllipticCurvePublicKey) or not isinstance(key.curve, ec.SECP256R1):
            raise ActivationDenied("invalid enrolled owner key")
        key.verify(_decode(assertion["signature"]), auth + sha256(raw_client).digest(),
                   ec.ECDSA(hashes.SHA256()))
    except (AttributeError, InvalidSignature, KeyError, TypeError, ValueError) as error:
        raise ActivationDenied("owner authentication rejected") from error


def verify_owner(scope: dict, assertion: dict, *, credential_id: bytes, public_key_der: bytes,
                 now: datetime) -> None:
    """Verify the exact signed scope against a pre-enrolled ES256 credential."""
    try:
        extra = ({"intent_digest": scope["intent_digest"], "operations": tuple(scope["operations"])}
                 if scope["version"] == 2 else {})
        canonical = build_scope(model=scope["model"], head=scope["head"], pid=scope["pid"],
                                started_at=scope["started_at"], expires_at=scope["expires_at"],
                                paths=tuple(scope["paths"]), task_digests=tuple(scope["task_digests"]),
                                nonce=scope["nonce"], **extra)
        if (_json(canonical) != _json(scope) or now.utcoffset() is None
                or not _utc(scope["started_at"]) <= now < _utc(scope["expires_at"])):
            raise ActivationDenied("invalid or expired owner scope")
    except (AttributeError, KeyError, TypeError, ValueError) as error:
        raise ActivationDenied("owner authentication rejected") from error
    _verify_assertion(challenge(scope), assertion, credential_id=credential_id,
                      public_key_der=public_key_der)


class PilotJournal:
    """Reserved to the trusted supervisor; its DB must not be writable by the worker."""

    def __init__(self, path: Path, credential_id: bytes, public_key_der: bytes,
                 verifier_key: Ed25519PublicKey):
        self.path = path
        self.credential_id = credential_id
        self.public_key_der = public_key_der
        self.verifier_key = verifier_key

    def _open(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, isolation_level=None)
        try:
            db.execute("PRAGMA foreign_keys = ON")
            db.execute("PRAGMA synchronous = FULL")
            db.execute("CREATE TABLE IF NOT EXISTS approval "
                       "(request TEXT PRIMARY KEY, scope BLOB NOT NULL, assertion BLOB NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS attempt "
                       "(request TEXT REFERENCES approval(request), ordinal INTEGER CHECK(ordinal IN (1,2)), "
                       "task TEXT NOT NULL, evidence TEXT, PRIMARY KEY(request, ordinal), UNIQUE(request, task))")
            db.execute("CREATE TABLE IF NOT EXISTS revocation "
                       "(request TEXT PRIMARY KEY REFERENCES approval(request), scope_digest TEXT NOT NULL, "
                       "revoked_at TEXT NOT NULL, assertion BLOB NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS process_receipt "
                       "(request TEXT, ordinal INTEGER, outcome BLOB, PRIMARY KEY(request, ordinal), "
                       "FOREIGN KEY(request, ordinal) REFERENCES attempt(request, ordinal))")
            db.execute("CREATE TABLE IF NOT EXISTS result_delivery "
                       "(request TEXT, ordinal INTEGER, delivery_key TEXT NOT NULL UNIQUE, "
                       "comment_id INTEGER UNIQUE, PRIMARY KEY(request, ordinal), "
                       "FOREIGN KEY(request, ordinal) REFERENCES process_receipt(request, ordinal))")
            return db
        except Exception:
            db.close()
            raise

    def approve(self, scope: dict, assertion: dict, *, now: datetime) -> None:
        verify_owner(scope, assertion, credential_id=self.credential_id,
                     public_key_der=self.public_key_der, now=now)
        with closing(self._open()) as db:
            try:
                db.execute("INSERT INTO approval VALUES (?, ?, ?)",
                           (REQUEST_ID, _json(scope), _json(assertion)))
            except sqlite3.IntegrityError as error:
                raise ActivationDenied("pilot approval already exists; attempts cannot be reset") from error

    def revoke(self, scope_digest: str, assertion: dict, *, now: datetime) -> None:
        """Permanently stop new attempts in this exact scope; preserve attempts and results."""
        if now.utcoffset() is None:
            raise ActivationDenied("timezone required")
        with closing(self._open()) as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT scope, assertion FROM approval WHERE request = ?", (REQUEST_ID,)).fetchone()
            if row is None:
                raise ActivationDenied("no signed owner approval")
            scope, original = map(json.loads, row)
            if scope_digest != challenge(scope).hex():
                raise ActivationDenied("revocation scope differs from signed scope")
            verify_owner(scope, original, credential_id=self.credential_id,
                         public_key_der=self.public_key_der, now=_utc(scope["started_at"]))
            _verify_assertion(revocation_challenge(scope), assertion,
                              credential_id=self.credential_id, public_key_der=self.public_key_der)
            db.execute("INSERT OR IGNORE INTO revocation VALUES (?, ?, ?, ?)",
                       (REQUEST_ID, scope_digest, now.astimezone(timezone.utc).isoformat(), _json(assertion)))
            db.commit()

    def consume_before_launch(self, task_digest: str, *, head: str, pid: int, started_at: str,
                              now: datetime, observed_scope: dict | None = None,
                              require_process_receipt: bool = False) -> int:
        """Charge one attempt before dispatch. A crash or failure never refunds a slot."""
        with closing(self._open()) as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT scope, assertion FROM approval WHERE request = ?",
                             (REQUEST_ID,)).fetchone()
            if row is None:
                raise ActivationDenied("no signed owner approval")
            if db.execute("SELECT 1 FROM revocation WHERE request = ?", (REQUEST_ID,)).fetchone():
                raise ActivationDenied("signed owner approval revoked")
            scope, assertion = map(json.loads, row)
            verify_owner(scope, assertion, credential_id=self.credential_id,
                         public_key_der=self.public_key_der, now=now)
            if require_process_receipt and scope["version"] != 2:
                raise ActivationDenied("the launch adapter requires scoped authority")
            rows = db.execute("SELECT evidence FROM attempt WHERE request = ? ORDER BY ordinal",
                              (REQUEST_ID,)).fetchall()
            if len(rows) >= scope["max_attempts"]:
                raise ActivationDenied("two attempts already consumed" if scope["version"] == 1
                                       else "signed attempt limit already consumed")
            if rows and rows[-1][0] is None:
                raise ActivationDenied("prior attempt failed or is unverified; no automatic retry")
            if require_process_receipt and rows and not db.execute(
                "SELECT 1 FROM process_receipt WHERE request = ? AND ordinal = ? AND outcome IS NOT NULL",
                (REQUEST_ID, len(rows)),
            ).fetchone():
                raise ActivationDenied("prior checkpoint has no adapter receipt")
            expected_head = scope["head"]
            if scope["version"] == 2:
                expected_scope = {key: scope[key] for key in
                                  ("repository", "branch", "model", "fast", "paths", "intent_digest", "budget")}
                expected_scope.update(operation="RUN_INCLUDED_CYCLE", worktree_clean=True)
                if _json(observed_scope) != _json(expected_scope):
                    raise ActivationDenied("observed work differs from signed scope")
                if rows:
                    expected_head = self._checkpoint_head(scope, rows[-1][0])
            if (head, pid, _utc(started_at).isoformat()) != (expected_head, scope["pid"], scope["started_at"]):
                raise ActivationDenied("live identity differs from signed scope or verified checkpoint")
            if task_digest != scope["task_digests"][len(rows)]:
                raise ActivationDenied("task not next in signed scope")
            ordinal = len(rows) + 1
            db.execute("INSERT INTO attempt VALUES (?, ?, ?, NULL)", (REQUEST_ID, ordinal, task_digest))
            if require_process_receipt:
                db.execute("INSERT INTO process_receipt VALUES (?, ?, NULL)", (REQUEST_ID, ordinal))
            db.commit()
            return ordinal

    def record_process_receipt(self, ordinal: int, outcome: dict) -> str:
        """Store only bounded process metadata for an already consumed adapter attempt."""
        status = outcome.get("status")
        code = outcome.get("exit_code")
        spawned = outcome.get("spawned")
        if (
            type(ordinal) is not int or not 1 <= ordinal <= MAX_ATTEMPTS
            or set(outcome) != {"status", "exit_code", "elapsed_ms", "spawned"}
            or status not in {"exited", "exit-error", "cancelled", "timeout",
                              "launch-error", "cleanup-unverified"}
            or (code is not None and type(code) is not int)
            or type(outcome.get("elapsed_ms")) is not int or outcome["elapsed_ms"] < 0
            or type(spawned) is not bool
            or (status == "exited" and (code != 0 or not spawned))
            or (status == "exit-error" and (code in {None, 0} or not spawned))
            or (status == "launch-error" and (spawned or code is not None))
        ):
            raise ActivationDenied("invalid process receipt")
        payload = _json(outcome)
        with closing(self._open()) as db:
            written = db.execute(
                "UPDATE process_receipt SET outcome = ? WHERE request = ? AND ordinal = ? AND outcome IS NULL",
                (payload, REQUEST_ID, ordinal),
            )
            if written.rowcount != 1:
                raise ActivationDenied("no open adapter attempt")
        return sha256(payload).hexdigest()

    def _verify_result_signature(self, evidence: dict, signature: bytes) -> None:
        from cryptography.exceptions import InvalidSignature

        try:
            self.verifier_key.verify(signature, result_payload(evidence))
        except (InvalidSignature, TypeError, ValueError) as error:
            raise ActivationDenied("independent verifier signature required") from error

    def _checkpoint_head(self, scope: dict, stored: str) -> str:
        try:
            checkpoint = json.loads(stored)
            prior = checkpoint["report"]
            self._verify_result_signature(prior, bytes.fromhex(checkpoint["signature"]))
            if (
                prior["scope"] != challenge(scope).hex() or prior["ordinal"] != 1
                or prior["task"] != scope["task_digests"][0] or prior["base_sha"] != scope["head"]
                or not re.fullmatch(r"[0-9a-f]{40}", prior["result_sha"])
                or prior["result_sha"] == scope["head"]
            ):
                raise ActivationDenied("checkpoint scope mismatch")
            return prior["result_sha"]
        except (KeyError, TypeError, ValueError) as error:
            raise ActivationDenied("verified checkpoint is invalid") from error

    def record_verified_result(self, ordinal: int, *, evidence: dict, signature: bytes) -> None:
        """Only the independently configured verifier can record proof of tests and net cost."""
        if type(ordinal) is not int or not 1 <= ordinal <= MAX_ATTEMPTS:
            raise ActivationDenied("invalid attempt ordinal")
        self._verify_result_signature(evidence, signature)
        with closing(self._open()) as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT scope, assertion, task, evidence FROM approval JOIN attempt "
                "USING(request) WHERE request = ? AND ordinal = ?", (REQUEST_ID, ordinal),
            ).fetchone()
            if row is None or row[3] is not None:
                raise ActivationDenied("no unverified attempt")
            scope, assertion = map(json.loads, row[:2])
            # Validate the immutable approval even if result collection starts after expiry.
            verify_owner(scope, assertion, credential_id=self.credential_id,
                         public_key_der=self.public_key_der, now=_utc(scope["started_at"]))
            process = db.execute(
                "SELECT outcome FROM process_receipt WHERE request = ? AND ordinal = ?", (REQUEST_ID, ordinal),
            ).fetchone()
            if process is not None and (
                process[0] is None or json.loads(process[0])["status"] != "exited"
                or evidence.get("process_receipt_sha256") != sha256(process[0]).hexdigest()
            ):
                raise ActivationDenied("verified result does not match a successful adapter receipt")
            expected_base = scope["head"]
            if scope["version"] == 2:
                if ordinal == 2:
                    prior = db.execute(
                        "SELECT evidence FROM attempt WHERE request = ? AND ordinal = 1", (REQUEST_ID,),
                    ).fetchone()
                    if prior is None or prior[0] is None:
                        raise ActivationDenied("no verified checkpoint")
                    expected_base = self._checkpoint_head(scope, prior[0])
                if evidence.get("base_sha") != expected_base:
                    raise ActivationDenied("result base differs from verified checkpoint")
            if not (
                evidence.get("scope") == challenge(scope).hex()
                and type(evidence.get("ordinal")) is int and evidence["ordinal"] == ordinal
                and evidence.get("task") == row[2]
                and re.fullmatch(r"[0-9a-f]{40}", str(evidence.get("result_sha", "")))
                and evidence["result_sha"] != expected_base
                and re.fullmatch(r"[0-9a-f]{64}", str(evidence.get("test_log_sha256", "")))
                and re.fullmatch(r"[0-9a-f]{64}", str(evidence.get("provider_event_sha256", "")))
                and evidence.get("test_exit") == 0 and type(evidence.get("test_exit")) is int
                and evidence.get("additional_cost_krw") == 0
                and type(evidence.get("additional_cost_krw")) is int
            ):
                raise ActivationDenied("independent evidence is incomplete or does not match the attempt")
            result = db.execute("UPDATE attempt SET evidence = ? WHERE request = ? "
                                "AND ordinal = ? AND evidence IS NULL",
                                (_json({"report": evidence, "signature": signature.hex()}).decode(),
                                 REQUEST_ID, ordinal))
            if result.rowcount != 1:
                raise ActivationDenied("no unverified attempt")
            db.commit()

    def bridge_checkpoint(self, task_digest: str, intent_digest: str) -> dict | None:
        """Read a scope-bound attempt without creating tables or claiming delivery."""
        if not self.path.is_file():
            return None
        uri = self.path.resolve().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as db:
            row = db.execute(
                "SELECT scope, assertion, ordinal, evidence, outcome FROM approval "
                "JOIN attempt USING(request) LEFT JOIN process_receipt USING(request, ordinal) "
                "WHERE request = ? AND task = ?", (REQUEST_ID, task_digest),
            ).fetchone()
        if row is None:
            return None
        raw_scope, raw_assertion, ordinal, stored, outcome = row
        scope = json.loads(raw_scope)
        verify_owner(scope, json.loads(raw_assertion), credential_id=self.credential_id,
                     public_key_der=self.public_key_der, now=_utc(scope["started_at"]))
        if scope.get("intent_digest") != intent_digest or scope["task_digests"] != [task_digest]:
            raise ActivationDenied("bridge scope requires a separate single-attempt approval")
        digest = challenge(scope).hex()
        process = json.loads(outcome) if outcome is not None else {}
        result = {
            "run_id": sha256(_json(["cursor-control-bridge/v1", digest, ordinal, task_digest])).hexdigest(),
            "scope": digest, "process_receipt_sha256": sha256(outcome).hexdigest() if outcome is not None else None,
            "ordinal": ordinal, "receipt_status": process.get("status"), "exit_code": process.get("exit_code"),
            "elapsed_ms": process.get("elapsed_ms"), "verified": False,
        }
        if stored is not None:
            evidence = json.loads(stored)
            report = evidence["report"]
            self._verify_result_signature(report, bytes.fromhex(evidence["signature"]))
            if (
                outcome is None or process["status"] != "exited" or report.get("scope") != digest
                or report.get("ordinal") != ordinal or report.get("task") != task_digest
                or report.get("process_receipt_sha256") != sha256(outcome).hexdigest()
            ):
                raise ActivationDenied("bridge result differs from the signed attempt")
            result.update(verified=True, evidence={key: report.get(key) for key in (
                "result_sha", "diff_sha256", "source_comment_id", "test_profile", "test_exit",
                "test_log_sha256", "provider_event_sha256", "additional_cost_krw", "started_at", "ended_at",
                "task_id", "unresolved",
            )})
        return result

    def verified_agent_outbox(self, *, read_only: bool = False) -> list[dict]:
        """Revalidate signed results at export, and expose only public-safe fields."""
        if read_only and not self.path.is_file():
            return []
        connection = (sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True)
                      if read_only else self._open())
        with closing(connection) as db:
            rows = db.execute(
                "SELECT ordinal, task, evidence, outcome, scope, assertion, comment_id, delivery_key "
                "FROM attempt JOIN process_receipt USING(request, ordinal) JOIN approval USING(request) "
                "LEFT JOIN result_delivery USING(request, ordinal) "
                "WHERE request = ? AND outcome IS NOT NULL AND evidence IS NOT NULL ORDER BY ordinal",
                (REQUEST_ID,),
            ).fetchall()
        result = []
        for ordinal, task, evidence, outcome, raw_scope, raw_assertion, comment_id, reservation in rows:
            scope = json.loads(raw_scope)
            verify_owner(scope, json.loads(raw_assertion), credential_id=self.credential_id,
                         public_key_der=self.public_key_der, now=_utc(scope["started_at"]))
            signed = json.loads(evidence)
            report = signed["report"]
            self._verify_result_signature(report, bytes.fromhex(signed["signature"]))
            digest = challenge(scope).hex()
            if (
                report.get("scope") != digest or report.get("ordinal") != ordinal
                or report.get("task") != task or scope["task_digests"][ordinal - 1] != task
                or report.get("process_receipt_sha256") != sha256(outcome).hexdigest()
                or json.loads(outcome).get("status") != "exited"
            ):
                raise ActivationDenied("outbox result does not match signed process evidence")
            source = report.get("source_comment_id")
            key = sha256(_json(["asv-result-v1", digest, ordinal, task])).hexdigest()
            if reservation is not None and reservation != key:
                raise ActivationDenied("outbox reservation does not match signed process evidence")
            row = {"ordinal": ordinal, "task_digest": task, "source_comment_id": (
                source if type(source) is int and source > 0 else None
            ), "delivery_key": key,
                "comment_id": comment_id, **{
                key: report[key]
                for key in ("result_sha", "test_log_sha256", "provider_event_sha256",
                            "additional_cost_krw", "process_receipt_sha256")
            }}
            if read_only:
                row["delivery_reserved"] = reservation is not None
            result.append(row)
        return result

    def claim_agent_delivery(self, ordinal: int, key: str) -> bool:
        """At most one sender may try a POST; an interrupted claim only reconciles by GET."""
        with closing(self._open()) as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute(
                "SELECT delivery_key FROM result_delivery WHERE request = ? AND ordinal = ?",
                (REQUEST_ID, ordinal),
            ).fetchone()
            if existing is not None:
                if existing[0] != key:
                    raise ActivationDenied("delivery key does not match reserved attempt")
                return False
            db.execute("INSERT INTO result_delivery VALUES (?, ?, ?, NULL)", (REQUEST_ID, ordinal, key))
            db.commit()
        return True

    def confirm_agent_delivery(self, ordinal: int, key: str, comment_id: int) -> None:
        if type(comment_id) is not int or comment_id <= 0:
            raise ActivationDenied("invalid delivery acknowledgement")
        with closing(self._open()) as db:
            result = db.execute(
                "UPDATE result_delivery SET comment_id = ? WHERE request = ? AND ordinal = ? "
                "AND delivery_key = ? AND (comment_id IS NULL OR comment_id = ?)",
                (comment_id, REQUEST_ID, ordinal, key, comment_id),
            )
            if result.rowcount != 1:
                raise ActivationDenied("delivery acknowledgement does not match reservation")

    def counts(self) -> tuple[int, int]:
        with closing(self._open()) as db:
            return db.execute("SELECT COUNT(*), COUNT(evidence) FROM attempt WHERE request = ?",
                              (REQUEST_ID,)).fetchone()


def console_page(scope: dict | None = None, credential_id: bytes = b"") -> str:
    active = scope is not None and bool(credential_id)
    if active:
        fields = (
            ("선택 모델", scope["model"]), ("유효기간 (UTC)", scope["expires_at"]),
            ("대상", f"{scope['repository']} · {scope['branch']}"),
            ("검증 대상 SHA", scope["head"]),
            ("감시기", f"PID {scope['pid']} · {scope['started_at']}"),
            ("허용 경로", "\n".join(scope["paths"])),
            ("허용 동작", "\n".join(scope["operations"])),
            ("순서가 지정된 두 작업의 해시", "\n".join(scope["task_digests"])),
        )
        details = "<dl>" + "".join(
            f"<dt>{html.escape(label)}</dt><dd>{html.escape(value)}</dd>"
            for label, value in fields
        ) + "</dl>"
    else:
        details = (
            "<p>공식 CLI 지원: GPT-6.2 Sol / Astra · 레거시 Pro+ 사용량 풀: Other Models</p>"
            f"<p role=\"status\">{html.escape(NO_LIVE_PROVIDER)}</p>"
        )
    button = "" if active else " disabled"
    script = ""
    if active:
        script = f"""<script>
        const decode = s => Uint8Array.from(atob((s+'='.repeat((4-s.length%4)%4))
          .replaceAll('-','+').replaceAll('_','/')), c => c.charCodeAt(0));
        const encode = b => btoa(String.fromCharCode(...new Uint8Array(b)))
          .replaceAll('+','-').replaceAll('/','_').replace(/=+$/,'');
        const button = document.querySelector('button');
        button.onclick = async () => {{
          button.disabled = true;
          const status = document.getElementById('status');
          try {{
            const credential = await navigator.credentials.get({{publicKey:{{
              challenge:decode('{_b64(challenge(scope))}'), rpId:'{RP_ID}',
              allowCredentials:[{{type:'public-key',id:decode('{_b64(credential_id)}')}}],
              userVerification:'required', timeout:60000
            }}}});
            const a = credential.response;
            const result = await fetch('/approve', {{method:'POST',
              headers:{{'Content-Type':'application/json'}},body:JSON.stringify({{
                id:encode(credential.rawId),clientDataJSON:encode(a.clientDataJSON),
                authenticatorData:encode(a.authenticatorData),signature:encode(a.signature)
              }})}});
            if (!result.ok) throw Error();
            status.textContent = '운영자 승인 저장 완료. 이 화면은 실행을 시작하지 않습니다.';
          }} catch {{
            status.textContent = '승인 거부 또는 취소. 확인 후 화면을 다시 여십시오.';
          }}
        }};
        </script>"""
    return f"""<!doctype html><html lang="ko"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>ARKAON SUPERVISOR</title>
<style>body{{font:16px system-ui;color:#17233a;background:#edf2f7;margin:4vh auto;max-width:48rem;padding:1rem}}
main{{background:white;padding:2rem;border-radius:1rem}}h1{{margin:.25rem 0}}button{{padding:.8rem 1rem}}
dt{{font-weight:600}}dd{{margin:0 0 .8rem;white-space:pre-wrap;overflow-wrap:anywhere}}</style>
<main><header>LOCAL EXECUTION CONTROL</header><h1>ARKAON SUPERVISOR</h1>
<p>개발 모델: GPT-6.2 · Fast 끔 · 최대 시도 2회 · 추가 과금 0원</p>
<p>운영 감시기: 교체 및 복구는 승인 범위와 사전 검증이 모두 일치할 때만 허용</p>
{details}
<button{button}>Windows 소유자 인증 및 승인 저장</button><p id="status" role="status"></p>
</main>{script}</html>"""


def serve_console(scope: dict | None = None, journal: PilotJournal | None = None) -> None:
    """Bind only to loopback. A trusted controller supplies a prevalidated scope and enrolled key."""
    if (scope is None) != (journal is None):
        raise ActivationDenied("scope and trusted journal must be supplied together")

    class Handler(BaseHTTPRequestHandler):
        timeout = 5

        def log_message(self, *_args):
            pass

        def respond(self, status: int, body: str) -> None:
            self.send_response(status)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Content-Security-Policy",
                             "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
                             "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'")
            self.end_headers()
            self.wfile.write(body.encode("utf-8"))

        def do_GET(self):
            if self.headers.get("Host") != f"{RP_ID}:{PORT}" or self.path != "/":
                self.respond(404, "Not found")
                return
            self.respond(200, console_page(scope, journal.credential_id if journal else b""))

        def do_POST(self):
            if (self.path != "/approve" or self.headers.get("Host") != f"{RP_ID}:{PORT}"
                    or self.headers.get("Origin") != ORIGIN or journal is None or scope is None
                    or self.headers.get_content_type() != "application/json"):
                self.respond(403, "Approval unavailable")
                return
            try:
                length = int(self.headers["Content-Length"])
                if not 0 < length <= 8192:
                    raise ActivationDenied("invalid request size")
                assertion = json.loads(self.rfile.read(length))
                journal.approve(scope, assertion, now=datetime.now(timezone.utc))
            except (KeyError, OSError, sqlite3.Error, TypeError, ValueError):
                self.respond(403, "Approval denied")
                return
            self.respond(200, "Approved")

    with HTTPServer(("127.0.0.1", PORT), Handler) as server:
        print(f"ARKAON SUPERVISOR: {ORIGIN}/", flush=True)
        server.serve_forever()


def main() -> None:
    parser = argparse.ArgumentParser(description="ARKAON SUPERVISOR local preview")
    parser.add_argument("--preview", action="store_true", required=True)
    parser.parse_args()
    serve_console()


if __name__ == "__main__":
    main()
