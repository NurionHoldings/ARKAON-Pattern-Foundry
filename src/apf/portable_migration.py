"""Copy-only portable migration primitives; no drive registration or automatic cutover."""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import stat
from collections.abc import Callable, Mapping
from contextlib import closing
from dataclasses import asdict, dataclass
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile

from .asset_dna import (
    AssetDNAError,
    AssetIdentity,
    audit_project,
    exclusion,
    fingerprint,
    portable_key,
    reparse_or_symlink,
)


@dataclass(frozen=True)
class VolumeIdentity:
    volume_guid: str
    device_id: str


@dataclass(frozen=True)
class MigrationPlan:
    project: str
    source: VolumeIdentity
    target: VolumeIdentity
    asset_rows: tuple[AssetIdentity, ...]

    @property
    def digest(self) -> str:
        return sha256(json.dumps(asdict(self), sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    @property
    def required_bytes(self) -> int:
        return sum(row.size for row in self.asset_rows)


VolumeProbe = Callable[[Path], VolumeIdentity]


def _root(path: Path) -> Path:
    full = path.absolute()
    if ".." in full.parts or any(reparse_or_symlink(entry.lstat()) for entry in (full, *full.parents)):
        raise AssetDNAError("MIGRATION_ROOT_REPARSE")
    if not full.is_dir():
        raise AssetDNAError("MIGRATION_ROOT_REQUIRED")
    return full


def _safe_path(root: Path, relative: str, *, create_parents: bool = False) -> Path:
    portable_key(relative)
    if exclusion(relative):
        raise AssetDNAError("MIGRATION_EXCLUDED_PATH")
    parts = relative.split("/")
    current = root
    for part in parts[:-1]:
        current /= part
        if create_parents:
            current.mkdir(exist_ok=True)
        info = current.lstat()
        if reparse_or_symlink(info) or not stat.S_ISDIR(info.st_mode):
            raise AssetDNAError("MIGRATION_SYMLINK_OR_NON_DIRECTORY")
    path = current / parts[-1]
    try:
        info = path.lstat()
    except FileNotFoundError:
        return path
    if reparse_or_symlink(info) or not stat.S_ISREG(info.st_mode):
        raise AssetDNAError("MIGRATION_SYMLINK_OR_NON_FILE")
    return path


def prepare_migration(
    source_path: Path, project: str, records: tuple[AssetIdentity, ...], *,
    source: VolumeIdentity, target: VolumeIdentity, tracked_paths: frozenset[str],
    exclusions: Mapping[str, str] | None = None,
) -> MigrationPlan:
    if (
        any(not entry.volume_guid or not entry.device_id for entry in (source, target))
        or source.volume_guid == target.volume_guid or source.device_id == target.device_id
    ):
        raise AssetDNAError("INVALID_VOLUME_PAIR")
    audit = audit_project(_root(source_path), project, records, tracked_paths=tracked_paths, exclusions=exclusions)
    if not audit.complete:
        raise AssetDNAError("INVENTORY_MUST_RECONCILE")
    selected = tuple(sorted(
        (row for row in records if row.project.casefold() == project.casefold() and row.transferable),
        key=lambda row: row.relative_path,
    ))
    if not selected:
        raise AssetDNAError("NO_APPROVED_ASSETS")
    for row in selected:
        path = _safe_path(source_path, row.relative_path)
        with path.open("rb") as stream:
            sqlite_header = stream.read(16) == b"SQLite format 3\x00"
        database_path = path.suffix.casefold() in {".sqlite", ".sqlite3", ".db", ".mdb", ".accdb", ".duckdb"}
        if (database_path or sqlite_header or row.asset_type == "database") and not (
            row.asset_type == "sqlite_snapshot" and sqlite_header
        ):
            raise AssetDNAError("CONSISTENT_DATABASE_SNAPSHOT_REQUIRED")
    return MigrationPlan(project, source, target, selected)


def _copy_verified(
    src: Path, dst: Path, row: AssetIdentity, staging: Path, verify_identity: Callable[[], None],
) -> None:
    staged = None
    try:
        with src.open("rb") as reader, NamedTemporaryFile(
            dir=staging, prefix=".arkaon-partial-", suffix=".tmp", delete=False,
        ) as writer:
            staged = Path(writer.name)
            shutil.copyfileobj(reader, writer)
            writer.flush()
            os.fsync(writer.fileno())
        if fingerprint(staged) != (row.size, row.sha256):
            raise AssetDNAError("SOURCE_OR_COPY_HASH_MISMATCH")
        verify_identity()
        # Publish only verified files, atomically, without replacing anything at the target.
        os.link(staged, dst)
    finally:
        if staged is not None:
            verify_identity()
            staged.unlink(missing_ok=True)


def migrate(
    plan: MigrationPlan, source_path: Path, target_path: Path, *, probe: VolumeProbe,
    approved_plan_sha256: str,
    checkpoint: Callable[[str], None] | None = None,
) -> dict:
    """Revalidate both volume identities on every file. Destinations require hard-link support."""
    source, target = _root(source_path), _root(target_path)
    if plan.digest != approved_plan_sha256:
        raise AssetDNAError("APPROVED_PLAN_MISMATCH")
    if target.parent == target or source == target or source in target.parents or target in source.parents:
        raise AssetDNAError("OVERLAPPING_ROOTS")
    staging = target.parent / f".arkaon-stage-{plan.digest}"
    if source == staging or source in staging.parents or staging in source.parents:
        raise AssetDNAError("OVERLAPPING_ROOTS")
    desired = {}
    for row in plan.asset_rows:
        key = portable_key(row.relative_path)
        if key in desired or not row.transferable or row.project.casefold() != plan.project.casefold():
            raise AssetDNAError("INVALID_TRANSFER_MANIFEST")
        desired[key] = row
    if not desired:
        raise AssetDNAError("NO_APPROVED_ASSETS")

    def check_volumes() -> None:
        if (_root(source), _root(target)) != (source, target) or (probe(source), probe(target)) != (plan.source, plan.target):
            raise AssetDNAError("VOLUME_IDENTITY_CHANGED")

    def check_target(*, complete: bool = False) -> None:
        audit = audit_project(target, plan.project, plan.asset_rows, tracked_paths=frozenset(
            row.relative_path for row in plan.asset_rows if row.tracked
        ))
        if any((audit.unmatched, audit.drift, audit.duplicate, audit.errors, audit.excluded)):
            raise AssetDNAError("DESTINATION_CONFLICT")
        if complete and audit.missing:
            raise AssetDNAError("DESTINATION_VERIFICATION_FAILED")

    check_volumes()
    check_target()
    existing = sum(row.size for row in plan.asset_rows if (target / row.relative_path).is_file())
    if shutil.disk_usage(target).free < plan.required_bytes - existing:
        raise AssetDNAError("INSUFFICIENT_CAPACITY")
    staging.mkdir(exist_ok=True)
    _root(staging)

    def check_staging() -> None:
        check_volumes()
        if probe(_root(staging)) != plan.target:
            raise AssetDNAError("VOLUME_IDENTITY_CHANGED")

    check_staging()
    copied, reused = 0, 0
    for row in plan.asset_rows:
        check_volumes()
        src = _safe_path(source, row.relative_path)
        dst = _safe_path(target, row.relative_path, create_parents=True)
        if fingerprint(src) != (row.size, row.sha256):
            raise AssetDNAError("SOURCE_OR_COPY_HASH_MISMATCH")
        if dst.exists():
            if fingerprint(dst) != (row.size, row.sha256):
                raise AssetDNAError("DESTINATION_CONFLICT")
            reused += 1
        else:
            _copy_verified(src, dst, row, staging, check_staging)
            copied += 1
        if checkpoint is not None:
            checkpoint(row.relative_path)
    check_volumes()
    check_target(complete=True)
    return {
        "kind": "verified-copy-only", "plan_sha256": plan.digest, "asset_count": len(plan.asset_rows),
        "bytes": plan.required_bytes, "copied": copied, "resumed": reused,
        "cutover_performed": False, "runtime_verified": False,
    }


def snapshot_sqlite(source: Path, target: Path) -> None:
    """Use SQLite's backup API to materialize an integrity-checked, non-overwriting snapshot."""
    src = _safe_path(_root(source.parent), source.name)
    dst = _safe_path(_root(target.parent), target.name)
    if dst.exists():
        raise AssetDNAError("DESTINATION_CONFLICT")
    temporary = None
    try:
        with NamedTemporaryFile(dir=dst.parent, prefix=".arkaon-db-", suffix=".tmp", delete=False) as handle:
            temporary = Path(handle.name)
        with closing(sqlite3.connect(f"{src.as_uri()}?mode=ro", uri=True)) as original, closing(
            sqlite3.connect(temporary)
        ) as backup:
            original.backup(backup)
            if backup.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise AssetDNAError("DATABASE_INTEGRITY_FAILED")
        os.link(temporary, dst)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
