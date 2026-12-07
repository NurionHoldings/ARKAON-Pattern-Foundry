import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest

from apf import cli_readiness_probe, cursor_control_bridge as bridge, development_executor
from apf.native_windows_job_probe import exercise_job_control
from apf.supervisor_activation import MODELS, ActivationDenied, result_payload
from tests import test_cursor_control_bridge as prior
from tests.test_cursor_control_bridge import owner as owner, tree as tree


@pytest.mark.parametrize("reason", ["cancelled", "timeout", "exited"])
@pytest.mark.skipif(sys.platform != "win32", reason="requires actual Windows Job Objects")
def test_real_windows_job_supervises_only_a_fixed_benign_process_tree(reason):
    evidence = exercise_job_control(reason)
    parent, child = evidence["processes"]
    assert parent["pid"] != child["pid"] and parent["created_filetime"] <= child["created_filetime"]
    assert evidence["status"] == reason
    assert evidence["exit_codes"][1] != 259
    assert evidence["job_tree_terminated"] and not evidence["token_isolation_verified"]
    assert not evidence["agent_called"]
    if reason == "exited":
        assert evidence["exit_codes"][0] == 0
    if reason == "timeout":
        assert evidence["elapsed_ms"] >= 150


def test_invocation_preview_checks_manifest_and_does_not_run_cursor(tree, monkeypatch, tmp_path):
    repo, base = tree
    plan = prior.handoff(base)
    paths = (tmp_path / "node.exe", tmp_path / "index.js")
    for path in paths:
        path.write_text(path.name, encoding="utf-8")
    monkeypatch.setattr(cli_readiness_probe, "_installed_bundle", lambda: paths)
    with bridge.isolated_fixture(repo, plan, now=prior.NOW) as workspace:
        draft = bridge.prepare_invocation(plan, workspace, model=MODELS[0], now=prior.NOW)
        assert draft.argv[:2] == tuple(str(path) for path in paths)
        assert draft.argv[2:5] == ("--print", "--sandbox", "enabled")
        assert draft.timeout_seconds == 600 and not draft.execution_allowed
        assert dict(draft.bundle_sha256)["node.exe"] == sha256(b"node.exe").hexdigest()
        assert draft.manifest_sha256 == sha256(plan.manifest).hexdigest()
        with pytest.raises(bridge.BridgeDenied, match="EXPIRED"):
            bridge.prepare_invocation(plan, workspace, model=MODELS[0], now=prior.NOW + timedelta(hours=1))
        (workspace / ".asv-local-task.json").write_bytes(plan.manifest + b"\n")
        with pytest.raises(bridge.BridgeDenied, match="MANIFEST_BYTES_CHANGED"):
            bridge.prepare_invocation(plan, workspace, model=MODELS[0], now=prior.NOW)


def test_protected_dispatch_has_no_operational_host(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("live Cursor was reached")

    monkeypatch.setattr(development_executor, "_run_cursor_process", forbidden)
    with pytest.raises(development_executor.DispatchBlocked, match="protected Windows launch host"):
        development_executor.dispatch_local_task("TEST-ROUND13")


def test_single_development_fixture_and_signed_delivery_preview(tree, owner):
    repo, base = tree
    plan = prior.handoff(base)
    control = (0, False)
    with pytest.raises(bridge.BridgeDenied, match="INDEPENDENT_APPROVAL_REQUIRED"):
        bridge.prepare_delivery_draft(owner.journal, repo, plan, control=control)
    prior.consume(owner, plan)
    with bridge.isolated_fixture(repo, plan, now=prior.NOW) as workspace:
        target = workspace / prior.PATH
        target.write_bytes(b"VALUE = 2\n")  # Replaces the Agent for the synthetic workflow.
        result = prior.change(tree, content=target.read_bytes())
    with TemporaryDirectory() as test_directory:
        # A distinct verifier runs a fixed AST check on the frozen Git blob, not candidate code.
        candidate = Path(test_directory) / "candidate.py"
        candidate_bytes = bridge._git(repo, "show", f"{result}:{prior.PATH}")
        candidate.write_bytes(candidate_bytes)
        checked = subprocess.run(
            [sys.executable, "-I", "-S", "-c",
             ("import ast,pathlib,sys; parsed=ast.parse(pathlib.Path(sys.argv[1]).read_bytes());"
              "assert ast.literal_eval(parsed.body[0].value)==2; print('fixed AST check passed')"),
             str(candidate)], cwd=test_directory, capture_output=True, check=True, timeout=10,
        )
    owner.journal.record_process_receipt(1, {"status": "exited", "exit_code": 0, "spawned": True, "elapsed_ms": 3})
    proof = bridge.verification_draft(
        owner.journal, repo, plan, result, control=control, test_exit=checked.returncode,
        test_log_sha256=sha256(checked.stdout).hexdigest(),
        provider_event_sha256=sha256(b"synthetic provider receipt").hexdigest(), additional_cost_krw=0,
        started_at=prior.NOW.isoformat(), ended_at=(prior.NOW + timedelta(seconds=2)).isoformat(),
        unresolved=("LPAC_NETWORK_UNPROVEN",),
    )
    signature = owner.verifier_key.sign(result_payload(proof))
    with pytest.raises(ActivationDenied, match="verifier signature"):
        owner.journal.record_verified_result(1, evidence={**proof, "unresolved": []}, signature=signature)
    owner.journal.record_verified_result(1, evidence=proof, signature=signature)

    before = owner.path.read_bytes()
    draft = bridge.prepare_delivery_draft(owner.open_journal(), repo, plan, control=control)
    assert draft == bridge.prepare_delivery_draft(owner.open_journal(), repo, plan, control=control)
    assert owner.path.read_bytes() == before and not draft["automatic_delivery_allowed"] and draft["sent"] == 0
    payload = draft["payload"]
    assert payload["result_sha"] == result and payload["unresolved"] == ["LPAC_NETWORK_UNPROVEN"]
    (changed,) = payload["changed_files"]
    assert changed["sha256"] == sha256(candidate_bytes).hexdigest()
    assert payload["test"]["sha256"] == sha256(checked.stdout).hexdigest()
    assert "candidate.py" not in json.dumps(payload)

    key = payload["delivery_key"]
    with ThreadPoolExecutor(2) as pool:
        # Simulate two local dispatchers, but never construct any transport.
        assert sorted(pool.map(lambda _: owner.open_journal().claim_agent_delivery(1, key), range(2))) == [False, True]
    with pytest.raises(ActivationDenied, match="key"):
        owner.journal.claim_agent_delivery(1, "wrong-key")
    repeated = bridge.prepare_delivery_draft(owner.open_journal(), repo, plan, control=control)
    assert repeated["state"] == "AWAITING_RECONCILIATION" and repeated["sent"] == 0
    assert repeated["payload_sha256"] == draft["payload_sha256"]
    owner.journal.confirm_agent_delivery(1, key, 191)  # Synthetic transport acknowledgement only.
    confirmed = bridge.prepare_delivery_draft(owner.open_journal(), repo, plan, control=control)
    assert confirmed["state"] == "CONFIRMED" and confirmed["sent"] == 0
    assert confirmed["payload_sha256"] == draft["payload_sha256"]
