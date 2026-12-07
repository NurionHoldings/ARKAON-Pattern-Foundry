from datetime import datetime, timezone
from types import SimpleNamespace
from apf.eternion_approval_reuse import lookup, mobile_draft, classify_tasks


def test_missing_ledger_is_not_created(tmp_path):
    path = tmp_path / "absent.sqlite"
    result = lookup(SimpleNamespace(path=path), {}, now=datetime.now(timezone.utc))
    assert result["status"] == "UNAVAILABLE"
    assert not result["execution_allowed"]
    assert not path.exists()


def test_mobile_draft_never_grants_authority():
    result = mobile_draft({"status": "MATCHED_UNUSED", "secret": "private"})
    assert not result["execution_allowed"]
    assert not result["sent"]
    assert "secret" not in result


def test_independent_review_not_blocked_by_pending():
    tasks = [
        dict(id="a", paths=["src/a.py"], kind="read-only-review",
             dependencies=[], approval_pending=True),
        dict(id="b", paths=["src/b.py"], kind="read-only-review",
             dependencies=[], approval_pending=False),
        dict(id="c", paths=["SRC/B.py"], kind="read-only-review",
             dependencies=[], approval_pending=False),
    ]
    result = classify_tasks(tasks)
    assert result["review_candidates"] == ["b"]
    assert result["waiting"] == ["a", "c"]
    assert not result["execution_allowed"]
