"""Foundry #191 remote control intake. The public issue confers no local authority."""
from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from uuid import UUID

from .asset_dna import AssetIdentity
from .development_orchestrator import TaskContract
from .development_relay import ALLOWED_AUTHORS, ALLOWED_BRANCHES, locked_update, parse_blocks
from .native_supervisor_gate import NativeConsent, NativeDenied, NativeJournal, signed_bytes
from .portable_migration import MigrationPlan, VolumeProbe, migrate

OPERATION_IDS = frozenset(f"ARK-RC-{number:02}" for number in range(1, 9))
_FIELDS = frozenset({"state", "task_id", "repository", "branch", "base_sha", "objective", "cursor_auto_execute",
                     "expires_at"})
_HEX40 = re.compile(r"[a-f0-9]{40}")
_HEX64 = re.compile(r"[a-f0-9]{64}")


@dataclass(frozen=True)
class RemoteRequest:
    comment_id: int
    body_sha256: str
    operation: str
    task_id: str
    repository: str
    branch: str
    base_sha: str
    expires_at: str

    @property
    def approval_ref(self) -> str:
        return "rc-v1:" + sha256(signed_bytes("arkaon.remote-intake/v1", asdict(self))).hexdigest()


def decode_request(comment: dict) -> RemoteRequest | None:
    body, comment_id = comment.get("body"), comment.get("id")
    if (
        not isinstance(body, str) or len(body) > 8192
        or type(comment_id) is not int or comment_id <= 0
        or comment.get("author") not in ALLOWED_AUTHORS
    ):
        return None
    blocks = parse_blocks(body)
    if len(blocks) != 1:
        return None
    block = blocks[0]
    operation = block.get("objective")
    repo, branch, head = (block.get(key, "") for key in ("repository", "branch", "base_sha"))
    if (
        set(block) - _FIELDS or block.get("state") != "TASK_REQUEST" or operation not in OPERATION_IDS
        or block.get("cursor_auto_execute", "false") != "false"
        or branch not in ALLOWED_BRANCHES.get(repo, ()) or _HEX40.fullmatch(head) is None
    ):
        return None
    try:
        task = UUID(block.get("task_id", ""))
        expires = datetime.fromisoformat(block.get("expires_at", ""))
        if expires.utcoffset() is None:
            return None
        deadline = expires.astimezone(UTC).isoformat()
    except (ValueError, OverflowError):
        return None
    if str(task) != block["task_id"] or task.int == 0:
        return None
    return RemoteRequest(comment_id, sha256(body.encode()).hexdigest(), operation, str(task), repo, branch, head,
                         deadline)


def receive(queue: Path, comments: Iterable[dict], *, now: datetime | None = None) -> dict:
    """Persist immutable candidate records only; conflicting edits never supersede them."""
    snapshot = tuple(comments)
    ids = {row["id"] for row in snapshot}
    if len(ids) != len(snapshot):
        raise NativeDenied("REMOTE_SNAPSHOT_DUPLICATE_COMMENT")
    now = datetime.now(UTC) if now is None else now
    if now.utcoffset() is None:
        raise NativeDenied("REMOTE_AWARE_CLOCK_REQUIRED")
    observations = []

    def record(document: dict) -> None:
        entries = document["preserved_fields"].setdefault("remote_intake_v1", {})
        by_task = {item["request"]["task_id"]: key for key, item in entries.items()}
        for row in sorted(snapshot, key=lambda row: row["id"]):
            key = str(row["id"])
            request = decode_request(row)
            duplicate = False
            if key in entries:
                original = entries[key]["request"]
                if request is None and original.get("expires_at") is None and (
                    original["body_sha256"] == sha256(row["body"].encode()).hexdigest()
                ):
                    entries[key]["state"] = "expired"
                elif request is None or original != asdict(request):
                    entries[key]["state"] = "conflicted"
                else:
                    duplicate = True
            elif request is not None and request.task_id not in by_task:
                entries[key] = {"request": asdict(request), "state": "awaiting-local-approval"}
                by_task[request.task_id] = key
            elif request is not None:
                entries[by_task[request.task_id]]["state"] = "conflicted"
                observations.append({"comment_id": request.comment_id, "task_id": request.task_id,
                                     "body_sha256": request.body_sha256, "state": "conflicted", "duplicate": True})
            if key in entries:
                entry = entries[key]
                details = entry["request"]
                if entry["state"] == "awaiting-local-approval" and (
                    not details.get("expires_at") or datetime.fromisoformat(details["expires_at"]) <= now
                ):
                    entry["state"] = "expired"
                observations.append({"comment_id": row["id"], "task_id": details["task_id"],
                                     "body_sha256": details["body_sha256"], "state": entry["state"],
                                     "duplicate": duplicate})
        # The reader supplies a complete snapshot; disappearance also invalidates a request.
        for key in entries.keys() - {str(i) for i in ids}:
            entries[key]["state"] = "conflicted"

    result = locked_update(queue, record)
    entries = result["preserved_fields"]["remote_intake_v1"]
    return {
        "operation": "ARK-RC-01",
        "candidates": sum(item["state"] == "awaiting-local-approval" for item in entries.values()),
        "conflicts": sum(item["state"] == "conflicted" for item in entries.values()),
        "expired": sum(item["state"] == "expired" for item in entries.values()),
        "observations": observations,
        "execution_allowed": False,
    }


def bind_native_request(
    request: RemoteRequest, *, latest_comment: dict, task: TaskContract,
    consent: NativeConsent, observed_repo: str, observed_branch: str, observed_head: str,
    now: datetime | None = None,
) -> None:
    """Deliberately no dispatch: the next step is still the protected signed NativeJournal."""
    if (
        request.operation != "ARK-RC-04" or decode_request(latest_comment) != request
        or (request.repository, request.branch, request.base_sha) != (observed_repo, observed_branch, observed_head)
        or request.task_id != str(task.task_id) or task.approval_ref != request.approval_ref
        or consent.head != observed_head
    ):
        raise NativeDenied("REMOTE_NATIVE_BINDING_MISMATCH")
    clock = datetime.now(UTC) if now is None else now
    deadline = datetime.fromisoformat(request.expires_at)
    if clock.utcoffset() is None or consent.expires.utcoffset() is None or clock >= deadline or consent.expires > deadline:
        raise NativeDenied("REMOTE_NATIVE_EXPIRY_MISMATCH")


def local_status(preflight: dict) -> dict:
    """Reduce existing Windows preflight output; keep identities and paths local."""
    known = {"found", "not-found", "absent-or-not-visible", "unavailable"}
    return {
        "operation": "ARK-RC-02",
        "worker_account": preflight.get("account_query") if preflight.get("account_query") in known else "unavailable",
        "scheduled_worker": preflight.get("task_query") if preflight.get("task_query") in known else "unavailable",
        "operating_isolation_verified": False, "sent": False,
    }


def inventory_summary(survey: dict) -> dict:
    """Export counts only from a locally approved Asset DNA survey."""
    if survey.get("schema") != "arkaon.asset-survey-candidates/v1" or survey.get("status") != "review-only":
        raise NativeDenied("LOCAL_ASSET_SURVEY_REQUIRED")
    return {
        "operation": "ARK-RC-03",
        "projects": [{"files_measured": result["files_measured"], "bytes_measured": result["bytes_measured"]}
                     for result in survey["projects"]],
        "sent": False,
    }


def verified_return(journal: NativeJournal, request: UUID) -> dict:
    """Allowlisted evidence only; no sender, logs, file contents, or local paths."""
    for row in journal.outbox():
        if row["request"] == str(request):
            return {"operation": "ARK-RC-06", **row, "sent": False}
    raise NativeDenied("NO_INDEPENDENTLY_VERIFIED_REMOTE_RESULT")


def track_serial(records: Iterable[AssetIdentity], serial: str, *, approved_project: str) -> dict:
    """Query an operator-selected snapshot, never the active or remote-selected catalog."""
    matching = [record for record in records if record.project == approved_project and record.serial == serial]
    if len(matching) != 1 or _HEX64.fullmatch(matching[0].sha256) is None:
        raise NativeDenied("ASSET_SERIAL_NOT_UNIQUE_OR_NOT_APPROVED")
    row = matching[0]
    return {"operation": "ARK-RC-07", "serial": row.serial, "project": row.project,
            "version": row.version, "sha256": row.sha256, "sent": False}


def copy_backup(
    plan: MigrationPlan, source: Path, target: Path, *,
    probe: VolumeProbe, locally_approved_plan_sha256: str,
) -> dict:
    """Only locally provided roots, volume identities and plan approval; no GitHub sender."""
    return {"operation": "ARK-RC-08", "sent": False,
            "certificate": migrate(plan, source, target, probe=probe, approved_plan_sha256=locally_approved_plan_sha256)}
