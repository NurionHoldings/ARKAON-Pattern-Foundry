from dataclasses import replace
from hashlib import sha256
from uuid import uuid4
from zipfile import ZipFile

import pytest

from apf.development_orchestrator import TaskContract, TaskKind, TaskStatus
from apf.development_relay import parse_blocks, technical_support_reference
from apf.native_guard_handoff import (
    GuardPin,
    GuardProposal,
    HandoffDenied,
    ProposedEdit,
    bind_support_reference,
    contract_digest,
    inspect_proposal,
    link_test_evidence,
)
from scripts import inspect_native_guard_v1_delivery as delivery

BRANCH = "feat/image-quality-guard"
REPO = "NurionHoldings/ARKAON-Pattern-Foundry"
HEAD = "a" * 40
PIN = GuardPin("b" * 40, "c" * 64)
PATH = "src/example.py"
BEFORE = b"VALUE = 1\n"
AFTER = b"VALUE = 2\n"


@pytest.fixture
def payload():
    task = TaskContract(
        task_id=uuid4(), kind=TaskKind.BUILD, intent_fingerprint="fixture",
        objective="Synthetic proposal only", allowed_paths=(PATH,),
        expected_artifacts=(), requested_operations=("READ_WORKTREE", "WRITE_WORKTREE"),
    )
    edit = ProposedEdit(PATH, sha256(BEFORE).hexdigest(), sha256(AFTER).hexdigest())
    return task, GuardProposal(PIN, HEAD, contract_digest(task), "d" * 64, (edit,))


def inspect(task, proposal, **overrides):
    kwargs = {
        "trusted_pin": PIN, "base_commit": HEAD, "base_files": {PATH: BEFORE},
        "candidate_files": {PATH: AFTER}, "prior_change_keys": (),
    }
    return inspect_proposal(task, proposal, **(kwargs | overrides))


def test_proposal_and_linked_test_log_are_not_approval(payload):
    task, proposal = payload
    leased = replace(task, status=TaskStatus.RUNNING, lease_token=uuid4(), claimed_by="fixture")
    record = inspect(leased, proposal)
    assert record.guard == PIN and record.base_commit == HEAD
    assert record.edits == proposal.edits and record.execution_allowed is False
    evidence = link_test_evidence(
        record, proposal_sha256=record.proposal_sha256, test_log_sha256="e" * 64,
    )
    assert evidence["independently_verified"] is evidence["execution_allowed"] is False
    with pytest.raises(HandoffDenied, match="TEST_EVIDENCE_MISMATCH"):
        link_test_evidence(record, proposal_sha256="0" * 64, test_log_sha256="e" * 64)


@pytest.mark.parametrize("pin", [None, GuardPin("f" * 40, PIN.artifact_sha256)])
def test_missing_or_changed_delivery_is_refused(payload, pin):
    with pytest.raises(HandoffDenied, match="UNPINNED_GUARD"):
        inspect(*payload, trusted_pin=pin)


def test_changed_contract_and_head_are_refused(payload):
    task, proposal = payload
    with pytest.raises(HandoffDenied, match="PROPOSAL_CONTEXT_MISMATCH"):
        inspect(replace(task, objective="another"), proposal)
    with pytest.raises(HandoffDenied, match="PROPOSAL_CONTEXT_MISMATCH"):
        inspect(task, proposal, base_commit="0" * 40)
    read_only = replace(task, requested_operations=("READ_WORKTREE",))
    with pytest.raises(HandoffDenied, match="EDIT_OUTSIDE_CONTRACT"):
        inspect(read_only, replace(proposal, contract_sha256=contract_digest(read_only)))


@pytest.mark.parametrize("path", ["../example.py", "src/AUX.py", "src/a.py:stream", ".GIT/config"])
def test_unsafe_windows_paths_are_refused(payload, path):
    task, proposal = payload
    with pytest.raises(HandoffDenied, match="UNSAFE_PATH"):
        inspect(task, replace(proposal, edits=(replace(proposal.edits[0], path=path),)))


def test_undeclared_content_case_aliases_and_wrong_hashes_are_refused(payload):
    task, proposal = payload
    alias = replace(proposal.edits[0], path=PATH.upper())
    with pytest.raises(HandoffDenied, match="DUPLICATE_EDIT"):
        inspect(task, replace(proposal, edits=(*proposal.edits, alias)))
    with pytest.raises(HandoffDenied, match="EDIT_OUTSIDE_CONTRACT"):
        inspect(task, replace(proposal, edits=(alias,)))
    with pytest.raises(HandoffDenied, match="SNAPSHOT_SCOPE_MISMATCH"):
        inspect(task, proposal, candidate_files={PATH: AFTER, "outside.py": b"extra"})
    with pytest.raises(HandoffDenied, match="EDIT_HASH_MISMATCH"):
        inspect(task, proposal, base_files={PATH: b"old base"})
    with pytest.raises(HandoffDenied, match="EDIT_HASH_MISMATCH"):
        inspect(task, proposal, candidate_files={PATH: BEFORE})


def test_different_analysis_metadata_cannot_replay_same_changes(payload):
    task, proposal = payload
    first = inspect(task, proposal)
    second = replace(proposal, analysis_sha256="0" * 64)
    assert inspect(task, second).proposal_sha256 != first.proposal_sha256
    with pytest.raises(HandoffDenied, match="DUPLICATE_PROPOSAL"):
        inspect(task, second, prior_change_keys={first.change_key})


def test_support_attachment_rechecks_source_and_leaves_contract_unchanged(payload):
    task, _ = payload
    body = f"state: TECHNICAL_SUPPORT\nrepository: {REPO}\nbranch: {BRANCH}\ntask_id: reference"
    comment = {"id": 42, "author": "NurionHoldings", "body": body}
    saved = technical_support_reference(comment, parse_blocks(body))
    field = {"repository": REPO, "branch": BRANCH, "expected_comment_id": 42}
    result = bind_support_reference(task, saved=saved, fetched_comment=comment, **field)
    assert result["contract_sha256"] == contract_digest(task)
    assert result["task_id"] == str(task.task_id) and result["execution_allowed"] is False
    assert task.approval_ref is None and task.lease_token is None
    for changed in (
        {**comment, "author": "untrusted"},
        {**comment, "body": body + "\nchanged"},
        {**comment, "body": body + "\nstate: TASK_REQUEST"},
    ):
        with pytest.raises(HandoffDenied, match="SUPPORT_PROVENANCE_MISMATCH"):
            bind_support_reference(task, saved=saved, fetched_comment=changed, **field)
    with pytest.raises(HandoffDenied, match="SUPPORT_PROVENANCE_MISMATCH"):
        bind_support_reference(task, saved=saved, fetched_comment=comment, **(field | {"branch": "main"}))


@pytest.mark.parametrize("change", ["none", "archive", "member", "duplicate"])
def test_guard_delivery_checks_bytes_without_import_or_extraction(tmp_path, monkeypatch, change):
    module = b"raise RuntimeError('must not import this fixture')\n"
    tests = b"# fixture only\n"
    path = tmp_path / "delivery.zip"
    with ZipFile(path, "w") as archive:
        archive.writestr("payload/native_guard.py", module)
        archive.writestr("tests/test_native_guard.py", tests)
        if change == "duplicate":
            archive.writestr("another/native_guard.py", module)
    if change != "archive":
        monkeypatch.setattr(delivery, "ARCHIVE_SHA256", sha256(path.read_bytes()).hexdigest())
    monkeypatch.setattr(delivery, "MEMBER_SHA256", {
        "native_guard.py": sha256(module).hexdigest(),
        "test_native_guard.py": sha256(b"changed" if change == "member" else tests).hexdigest(),
    })
    if change == "none":
        result = delivery.inspect_delivery(path)
        assert result["members"] == delivery.MEMBER_SHA256
        assert result["execution_allowed"] is result["fixed_guard_revision_verified"] is False
    else:
        with pytest.raises(ValueError):
            delivery.inspect_delivery(path)
    assert list(tmp_path.iterdir()) == [path]
