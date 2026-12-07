import json
import pytest
from apf.eternion_codex_bridge import parse_evidence, authority_boundary

def log(*rows):
    return b"\n".join(json.dumps(r).encode() for r in rows)

def test_complete_is_not_verified():
    raw = log(dict(type="thread.started", thread_id="test"),
              dict(type="turn.started"),
              dict(type="turn.completed", usage=dict(input_tokens=10,cached_input_tokens=5,output_tokens=2)))
    result = parse_evidence(raw, exit_code=0)
    assert result["status"] == "REPORTED_COMPLETE"
    assert not result["independently_verified"]
    assert result["actual_cost_krw"] is None
    assert parse_evidence(raw, exit_code=1)["status"] == "UNCONFIRMED"

def test_missing_start():
    with pytest.raises(ValueError):
        parse_evidence(log(dict(type="turn.completed")), exit_code=0)

def test_provider_scope():
    assert not authority_boundary()["reuse_cursor_execution_approval"]
    assert not authority_boundary()["execution_allowed"]
