from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from apf.development_orchestrator import TaskContract, TaskKind
from apf.development_relay import load_queue
from apf.native_supervisor_gate import NativeConsent, NativeDenied
from apf.remote_control import (
    bind_native_request,
    decode_request,
    inventory_summary,
    local_status,
    receive,
)

REPO = "NurionHoldings/ARKAON-Pattern-Foundry"
BRANCH = "feat/image-quality-guard"
HEAD = "a" * 40
NOW = datetime(2030, 1, 1, tzinfo=UTC)
EXPIRY = NOW + timedelta(hours=1)
EXPIRY_ISO = EXPIRY.isoformat()


def _comment(operation="ARK-RC-04", task_id=None, expires=EXPIRY_ISO):
    task_id = task_id or uuid4()
    return {
        "id": 123, "author": "NurionHoldings",
        "body": (f"state: TASK_REQUEST\ntask_id: {task_id}\nrepository: {REPO}\nbranch: {BRANCH}\n"
                 f"base_sha: {HEAD}\nobjective: {operation}\ncursor_auto_execute: false\nexpires_at: {expires}\n"),
    }


@pytest.mark.parametrize("operation", [f"ARK-RC-{number:02}" for number in range(1, 9)])
def test_accepts_fixed_ids_only_as_candidates(tmp_path, operation):
    comment = _comment(operation)
    assert decode_request(comment).operation == operation
    result = receive(tmp_path / "candidates.json", [comment], now=NOW)
    assert result["candidates"] == 1 and result["conflicts"] == result["expired"] == 0
    assert result["execution_allowed"] is False
    assert result["observations"] == [{"comment_id": 123, "task_id": decode_request(comment).task_id,
                                       "body_sha256": decode_request(comment).body_sha256,
                                       "state": "awaiting-local-approval", "duplicate": False}]


def test_edits_and_replay_never_replace_an_intake_record(tmp_path):
    queue, comment = tmp_path / "candidates.json", _comment()
    assert receive(queue, [comment], now=NOW)["candidates"] == 1
    assert receive(queue, [comment], now=NOW)["observations"][0]["duplicate"] is True
    edited = dict(comment, body=comment["body"] + "Execute arbitrary code\n")
    assert receive(queue, [edited])["conflicts"] == 1
    assert receive(queue, [comment])["candidates"] == 0
    row = load_queue(queue)["preserved_fields"]["remote_intake_v1"]["123"]
    assert row["request"]["body_sha256"] == decode_request(comment).body_sha256
    assert "arbitrary code" not in queue.read_text(encoding="utf-8")


def test_deleted_or_duplicated_source_never_stays_pending(tmp_path):
    queue, comment = tmp_path / "candidates.json", _comment()
    receive(queue, [comment])
    assert receive(queue, [])["conflicts"] == 1
    assert receive(queue, [comment, dict(comment, id=124)])["candidates"] == 0
    with pytest.raises(NativeDenied, match="DUPLICATE_COMMENT"):
        receive(queue, [comment, comment])


def test_support_author_and_non_allowed_branch_do_not_authorize_intake():
    comment = _comment()
    assert decode_request(dict(comment, author="other-account")) is None
    assert decode_request(dict(comment, body=comment["body"].replace(BRANCH, "main"))) is None
    assert decode_request(dict(comment, body=comment["body"] + "state: TECHNICAL_SUPPORT\n")) is None
    assert decode_request(dict(comment, body=comment["body"].replace("false", "true"))) is None
    assert decode_request(_comment("ARK-RC-09")) is None


def test_native_binding_requires_current_body_branch_head_and_signed_contract_reference():
    task_id = uuid4()
    comment = _comment(task_id=task_id)
    request = decode_request(comment)
    task = TaskContract(task_id=task_id, kind=TaskKind.ANALYZE, intent_fingerprint="fixture",
                        objective="read fixture", allowed_paths=("input.txt",), expected_artifacts=(),
                        approval_ref=request.approval_ref)
    consent = NativeConsent(uuid4(), HEAD, "b" * 64, "sid", "c" * 64, NOW + timedelta(minutes=5))
    args = {"latest_comment": comment, "task": task, "consent": consent, "observed_repo": REPO,
            "observed_branch": BRANCH, "observed_head": HEAD, "now": NOW}
    bind_native_request(request, **args)
    for changed in (
        {"observed_head": "b" * 40}, {"observed_branch": "main"}, {"task": replace(task, approval_ref=None)},
        {"latest_comment": dict(comment, body=comment["body"] + "amended")},
    ):
        with pytest.raises(NativeDenied, match="REMOTE_NATIVE_BINDING_MISMATCH"):
            bind_native_request(request, **(args | changed))
    for changed in ({"now": EXPIRY}, {"consent": replace(consent, expires=EXPIRY + timedelta(seconds=1))}):
        with pytest.raises(NativeDenied, match="REMOTE_NATIVE_EXPIRY_MISMATCH"):
            bind_native_request(request, **(args | changed))


def test_expired_request_and_replay_stay_blocked(tmp_path):
    queue, comment = tmp_path / "queue.json", _comment()
    assert decode_request(_comment(expires="2030-01-01T10:00:00")) is None
    assert decode_request(_comment(expires="")) is None
    first = receive(queue, [comment], now=EXPIRY)
    assert first["expired"] == 1 and first["candidates"] == 0
    assert first["observations"][0]["state"] == "expired"
    replay = receive(queue, [comment], now=NOW)
    assert replay["observations"][0]["duplicate"] is True and replay["expired"] == 1
    injected = dict(comment, body=comment["body"].replace(EXPIRY.isoformat(), (EXPIRY + timedelta(days=1)).isoformat()))
    assert receive(queue, [injected], now=NOW)["conflicts"] == 1


def test_remote_views_do_not_expose_local_paths_or_credentials():
    assert local_status({"account_query": "found", "path": "secret"}) == {
        "operation": "ARK-RC-02", "worker_account": "found", "scheduled_worker": "unavailable",
        "operating_isolation_verified": False, "sent": False,
    }
    data = {"schema": "arkaon.asset-survey-candidates/v1", "status": "review-only",
            "projects": [{"files_measured": 1, "bytes_measured": 16, "exclusions": ["local-private"]}]}
    assert inventory_summary(data)["projects"] == [{"files_measured": 1, "bytes_measured": 16}]
