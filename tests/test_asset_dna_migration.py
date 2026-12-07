import sqlite3
from contextlib import closing
from uuid import uuid4

import pytest

from apf.asset_dna import AssetCatalog, AssetDNAError, audit_project, fingerprint
from apf.portable_migration import VolumeIdentity, migrate, prepare_migration, snapshot_sqlite
from apf.remote_control import copy_backup, track_serial

PROJECT = "fixture"
HEAD = "a" * 40
TRACKED = frozenset({"src/module.py"})
SRC = VolumeIdentity("test-volume-a", "test-device-a")
DST = VolumeIdentity("test-volume-b", "test-device-b")


def register(catalog, root, name, *, tracked=False, dependencies=(), transferable=True, kind="file"):
    size, digest = fingerprint(root / name)
    return catalog.register(
        project=PROJECT, asset_type=kind, relative_path=name, version="1", commit_sha=HEAD if tracked else None,
        size=size, sha256=digest, actor="fixture", tracked=tracked, transferable=transferable, dependencies=dependencies,
    )


@pytest.fixture
def tree(tmp_path):
    source, target = tmp_path / "source", tmp_path / "target"
    (source / "src").mkdir(parents=True)
    target.mkdir()
    (source / "src/module.py").write_bytes(b"fixture module")
    (source / ".notes").write_bytes(b"untracked hidden document")
    (source / ".env").write_bytes(b"synthetic excluded")
    catalog = AssetCatalog(tmp_path / "assets.sqlite")
    code = register(catalog, source, "src/module.py", tracked=True)
    notes = register(catalog, source, ".notes", dependencies=(code.uuid,))
    return source, target, catalog, code, notes


def test_stable_identity_across_rename_version_and_reopen(tree):
    root, _, catalog, code, _ = tree
    with pytest.raises(AssetDNAError, match="ASSET_ALREADY_REGISTERED"):
        register(catalog, root, "src/module.py", tracked=True)
    (root / "src/module.py").rename(root / "src/renamed.py")
    renamed = catalog.revise(code, relative_path="src/renamed.py", version="2")
    assert (renamed.serial, renamed.uuid, renamed.filename) == (code.serial, code.uuid, "renamed.py")
    reopened = AssetCatalog(catalog.path)
    assert renamed in reopened.active()
    reopened.retire(renamed)
    next_record = register(reopened, root, renamed.relative_path, tracked=True)
    assert next_record.uuid != renamed.uuid and next_record.serial != renamed.serial
    with pytest.raises(AssetDNAError, match="STALE_OR_RETIRED_ASSET"):
        reopened.revise(renamed, version="3")


def test_inventory_checks_hidden_untracked_missing_digest_and_dependencies(tree):
    source, _, catalog, code, notes = tree
    clean = audit_project(source, PROJECT, catalog.active(), tracked_paths=TRACKED)
    assert clean.complete and clean.excluded[0][0] == ".env"
    (source / ".notes").write_bytes(b"changed")
    (source / "unregistered.md").touch()
    catalog.revise(notes, dependencies=(str(uuid4()),))
    audit = audit_project(source, PROJECT, (*catalog.active(), code), tracked_paths=TRACKED | {"missing.py"})
    assert audit.drift == (".notes",) and audit.broken_dependencies == (".notes",)
    assert audit.unmatched == ("unregistered.md",) and audit.missing == ("missing.py",)
    assert audit.duplicate and not audit.complete


def test_resume_preserves_original_excludes_unauthorized_and_verifies_copy(tree):
    source, target, catalog, code, notes = tree
    plan = prepare_migration(source, PROJECT, catalog.active(), source=SRC, target=DST, tracked_paths=TRACKED)

    def probe(path):
        return SRC if path == source else DST

    def interrupt(_):
        raise InterruptedError("fixture disconnected after one committed file")

    assert plan.required_bytes == code.size + notes.size
    with pytest.raises(InterruptedError):
        migrate(plan, source, target, probe=probe, approved_plan_sha256=plan.digest, checkpoint=interrupt)
    witness = fingerprint(target / ".notes")
    result = migrate(plan, source, target, probe=probe, approved_plan_sha256=plan.digest)
    assert result["copied"] == result["resumed"] == 1
    assert result["asset_count"] == 2 and result["runtime_verified"] is False
    assert witness == fingerprint(target / ".notes") == fingerprint(source / ".notes")
    assert (source / ".env").is_file() and not (target / ".env").exists()


def test_changed_volume_plan_and_unapproved_destination_are_refused(tree):
    source, target, catalog, _, _ = tree
    plan = prepare_migration(source, PROJECT, catalog.active(), source=SRC, target=DST, tracked_paths=TRACKED)
    with pytest.raises(AssetDNAError, match="APPROVED_PLAN_MISMATCH"):
        migrate(plan, source, target, probe=lambda _: DST, approved_plan_sha256="0" * 64)
    with pytest.raises(AssetDNAError, match="VOLUME_IDENTITY_CHANGED"):
        migrate(plan, source, target, probe=lambda _: SRC, approved_plan_sha256=plan.digest)
    (target / "unrelated.txt").write_bytes(b"keep")
    with pytest.raises(AssetDNAError, match="DESTINATION_CONFLICT"):
        migrate(plan, source, target, probe=lambda path: SRC if path == source else DST, approved_plan_sha256=plan.digest)
    assert (target / "unrelated.txt").read_bytes() == b"keep"


def test_remote_asset_adapters_use_local_serial_and_approved_backup_plan(tree):
    source, target, catalog, code, _ = tree
    tracked = track_serial(catalog.active(), code.serial, approved_project=PROJECT)
    assert tracked["serial"] == code.serial and tracked["sha256"] == code.sha256 and tracked["sent"] is False
    plan = prepare_migration(source, PROJECT, catalog.active(), source=SRC, target=DST, tracked_paths=TRACKED)

    def probe(path):
        return SRC if path == source else DST

    with pytest.raises(AssetDNAError, match="APPROVED_PLAN_MISMATCH"):
        copy_backup(plan, source, target, probe=probe, locally_approved_plan_sha256="0" * 64)
    assert not list(target.iterdir())
    backup = copy_backup(plan, source, target, probe=probe, locally_approved_plan_sha256=plan.digest)
    assert backup["certificate"]["asset_count"] == 2 and backup["sent"] is False
    assert (source / "src/module.py").read_bytes() == (target / "src/module.py").read_bytes()
    assert not (target / ".env").exists()


def test_sqlite_online_snapshot_requires_distinct_output_and_restores_rows(tree):
    source, target, catalog, _, _ = tree
    live = source / "data.sqlite"
    export = target / "snapshot.sqlite"
    with closing(sqlite3.connect(live)) as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.execute("CREATE TABLE sample (value TEXT)")
        db.execute("INSERT INTO sample VALUES ('committed')")
        db.commit()
        register(catalog, source, "data.sqlite", kind="database")
        with pytest.raises(AssetDNAError, match="CONSISTENT_DATABASE_SNAPSHOT_REQUIRED"):
            prepare_migration(source, PROJECT, catalog.active(), source=SRC, target=DST, tracked_paths=TRACKED)
        snapshot_sqlite(live, export)
        db.execute("INSERT INTO sample VALUES ('later')")
        db.commit()
    with closing(sqlite3.connect(export)) as restored:
        assert restored.execute("SELECT value FROM sample").fetchall() == [("committed",)]
    with pytest.raises(AssetDNAError, match="DESTINATION_CONFLICT"):
        snapshot_sqlite(live, export)
