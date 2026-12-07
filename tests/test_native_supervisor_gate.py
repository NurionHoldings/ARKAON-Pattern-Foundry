import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from apf.development_orchestrator import TaskContract, TaskKind, TaskStatus
from apf.execution_sandbox import prepare_execution_sandbox
from apf.native_guard_handoff import contract_digest
from apf.native_supervisor_gate import (
    NativeConsent,
    NativeDenied,
    NativeJournal,
    NativeProcessReport,
    signed_bytes,
)
from apf.native_windows_job_probe import verify_job_teardown
from apf.worker_runtime import ExecutionReceipt

SID = "S-1-5-21-1-2-3-1111"
HEAD = "a" * 40
NOW = datetime(2026, 12, 7, tzinfo=UTC)
LOG = "b" * 64


class FixtureHost:
    def __init__(self, *, crashes=False, path="readme.txt"):
        self.started = []
        self.crashes, self.path = crashes, path

    @contextmanager
    def prepare(self, task, policy, *, worker_sid, head):
        assert worker_sid == SID and head == HEAD and not policy.network_enabled
        yield FixtureLaunch(self, task)


class FixtureLaunch:
    def __init__(self, host, task):
        self.host, self.task = host, task

    def launch_once(self):
        self.host.started.append(self.task.task_id)
        if self.host.crashes:
            raise OSError("fixture stopped after reservation")
        return NativeProcessReport(ExecutionReceipt(
            self.task.task_id, SID, self.task.intent_fingerprint, TaskStatus.SUCCEEDED,
            (self.host.path,), ("fixture",),
        ), "c" * 64)


@pytest.fixture
def ready(tmp_path):
    task = TaskContract(
        uuid4(), TaskKind.ANALYZE, "fixture", "Read-only fixture", ("readme.txt",), (),
        requested_operations=("READ_WORKTREE",), status=TaskStatus.RUNNING,
        lease_token=uuid4(), claimed_by=SID,
    )
    _, attestation = prepare_execution_sandbox(task, worktree_root=tmp_path)
    owner, verifier = Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()
    consent = NativeConsent(uuid4(), HEAD, contract_digest(task), SID, attestation.policy_digest, NOW + timedelta(hours=1))
    path = tmp_path / "ledger.sqlite"
    return path, owner, verifier, task, consent


def dispatch(data, host=None, *, consent=None):
    path, owner, verifier, task, approved = data
    journal = NativeJournal(path, owner=owner.public_key(), verifier=verifier.public_key())
    approved = consent or approved
    signature = owner.sign(signed_bytes("arkaon.native-consent/v1", approved.payload()))
    return journal.dispatch(task, approved, signature, observed_head=HEAD, worktree=path.parent, clock=lambda: NOW, host=host)


def test_missing_host_expired_and_mismatched_policy_do_not_launch(ready):
    with pytest.raises(NativeDenied, match="PROTECTED_HOST_UNAVAILABLE"):
        dispatch(ready)
    host = FixtureHost()
    with pytest.raises(NativeDenied, match="NATIVE_SCOPE_MISMATCH"):
        dispatch(ready, host, consent=replace(ready[-1], expires=NOW))
    with pytest.raises(NativeDenied, match="NATIVE_POLICY_MISMATCH"):
        dispatch(ready, host, consent=replace(ready[-1], policy_digest="0" * 64))
    assert host.started == []
    dispatch(ready, host)
    assert len(host.started) == 1


def test_parallel_reservation_and_independent_result(ready):
    path, owner, verifier, _, consent = ready
    host = FixtureHost()

    def attempt(_):
        try:
            dispatch(ready, host)
            return True
        except NativeDenied as error:
            assert str(error) == "NATIVE_ATTEMPT_ALREADY_CONSUMED"
            return False

    with ThreadPoolExecutor(max_workers=8) as pool:
        assert sum(pool.map(attempt, range(16))) == len(host.started) == 1
    journal = NativeJournal(path, owner=owner.public_key(), verifier=verifier.public_key())
    record = journal.verification_payload(consent.request, LOG)
    payload = signed_bytes("arkaon.native-verified/v1", record)
    with pytest.raises(NativeDenied, match="SIGNATURE_REQUIRED"):
        journal.verify_result(consent.request, LOG, owner.sign(payload))
    assert journal.outbox() == ()
    journal.verify_result(consent.request, LOG, verifier.sign(payload))
    assert len(journal.outbox()) == 1
    with pytest.raises(NativeDenied, match="ALREADY_VERIFIED"):
        journal.verify_result(consent.request, LOG, verifier.sign(payload))


@pytest.mark.parametrize("crashes", [True, False])
def test_unknown_or_out_of_scope_stays_consumed_after_reopen(ready, crashes):
    path, owner, verifier, _, consent = ready
    host = FixtureHost(crashes=crashes, path="unauthorized.txt")
    with pytest.raises(OSError if crashes else NativeDenied):
        dispatch(ready, host)
    journal = NativeJournal(path, owner=owner.public_key(), verifier=verifier.public_key())
    assert journal.pending_recovery() == (str(consent.request),)
    assert journal.outbox() == ()
    with pytest.raises(NativeDenied, match="NATIVE_ATTEMPT_ALREADY_CONSUMED"):
        dispatch(ready, FixtureHost(), consent=replace(consent, request=uuid4()))


def test_hold_persists_blocks_new_work_and_requires_fresh_signed_epoch(ready):
    path, owner, verifier, _, consent = ready
    journal = NativeJournal(path, owner=owner.public_key(), verifier=verifier.public_key())
    assert journal.enter_hold()["epoch"] == 1
    reopened = NativeJournal(path, owner=owner.public_key(), verifier=verifier.public_key())
    host = FixtureHost()
    with pytest.raises(NativeDenied, match="EMERGENCY_HOLD"):
        dispatch(ready, host)
    with pytest.raises(NativeDenied, match="APPROVAL_STALE"):
        reopened.approve_new_work(0)
    assert reopened.approve_new_work(1)["automatically_restarted"] == 0
    with pytest.raises(NativeDenied, match="FRESH_APPROVAL_REQUIRED"):
        dispatch(ready, host)
    assert host.started == []
    dispatch(ready, host, consent=replace(consent, control_epoch=1))
    assert reopened.control_snapshot()["receipts"] == 1


def test_hold_during_reserved_job_withholds_success_and_never_resumes(ready):
    path, owner, verifier, _, consent = ready
    journal = NativeJournal(path, owner=owner.public_key(), verifier=verifier.public_key())

    class HoldingHost(FixtureHost):
        @contextmanager
        def prepare(self, task, policy, *, worker_sid, head):
            class StopsDuringWork(FixtureLaunch):
                def launch_once(self):
                    journal.enter_hold()
                    assert journal.control_state() != (0, False)  # Host Job callback no longer permits work.
                    return super().launch_once()

            yield StopsDuringWork(self, task)

    with pytest.raises(NativeDenied, match="EMERGENCY_HOLD"):
        dispatch(ready, HoldingHost())
    journal.approve_new_work(1)
    with pytest.raises(NativeDenied, match="ALREADY_CONSUMED"):
        dispatch(ready, FixtureHost(), consent=replace(consent, control_epoch=1))
    assert journal.pending_recovery() == (str(consent.request),)
    assert journal.control_snapshot()["running_not_inferred"]


@pytest.mark.skipif(sys.platform != "win32", reason="requires actual Win32 Job APIs")
def test_real_windows_job_parent_and_child_terminate_on_last_handle_close():
    assert verify_job_teardown() == {
        "job_tree_terminated": True, "token_isolation_verified": False,
    }
