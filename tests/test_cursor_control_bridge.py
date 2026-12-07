import ast
import subprocess
from datetime import timedelta
from hashlib import sha256

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from apf import cursor_control_bridge as bridge
from apf.native_supervisor_gate import NativeJournal
from apf.supervisor_activation import MODELS, POOL, ActivationDenied, result_payload
from tests import test_supervisor_activation as activation


NOW = activation.NOW
EXPIRES = (NOW + timedelta(minutes=10)).isoformat()
PATH = "src/apf/example.py"


def git(repo, *args):
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout.strip()


def comment(base, identifier=7, dedup="handoff"):
    return {
        "id": identifier, "issue_url": bridge.ISSUE_URL,
        "body": (f"state: TASK_REQUEST\ntask_id: BRIDGE-V1\nrepository: {bridge.REPOSITORY}\n"
                 f"branch: {bridge.BRANCH}\nreference_sha: {base}\ncursor_auto_execute: false\n"
                 f"deduplication_key: bridge:{dedup}\nbudget_limit: 0\n"
                 "objective: this untrusted comment line must not enter the manifest"),
    }


def handoff(base, **kwargs):
    return bridge.prepare_handoff(bridge.receive_candidate(comment(base)), **{
        "paths": (PATH,), "local_objective": "Synthetic edit of a fixed fixture.",
        "now": NOW, "expires_at": EXPIRES, **kwargs,
    })


@pytest.fixture
def tree(tmp_path):
    repo = tmp_path / "source"
    repo.mkdir()
    git(repo, "init", "-b", bridge.BRANCH)
    git(repo, "config", "user.name", "Synthetic Bridge")
    git(repo, "config", "user.email", "fixture@example.invalid")
    git(repo, "config", "core.autocrlf", "false")
    git(repo, "remote", "add", "origin", f"https://github.com/{bridge.REPOSITORY}.git")
    (repo / PATH).parent.mkdir(parents=True)
    (repo / PATH).write_bytes(b"VALUE = 1\n")
    (repo / "unapproved.txt").write_bytes(b"control\n")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "Fixed base")
    return repo, git(repo, "rev-parse", "HEAD")


def change(tree, extra=False, chmod=False, content=b"VALUE = 2\n"):
    repo, _ = tree
    (repo / PATH).write_bytes(content)
    git(repo, "add", PATH)
    if extra:
        (repo / "unapproved.txt").write_text("wrong", encoding="utf-8")
        git(repo, "add", "unapproved.txt")
    if chmod:
        git(repo, "update-index", "--chmod=+x", PATH)
    git(repo, "commit", "-m", "Synthetic candidate")
    return git(repo, "rev-parse", "HEAD")


def test_candidate_dedup_never_transfers_comment_text_or_approval():
    base = "a" * 40
    source = comment(base)
    existing = bridge.receive_candidate(source)
    altered = bridge.receive_candidate({**source, "id": 8, "body": source["body"] + "\nchanged"})
    assert altered.task_id == existing.task_id
    assert altered.body_sha256 != existing.body_sha256
    plan = handoff(base)
    assert b"untrusted" not in plan.manifest
    assert plan.task.approval_ref is None
    with pytest.raises(bridge.BridgeDenied):
        bridge.receive_candidate({**source, "body": source["body"] + f"\nbase_sha: {base}"})
    for edit in (
        {"body": source["body"].replace("execute: false", "execute: true")},
        {"issue_url": source["issue_url"].replace("/191", "/190")},
    ):
        with pytest.raises(bridge.BridgeDenied):
            bridge.receive_candidate({**source, **edit})


@pytest.mark.parametrize("kwargs", [
    {"paths": ("src/apf/../secret.py",)}, {"paths": (PATH, PATH.upper())},
    {"paths": ("src/apf/credentials.py",)}, {"paths": ("src/apf/aux.py",)},
    {"profile": "shell"}, {"expires_at": NOW.isoformat()},
])
def test_rejects_unsafe_scope(kwargs):
    with pytest.raises(ValueError):
        handoff("a" * 40, **kwargs)


def test_fixture_uses_pinned_blobs_not_dirty_files_and_preserves_original(tree):
    repo, base = tree
    (repo / PATH).write_bytes(b"dirty worktree ignored\n")
    with bridge.isolated_fixture(repo, handoff(base), now=NOW) as root:
        assert (root / PATH).read_bytes() == b"VALUE = 1\n"
        assert not (root / ".git").exists() and not (root / "unapproved.txt").exists()
        (root / PATH).write_bytes(b"synthetic write\n")
    assert (repo / PATH).read_bytes() == b"dirty worktree ignored\n"
    git(repo, "branch", "-m", "wrong-branch")
    with pytest.raises(bridge.BridgeDenied, match="IDENTITY_CHANGED"):
        with bridge.isolated_fixture(repo, handoff(base), now=NOW):
            pytest.fail("stale identity was accepted")


@pytest.mark.parametrize("extra,mode", [(True, False), (False, True)])
def test_independent_diff_rejects_outside_file_or_mode_change(tree, extra, mode):
    repo, base = tree
    with pytest.raises(bridge.BridgeDenied, match="DIFF_OUTSIDE_APPROVAL"):
        bridge.inspect_changes(repo, handoff(base), change(tree, extra, mode))


def test_budget_does_not_infer_cost_from_login_or_stale_evidence():
    head = "a" * 40
    params = dict(approval_mode="allowlist", on_demand_enabled=False, usage_confirmed=True,
                  cursor_remaining_percent=50, other_remaining_percent=50, observed_at=NOW.isoformat(),
                  now=NOW, files_match_head=True, head_sha=head, expected_sha=head,
                  selected_model=MODELS[0], plan_kind="legacy", observed_pool=POOL)
    unavailable = bridge.assess_cost(provider_zero_cap_confirmed=False, **params)
    assert not unavailable["included_path"] and unavailable["actual_cost_krw"] is None
    valid_fixture = bridge.assess_cost(provider_zero_cap_confirmed=True, **params)
    assert valid_fixture["included_path"] and not valid_fixture["execution_allowed"]
    params["observed_at"] = (NOW - timedelta(days=1)).isoformat()
    assert not bridge.assess_cost(provider_zero_cap_confirmed=True, **params)["included_path"]


@pytest.fixture
def owner():
    fixture = activation.OwnerActivationTests()
    fixture.setUp()
    try:
        yield fixture
    finally:
        fixture.doCleanups()


def consume(owner, plan):
    scope = bridge.prepare_owner_scope(plan, model=MODELS[0], pid=4242,
                                       started_at=activation.STARTED, nonce="b" * 64)
    observed = {key: scope[key] for key in ("repository", "branch", "model", "fast", "paths", "intent_digest", "budget")}
    observed.update(operation="RUN_INCLUDED_CYCLE", worktree_clean=True)
    task = sha256(plan.manifest).hexdigest()

    def claim():
        return owner.journal.consume_before_launch(task, head=scope["head"], pid=4242,
                                                   started_at=activation.STARTED, now=NOW,
                                                   observed_scope=observed, require_process_receipt=True)

    with pytest.raises(ActivationDenied, match="no signed owner approval"):
        claim()
    owner.scope = scope
    owner.journal.approve(scope, owner.assertion(), now=NOW)
    assert claim() == 1
    with pytest.raises(ActivationDenied):
        claim()


def test_full_synthetic_round_trip_and_rework_with_existing_journals(tree, owner, tmp_path):
    repo, base = tree
    plan = handoff(base)
    control = NativeJournal(tmp_path / "native-fixture.sqlite", owner=Ed25519PrivateKey.generate().public_key(),
                            verifier=owner.verifier_key.public_key())
    assert bridge.prepare_review(owner.journal, repo, plan, control=control.control_state())["state"] == "AWAITING_LOCAL_APPROVAL"
    consume(owner, plan)
    assert bridge.prepare_review(owner.open_journal(), repo, plan, control=control.control_state())["state"] == "RECOVERY_REQUIRED"
    control.enter_hold()
    epoch, _ = control.control_state()
    held = bridge.prepare_review(owner.journal, repo, plan, control=control.control_state())
    assert held["state"] == "EMERGENCY_HOLD"
    control.approve_new_work(epoch)
    assert bridge.prepare_review(owner.journal, repo, plan, control=control.control_state())["state"] == "RECOVERY_REQUIRED"
    owner.journal.record_process_receipt(1, {"status": "exited", "exit_code": 0, "spawned": True, "elapsed_ms": 3})
    can_verify = bridge.prepare_review(owner.journal, repo, plan, control=control.control_state())
    assert can_verify["state"] == "AWAITING_INDEPENDENT_VERIFICATION"
    with bridge.isolated_fixture(repo, plan, now=NOW) as root:
        target = root / PATH
        assignment, = ast.parse(target.read_bytes()).body
        assert isinstance(assignment, ast.Assign) and assignment.targets[0].id == "VALUE"
        target.write_bytes(b"VALUE = 2\n")  # Synthetic adapter, not an actual Cursor process.
        assert (repo / PATH).read_bytes() == b"VALUE = 1\n"
        result = change(tree, content=target.read_bytes())
    assert bridge.inspect_changes(repo, plan, result)["files"][0]["sha256"] == sha256(b"VALUE = 2\n").hexdigest()
    request = bridge.receive_candidate(comment(result, identifier=8, dedup="repair"))
    repair = dict(control=control.control_state(), now=NOW, expires_at=EXPIRES, local_objective="Fixed correction.")
    with pytest.raises(bridge.BridgeDenied, match="REWORK_REQUIRES_VERIFIED_BASE"):
        bridge.prepare_rework(owner.journal, repo, plan, request, **repair)
    proof_args = dict(control=control.control_state(), test_exit=0, test_log_sha256=sha256(b"fake fixture test").hexdigest(),
                      provider_event_sha256=sha256(b"fake provider event").hexdigest(), additional_cost_krw=0,
                      started_at=NOW.isoformat(), ended_at=(NOW + timedelta(seconds=1)).isoformat())
    with pytest.raises(bridge.BridgeDenied, match="EVIDENCE_INCOMPLETE"):
        bridge.verification_draft(owner.journal, repo, plan, result, **{**proof_args, "test_exit": 1})
    proof = bridge.verification_draft(owner.journal, repo, plan, result, **proof_args)
    with pytest.raises(ActivationDenied, match="signature"):
        owner.journal.record_verified_result(1, evidence=proof, signature=b"invalid")
    owner.journal.record_verified_result(1, evidence=proof, signature=owner.verifier_key.sign(result_payload(proof)))
    report = bridge.prepare_review(owner.open_journal(), repo, plan, control=control.control_state())
    assert report["state"] == "VERIFIED_REVIEW_DRAFT" and report["sent"] == 0
    assert report["asset_dna_candidates"][0]["permanent_id"] is None
    assert report["attempt"]["run_id"] == can_verify["attempt"]["run_id"]
    assert owner.journal.verified_agent_outbox()[0]["comment_id"] is None
    new = bridge.prepare_rework(owner.journal, repo, plan, request, **repair)
    assert new.task.task_id != plan.task.task_id and new.candidate.base_sha == result
    assert bridge.prepare_review(owner.journal, repo, new, control=control.control_state())["state"] == "AWAITING_LOCAL_APPROVAL"
    with pytest.raises(bridge.BridgeDenied, match="REWORK_REQUIRES_NEW_REQUEST"):
        bridge.prepare_rework(owner.journal, repo, new, request, **repair)


@pytest.mark.parametrize("status,expected", [
    ("cancelled", "STOPPED"), ("cleanup-unverified", "RECOVERY_REQUIRED"),
    ("timeout", "ATTEMPT_FAILED"), ("exit-error", "ATTEMPT_FAILED"),
])
def test_restart_states_never_replay(status, expected):
    assert bridge.progress(control=(0, False), attempt={"receipt_status": status, "verified": False}) == expected


def test_result_must_have_exact_pinned_parent(tree):
    repo, base = tree
    result = change(tree)
    with pytest.raises(bridge.BridgeDenied, match="RESULT_NOT_DIRECT_CHILD"):
        bridge.inspect_changes(repo, handoff(result), base)
