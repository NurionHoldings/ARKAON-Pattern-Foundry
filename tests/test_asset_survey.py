import json
import os
import subprocess
from hashlib import sha256

import pytest

from apf.asset_dna import AssetCatalog, AssetDNAError, fingerprint
from apf.asset_survey import survey_manifest


def _git(root, *args):
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)


def test_survey_reconciles_approved_tree_and_leaves_catalog_unchanged(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    _git(root, "init")
    (root / "tracked.txt").write_bytes(b"content")
    (root / "missing.txt").write_bytes(b"missing")
    _git(root, "add", "tracked.txt", "missing.txt")
    (root / "missing.txt").unlink()
    (root / ".hidden.txt").write_bytes(b"content")
    (root / ".env").write_bytes(b"must not hash")
    (root / "private-notes").write_bytes(b"not approved")
    (root / "requirements.txt").write_bytes(b"pytest>=8\nexample @ https://user:secret@example.com/p\n")
    snapshot = tmp_path / "snapshot.sqlite"
    AssetCatalog(snapshot)
    original = snapshot.read_bytes()
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({
        "schema": "arkaon.asset-survey-roots/v1", "immutable_catalog_snapshot": str(snapshot),
        "projects": [{"project": "test", "root": str(root), "exclusions": {"private-notes": "personal"}}],
    }))
    output = tmp_path / "new.json"
    result = survey_manifest(manifest, output)["projects"][0]
    assert result["files_measured"] == 3
    assert result["git_tracked"] == 1
    assert result["git_untracked"] == 2
    assert result["registered_serials_found"] == 0
    assert result["ledger_snapshot_supplied"]
    assert result["missing"] == ("missing.txt",)
    assert result["duplicate_content_groups"] == [[".hidden.txt", "tracked.txt"]]
    assert {row["sha256"] for row in result["new_or_unreconciled_candidates"]} >= {sha256(b"content").hexdigest()}
    assert {path for path, _ in result["exclusions"]} >= {".git", ".env", "private-notes"}
    assert result["external_references"]
    assert "secret@example" not in output.read_text(encoding="utf-8")
    assert snapshot.read_bytes() == original
    with pytest.raises(FileExistsError):
        survey_manifest(manifest, output)


def test_survey_without_ledger_does_not_infer_zero_registrations(tmp_path):
    root = tmp_path / "approved"
    root.mkdir()
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({
        "schema": "arkaon.asset-survey-roots/v1",
        "projects": [{"project": "test", "root": str(root), "git_root": False}],
    }))
    with pytest.raises(AssetDNAError, match="OUTSIDE_PROJECT_ROOT"):
        survey_manifest(manifest, root / "inventory.json")
    result = survey_manifest(manifest, tmp_path / "output.json")["projects"][0]
    assert result["registered_serials_found"] is None
    assert not result["ledger_snapshot_supplied"]


def test_strict_survey_refuses_linked_asset_without_publishing(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    outside = tmp_path / "private.txt"
    outside.write_bytes(b"must not hash")
    os.link(outside, root / "linked.txt")
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({
        "schema": "arkaon.asset-survey-roots/v1", "strict_tree": True,
        "projects": [{"project": "test", "root": str(root), "git_root": False}],
    }))
    with pytest.raises(AssetDNAError, match="INVENTORY_HARDLINK_ENTRY"):
        survey_manifest(manifest, tmp_path / "output.json")
    assert not (tmp_path / "output.json").exists()


def test_strict_survey_refuses_output_path_traversal(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    manifest = tmp_path / "manifest.json"
    manifest.write_text(json.dumps({
        "schema": "arkaon.asset-survey-roots/v1", "strict_tree": True,
        "projects": [{"project": "test", "root": str(root), "git_root": False}],
    }))
    with pytest.raises(AssetDNAError, match="INVENTORY_OUTPUT_REPARSE"):
        survey_manifest(manifest, root / ".." / "output.json")
    assert not (tmp_path / "output.json").exists()


def test_fingerprint_rejects_replaced_entry_before_hashing(tmp_path):
    observed, replacement = tmp_path / "observed", tmp_path / "replacement"
    observed.write_text("original")
    replacement.write_text("replacement")
    with pytest.raises(AssetDNAError, match="INVENTORY_FILE_IDENTITY_CHANGED"):
        fingerprint(replacement, expected_entry=observed.lstat())


def test_logical_project_uses_same_candidate_reference_and_no_extra_bytes(tmp_path):
    root = tmp_path / "foundry"
    scripts = root / "scripts"
    scripts.mkdir(parents=True)
    (scripts / "broker.py").write_bytes(b"candidate")
    manifest = tmp_path / "view.json"
    manifest.write_text(json.dumps({
        "schema": "arkaon.asset-survey-roots/v1", "strict_tree": True,
        "projects": [{"project": "Foundry", "root": str(root), "git_root": False}],
        "logical_candidate_views": [{"project": "Supervisor", "source_project": "Foundry", "prefixes": ["scripts"]}],
    }))
    report = survey_manifest(manifest, tmp_path / "candidate.json")
    assert report["measured_transfer_payload_bytes"] == 9
    assert report["logical_candidate_views"] == [{
        "project": "Supervisor", "source_project": "Foundry", "allocated_new_asset_ids": 0,
        "added_transfer_bytes": 0, "candidate_refs": [{"project": "Foundry", "relative_path": "scripts/broker.py"}],
    }]
