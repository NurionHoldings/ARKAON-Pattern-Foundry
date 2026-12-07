from dataclasses import replace
from datetime import UTC, datetime
from uuid import uuid4

from apf.asset_dna import AssetCatalog
from apf.asset_reconcile import reconcile
from apf.asset_survey import load_catalog_snapshot
from apf.local_management import management_snapshot

REPO = "NurionHoldings/ARKAON-Pattern-Foundry"


def _survey():
    return {
        "schema": "arkaon.asset-survey-candidates/v1", "status": "review-only",
        "projects": [{"project": "Pattern Foundry", "files_measured": 2, "bytes_measured": 4,
                      "new_or_unreconciled_candidates": [
                          {"relative_path": "one.txt", "bytes": 2, "sha256": "a" * 64},
                          {"relative_path": "new.txt", "bytes": 2, "sha256": "b" * 64},
                      ], "exclusions": [["private", "excluded"]]}],
        "logical_candidate_views": [{"project": "Supervisor"}],
    }


def test_closed_catalog_compares_bytes_dependencies_and_exclusions_without_writes(tmp_path):
    p = tmp_path / "catalog.sqlite"
    catalog = AssetCatalog(p)

    def row(path, deps=()):
        return catalog.register(project="Pattern Foundry", asset_type="document", relative_path=path,
                                version="1", commit_sha=None, size=1, sha256="d" * 64,
                                actor="test", tracked=False, dependencies=deps)

    changed = row("one.txt", (str(uuid4()),))
    missing = row("missing.txt")
    row("private/excluded.txt")
    before = p.read_bytes()
    result = reconcile(_survey(), load_catalog_snapshot(p))
    assert p.read_bytes() == before
    assert result["summary"] == {"changed": 1, "missing": 1}
    assert {row["permanent_serial"] for row in result["matched_catalog_paths"]} == {changed.serial, missing.serial}
    assert result["logical_views_not_reallocated"] == 1
    assert len(result["catalog_paths_not_measured"]) == 1
    assert result["unreconciled_candidates"][0]["relative_path"] == "new.txt"
    rows = (changed, replace(missing, serial=changed.serial))
    assert reconcile(_survey(), rows)["duplicate_catalog_serials"] == [changed.serial]


def test_rc10_shows_counts_without_inferring_running_or_leaking_unknown_values():
    head = "a" * 40
    result = management_snapshot(
        candidates={"preserved_fields": {"remote_intake_v1": {"42": {
            "state": "awaiting-local-approval", "request": {"repository": REPO, "secret": "secret-value",
                                                         "base_sha": head, "expires_at": "2026-12-09T01:00:00+00:00"},
        }, "43": {
            "state": "awaiting-local-approval", "request": {"repository": REPO,
                                                         "base_sha": "b" * 40, "expires_at": "2026-12-09T01:00:00+00:00"},
        }}}},
        inventory=_survey(), native={"halted": True, "unresolved": 1},
        projects={
            REPO: {"head": head, "development": "blocked", "blocking_reason": "WSASTARTUP_RETURN_10107",
                   "tests_passed": 134, "tests_failed": 1, "actual_paid_krw": 0},
            "NurionHoldings/topgunkorea": {"development": "passed"},
        },
        now=datetime(2026, 12, 8, tzinfo=UTC),
    )
    row = next(row for row in result["projects"] if row["repository"] == REPO)
    assert row["awaiting_local_approval"] == 1 and row["running"] is None
    assert row["historical_or_unconfirmed_candidates"] == 1
    assert row["asset_count"] == 2 and row["reported_paid_krw"] == 0
    assert result["native"]["unresolved"] == 1 and not result["execution_allowed"] and not result["sent"]
    assert "secret-value" not in repr(result)
    assert len(result["projects"]) == 3 and "topgunkorea" not in repr(result)
