from hashlib import sha256
from types import SimpleNamespace
from uuid import uuid4

import pytest

from apf.native_supervisor_gate import NativeDenied
from apf.native_windows_container import wait_for_worker, worker_exit_reason
from scripts import native_windows_host as host
from scripts.native_windows_host import _production, _verified_output, _verify_input


def test_source_entry_point_cannot_dispatch():
    with pytest.raises(NativeDenied, match="PROTECTED_INSTALLATION_REQUIRED"):
        _production("dispatch")


def test_fixed_input_is_bound_to_signature_and_workspace_is_fresh(tmp_path):
    digest = sha256(b"approved fixture").hexdigest()
    payload = tmp_path / "input.txt"
    payload.write_bytes(b"approved fixture")
    _verify_input(tmp_path, digest)
    (tmp_path / "result.txt").write_text(digest)
    with pytest.raises(NativeDenied, match="NOT_FRESH"):
        _verify_input(tmp_path, digest)
    payload.write_bytes(b"replacement")
    with pytest.raises(NativeDenied, match="SIGNED_CONTRACT"):
        _verify_input(tmp_path, digest)
    assert _verified_output(tmp_path, digest) == sha256(digest.encode()).hexdigest()


def test_incorrect_worker_output_is_never_certified(tmp_path):
    (tmp_path / "result.txt").write_text("0" * 64)
    with pytest.raises(NativeDenied, match="WORKER_OUTPUT_MISMATCH"):
        _verified_output(tmp_path, sha256(b"approved fixture").hexdigest())


def test_native_winsock_exit_phases_cannot_be_confused():
    assert worker_exit_reason((1 << 16) | 10107) == "WSASTARTUP_RETURN_10107"
    assert worker_exit_reason((2 << 16) | 10013) == "SOCKET_WSALASTERROR_10013"
    assert worker_exit_reason((3 << 16) | 107) == "CONNECT_WSALASTERROR_107"
    assert worker_exit_reason(30107) == "WORKER_UNVERIFIED_30107"


def test_local_stop_interrupts_job_wait_in_next_poll():
    checks = iter((False, True))
    waits = []

    def wait(milliseconds):
        waits.append(milliseconds)
        return 258

    with pytest.raises(NativeDenied, match="LOCAL_STOP_REQUESTED"):
        wait_for_worker(wait, lambda: next(checks))
    assert waits == [250]


@pytest.mark.parametrize(("exit_code", "control", "pending", "passed"), [
    ((3 << 16) | 10013, True, False, True),
    ((3 << 16) | 10013, False, False, False),
    ((3 << 16) | 10013, True, True, False),
    ((1 << 16) | 10107, True, False, False),
    ((1 << 16) | 10013, True, False, False),
    ((2 << 16) | 10013, True, False, False),
    ((4 << 16) | 10060, True, False, False),
    ((3 << 16) | 10061, True, False, False),
    (0, True, False, False),
    (0, True, True, False),
])
def test_network_probe_needs_a_real_denial_and_a_working_control(exit_code, control, pending, passed):
    evidence = host._isolation_result(exit_code, control_accepted=control, protected_pending=pending)
    assert evidence["network_policy_passed"] is passed
    assert evidence["protected_exit"] == exit_code


@pytest.mark.parametrize("network_passed", [True, False])
def test_protected_work_reuses_scope_but_never_turns_a_probe_failure_into_success(tmp_path, monkeypatch, network_passed):
    calls = []
    digest = sha256(b"approved input").hexdigest()
    token, profile = object(), object()
    sid = "worker"
    worker = tmp_path / "sandbox-worker.exe"
    probe = tmp_path / "isolation-probe.exe"
    sentinel = tmp_path / "deny.probe"

    def stop_requested():
        return False

    def network(boundary, path, work, bound_profile, **kwargs):
        assert boundary is api
        assert (path, work, bound_profile) == (probe, tmp_path, profile)
        assert kwargs["worker_token"] is token and kwargs["expected_sid"] == sid
        assert kwargs["stop_requested"] is stop_requested
        calls.append("probe")
        return {"network_policy_passed": network_passed, "protected_result": "WSASTARTUP_RETURN_10107"}

    def run_fixed(path, work, deny_target, bound_profile, **kwargs):
        assert (path, work, deny_target, bound_profile) == (worker, tmp_path, sentinel, profile)
        assert kwargs["worker_token"] is token and kwargs["expected_sid"] == sid
        assert kwargs["stop_requested"] is stop_requested
        calls.append("work")
        (work / "result.txt").write_bytes(digest.encode("ascii"))

    monkeypatch.setattr(host, "_verify_loopback_isolation", network)
    api = SimpleNamespace(run_fixed=run_fixed)
    task = SimpleNamespace(task_id=uuid4(), intent_fingerprint=digest)
    launch = host._Prepared(api, worker, probe, tmp_path, sentinel, task, profile, token, sid, stop_requested)
    if not network_passed:
        with pytest.raises(NativeDenied, match="NETWORK_ISOLATION_UNVERIFIED_WSASTARTUP_RETURN_10107"):
            launch.launch_once()
        assert calls == ["probe"]
        return
    result = launch.launch_once()
    assert calls == ["probe", "work"]
    assert result.receipt.checks[-2:] == ("LOOPBACK_ACCESS_DENIED", "OFFLINE_FIXED_HASH")
    assert result.output_sha256 == sha256(digest.encode("ascii")).hexdigest()
