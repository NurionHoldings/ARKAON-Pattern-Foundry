"""Data-only handoff at the Native Guard V1 boundary.

No loading Guard code, applying proposals, starting tests, or granting execution.
All snapshots and the acceptance registry must come from the protected host.
"""

from __future__ import annotations

import json
import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from hashlib import sha256
from pathlib import PureWindowsPath

from .development_orchestrator import HUMAN_ONLY, TaskContract
from .development_relay import parse_blocks, technical_support_reference
from .orchestrator_storage import serialize_task_contract


class HandoffDenied(ValueError):
    """The handoff does not match the protected context."""


def _hex(value: str, length: int) -> bool:
    return isinstance(value, str) and re.fullmatch(rf"[a-f0-9]{{{length}}}", value) is not None


def _path(path: str) -> str:
    parts = path.split("/")
    if any(
        part.casefold() in {"", ".", "..", ".git"}
        or part.endswith((" ", "."))
        or re.search(r'[\\:<>"|?*\x00-\x1f]', part)
        or PureWindowsPath(part).is_reserved()
        for part in parts
    ):
        raise HandoffDenied("UNSAFE_PATH")
    return path.casefold()


def _digest(document: object) -> str:
    return sha256(json.dumps(document, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


@dataclass(frozen=True)
class GuardPin:
    commit: str
    artifact_sha256: str


@dataclass(frozen=True)
class ProposedEdit:
    path: str
    before_sha256: str
    after_sha256: str


@dataclass(frozen=True)
class GuardProposal:
    guard: GuardPin
    base_commit: str
    contract_sha256: str
    analysis_sha256: str
    edits: tuple[ProposedEdit, ...]


@dataclass(frozen=True)
class HandoffRecord:
    proposal_sha256: str
    change_key: str
    base_commit: str
    guard: GuardPin
    edits: tuple[ProposedEdit, ...]
    execution_allowed: bool = False


def contract_digest(task: TaskContract) -> str:
    # State and lease belong to the Supervisor, not to the Guard input contract.
    document = json.loads(serialize_task_contract(task))
    for key in ("status", "lease_token", "claimed_by", "produced_artifacts"):
        document.pop(key)
    return _digest(document)


def bind_support_reference(
    task: TaskContract, *, saved: Mapping, fetched_comment: dict,
    repository: str, branch: str, expected_comment_id: int,
) -> dict:
    """Attach provenance to an existing contract, without supplying scope or approval."""
    observed = technical_support_reference(
        fetched_comment, parse_blocks(str(fetched_comment.get("body") or "")),
    )
    if (
        observed is None or dict(saved) != observed
        or (observed["repository"], observed["branch"], observed["comment_id"])
        != (repository, branch, expected_comment_id)
    ):
        raise HandoffDenied("SUPPORT_PROVENANCE_MISMATCH")
    return {
        "task_id": str(task.task_id),
        "contract_sha256": contract_digest(task),
        "support": observed,
        "execution_allowed": False,
    }


def inspect_proposal(
    task: TaskContract, proposal: GuardProposal, *, trusted_pin: GuardPin | None,
    base_commit: str, base_files: Mapping[str, bytes], candidate_files: Mapping[str, bytes],
    prior_change_keys: Collection[str],
) -> HandoffRecord:
    """Compare a proposal to host snapshots of existing files; never use its paths to open files."""
    if (
        trusted_pin is None or trusted_pin != proposal.guard
        or not _hex(trusted_pin.commit, 40) or not _hex(trusted_pin.artifact_sha256, 64)
    ):
        raise HandoffDenied("UNPINNED_GUARD")
    if (
        task.kind in HUMAN_ONLY or not task.intent_fingerprint
        or not _hex(base_commit, 40) or proposal.base_commit != base_commit
        or proposal.contract_sha256 != contract_digest(task)
        or not _hex(proposal.analysis_sha256, 64)
    ):
        raise HandoffDenied("PROPOSAL_CONTEXT_MISMATCH")
    if proposal.edits and "WRITE_WORKTREE" not in task.requested_operations:
        raise HandoffDenied("EDIT_OUTSIDE_CONTRACT")
    allowed = {_path(path): path for path in task.allowed_paths}
    if not allowed or len(allowed) != len(task.allowed_paths):
        raise HandoffDenied("AMBIGUOUS_SCOPE")
    paths = {_path(edit.path): edit.path for edit in proposal.edits}
    if len(paths) != len(proposal.edits):
        raise HandoffDenied("DUPLICATE_EDIT")
    if any(allowed.get(key) != path for key, path in paths.items()):
        raise HandoffDenied("EDIT_OUTSIDE_CONTRACT")
    if set(candidate_files) != set(paths.values()) or not set(candidate_files) <= base_files.keys():
        raise HandoffDenied("SNAPSHOT_SCOPE_MISMATCH")
    edits = tuple(sorted(proposal.edits, key=lambda edit: edit.path))
    for edit in edits:
        before = sha256(base_files[edit.path]).hexdigest()
        after = sha256(candidate_files[edit.path]).hexdigest()
        if before == after or (before, after) != (edit.before_sha256, edit.after_sha256):
            raise HandoffDenied("EDIT_HASH_MISMATCH")
    # Deduplicate the same changes even when analysis metadata or file order changes.
    changes = [[edit.path, edit.before_sha256, edit.after_sha256] for edit in edits]
    key = _digest([str(task.task_id), base_commit, changes or proposal.analysis_sha256])
    if key in prior_change_keys:
        raise HandoffDenied("DUPLICATE_PROPOSAL")
    proposal_sha = _digest([
        proposal.contract_sha256, base_commit, trusted_pin.commit, trusted_pin.artifact_sha256,
        proposal.analysis_sha256, changes,
    ])
    return HandoffRecord(proposal_sha, key, base_commit, trusted_pin, edits)


def link_test_evidence(
    record: HandoffRecord, *, proposal_sha256: str, test_log_sha256: str,
) -> dict[str, str | bool]:
    """Link a log reference only; this neither validates the log nor marks tests passed."""
    if proposal_sha256 != record.proposal_sha256 or not _hex(test_log_sha256, 64):
        raise HandoffDenied("TEST_EVIDENCE_MISMATCH")
    return {
        "proposal_sha256": proposal_sha256,
        "test_log_sha256": test_log_sha256,
        "independently_verified": False,
        "execution_allowed": False,
    }
