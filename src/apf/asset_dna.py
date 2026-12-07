"""Portable file identity sidecar. The existing asset promotion ledger is unchanged."""
from __future__ import annotations

import json
import os
import re
import sqlite3
import stat
from collections.abc import Callable, Iterator, Mapping
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass, replace
from hashlib import file_digest
from pathlib import Path, PureWindowsPath
from uuid import UUID, uuid4

from .asset_registry import AssetRecord


class AssetDNAError(ValueError):
    pass


def portable_key(value: str) -> str:
    parts = value.split("/")
    if any(
        part in {"", ".", ".."} or part.endswith((".", " "))
        or re.search(r'[\\:<>"|?*\x00-\x1f]', part) or PureWindowsPath(part).is_reserved()
        for part in parts
    ):
        raise AssetDNAError("NON_PORTABLE_PATH")
    return value.casefold()


def exclusion(path: str) -> str | None:
    parts = portable_key(path).split("/")
    if any(
        part in {".ssh", ".aws", "secrets", "credentials", "approvals", "protected", "private", "customer-data"}
        or part.startswith((".env", "owner-approval", "pilot-execution-ledger", "native-attempt"))
        or part.endswith((".key", ".pem", ".pfx", ".p12"))
        for part in parts
    ):
        return "protected / not transferable"
    if any(part in {".git", "__pycache__", ".pytest_cache", ".ruff_cache", "node_modules", ".venv"} for part in parts):
        return "repository metadata or reproducible environment"
    if parts[-1].endswith((".tmp", "-wal", "-shm", "-journal")) or parts[-1] in {"thumbs.db", ".ds_store"}:
        return "temporary file or live database sidecar"
    return None


def reparse_or_symlink(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & 0x400)


def _survey_private_path(path: str) -> str | None:
    parts = portable_key(path).split("/")
    if any(
        name in {".netrc", "_netrc", ".npmrc", ".pypirc", "tokens", "personal", "personal-data", "id_rsa", "id_ed25519"}
        or re.match(r"(?:auth|credentials?|tokens?|secrets?|passwords?|private[-_]keys?)(?:\.[^.]+)?$", name)
        or name.endswith((".kdbx", ".ppk"))
        for name in parts
    ):
        return "credential or personal material; excluded before reading"
    return None


def fingerprint(path: Path, *, expected_entry: os.stat_result | None = None) -> tuple[int, str]:
    with path.open("rb") as stream:
        before = os.fstat(stream.fileno())
        if expected_entry is not None and (
            (before.st_dev, before.st_ino) != (expected_entry.st_dev, expected_entry.st_ino)
            or before.st_nlink != 1
        ):
            raise AssetDNAError("INVENTORY_FILE_IDENTITY_CHANGED")
        digest = file_digest(stream, "sha256").hexdigest()
        after = os.fstat(stream.fileno())
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise AssetDNAError("FILE_CHANGED_DURING_AUDIT")
    return after.st_size, digest


@dataclass(frozen=True)
class AssetIdentity:
    uuid: str
    serial: str
    project: str
    asset_type: str
    relative_path: str
    version: str
    commit_sha: str | None
    size: int
    sha256: str
    dependencies: tuple[str, ...]
    actor: str
    evidence: tuple[str, ...]
    backup_ref: str | None
    transferable: bool
    tracked: bool
    existing_asset_id: str | None = None

    @property
    def filename(self) -> str:
        return self.relative_path.rsplit("/", 1)[-1]


class AssetCatalog:
    def __init__(self, path: Path):
        self.path = path
        with self._transaction() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS asset_dna (uuid TEXT PRIMARY KEY, serial TEXT NOT NULL UNIQUE, "
                "project TEXT NOT NULL, live_path TEXT, payload TEXT NOT NULL, UNIQUE(project,live_path))"
            )

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(self.path, isolation_level=None)) as db:
            db.execute("PRAGMA synchronous=FULL")
            db.execute("BEGIN IMMEDIATE")
            with db:
                yield db

    @staticmethod
    def _path(record: AssetIdentity) -> str:
        key = portable_key(record.relative_path)
        if (
            not all((record.project, record.asset_type, record.version, record.actor))
            or type(record.size) is not int or record.size < 0
            or type(record.tracked) is not bool or type(record.transferable) is not bool
            or not re.fullmatch(r"[a-f0-9]{64}", record.sha256)
            or (record.commit_sha is not None and not re.fullmatch(r"[a-f0-9]{40}", record.commit_sha))
            or (record.tracked and not record.commit_sha)
            or (record.transferable and exclusion(record.relative_path))
        ):
            raise AssetDNAError("INVALID_ASSET_METADATA")
        for dependency in record.dependencies:
            UUID(dependency)
        return key

    def register(
        self, *, project: str, asset_type: str, relative_path: str, version: str,
        commit_sha: str | None, size: int, sha256: str, actor: str,
        tracked: bool, transferable: bool = False, dependencies: tuple[str, ...] = (),
        evidence: tuple[str, ...] = (), backup_ref: str | None = None, existing: AssetRecord | None = None,
    ) -> AssetIdentity:
        identity = uuid4()
        record = AssetIdentity(
            str(identity), f"ARKAON-{identity.hex.upper()}", project, asset_type,
            relative_path, version, commit_sha, size, sha256, dependencies, actor,
            evidence, backup_ref, transferable, tracked, existing.asset_id if existing else None,
        )
        try:
            with self._transaction() as db:
                db.execute(
                    "INSERT INTO asset_dna VALUES(?,?,?,?,?)",
                    (record.uuid, record.serial, project.casefold(), self._path(record), json.dumps(asdict(record))),
                )
        except sqlite3.IntegrityError as error:
            raise AssetDNAError("ASSET_ALREADY_REGISTERED") from error
        return record

    def revise(self, record: AssetIdentity, **changes) -> AssetIdentity:
        if {"uuid", "serial", "project", "existing_asset_id"} & changes.keys():
            raise AssetDNAError("PERMANENT_IDENTITY")
        revised = replace(record, **changes)
        try:
            with self._transaction() as db:
                count = db.execute(
                    "UPDATE asset_dna SET live_path=?,payload=? WHERE uuid=? AND live_path IS NOT NULL AND payload=?",
                    (self._path(revised), json.dumps(asdict(revised)), record.uuid, json.dumps(asdict(record))),
                ).rowcount
                if count != 1:
                    raise AssetDNAError("STALE_OR_RETIRED_ASSET")
        except sqlite3.IntegrityError as error:
            raise AssetDNAError("ASSET_ALREADY_REGISTERED") from error
        return revised

    def retire(self, record: AssetIdentity) -> None:
        with self._transaction() as db:
            count = db.execute(
                "UPDATE asset_dna SET live_path=NULL WHERE uuid=? AND live_path IS NOT NULL AND payload=?",
                (record.uuid, json.dumps(asdict(record))),
            ).rowcount
            if count != 1:
                raise AssetDNAError("STALE_OR_RETIRED_ASSET")

    def active(self) -> tuple[AssetIdentity, ...]:
        with self._transaction() as db:
            records = []
            for (payload,) in db.execute("SELECT payload FROM asset_dna WHERE live_path IS NOT NULL ORDER BY uuid"):
                item = json.loads(payload)
                item["dependencies"], item["evidence"] = tuple(item["dependencies"]), tuple(item["evidence"])
                records.append(AssetIdentity(**item))
            return tuple(records)


@dataclass(frozen=True)
class AssetAudit:
    unmatched: tuple[str, ...]
    missing: tuple[str, ...]
    duplicate: tuple[str, ...]
    drift: tuple[str, ...]
    broken_dependencies: tuple[str, ...]
    excluded: tuple[tuple[str, str], ...]
    errors: tuple[str, ...]

    @property
    def complete(self) -> bool:
        return not any((self.unmatched, self.missing, self.duplicate, self.drift, self.broken_dependencies, self.errors))


def audit_project(
    root: Path, project: str, records: tuple[AssetIdentity, ...], *,
    tracked_paths: frozenset[str], exclusions: Mapping[str, str] | None = None,
    observe_file: Callable[[str, int, str, bool], None] | None = None,
    strict_tree: bool = False,
) -> AssetAudit:
    """Scan hidden and untracked files too. Supply git index paths separately from filesystem inventory."""
    excluded, errors, seen = {}, set(), {}
    duplicate, drift, unmatched, broken = set(), set(), set(), set()
    expected = {}
    ids, serials = set(), set()
    for row in records:
        if row.uuid in ids or row.serial in serials:
            duplicate.add(row.serial)
        ids.add(row.uuid)
        serials.add(row.serial)
        if row.project.casefold() == project.casefold():
            key = portable_key(row.relative_path)
            if key in expected:
                duplicate.add(row.relative_path)
            expected[key] = row
    custom = {portable_key(path): reason for path, reason in (exclusions or {}).items() if reason}
    tracked = {portable_key(path) for path in tracked_paths}

    def scan(directory: Path, prefix: str = "") -> None:
        try:
            with os.scandir(directory) as entries:
                listing = list(entries)
        except OSError:
            if strict_tree:
                raise
            errors.add(prefix or ".")
            return
        for entry in listing:
            relative = f"{prefix}/{entry.name}" if prefix else entry.name
            try:
                key = portable_key(relative)
                reason = exclusion(relative) or custom.get(key) or (_survey_private_path(relative) if strict_tree else None)
                if reason:
                    excluded[relative] = reason
                    continue
                path = Path(entry.path)
                # Windows DirEntry.stat does not populate st_nlink.
                info = path.lstat() if strict_tree else entry.stat(follow_symlinks=False)
                if reparse_or_symlink(info) or not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)):
                    if strict_tree:
                        raise AssetDNAError("INVENTORY_UNSAFE_TREE_ENTRY")
                    excluded[relative] = "link, reparse point or non-regular file"
                    continue
                if strict_tree:
                    if not path.resolve(strict=True).is_relative_to(root):
                        raise AssetDNAError("INVENTORY_PATH_ESCAPED_ROOT")
                    if stat.S_ISREG(info.st_mode) and info.st_nlink != 1:
                        raise AssetDNAError("INVENTORY_HARDLINK_ENTRY")
                if stat.S_ISDIR(info.st_mode):
                    scan(path, relative)
                    continue
                if key in seen:
                    duplicate.add(relative)
                seen[key] = relative
                item = expected.get(key)
                observed = (
                    fingerprint(path, expected_entry=info if strict_tree else None)
                    if item is not None or observe_file is not None else None
                )
                if observed is not None and observe_file is not None:
                    observe_file(relative, observed[0], observed[1], key in tracked)
                if item is None:
                    unmatched.add(relative)
                elif (
                    observed != (item.size, item.sha256)
                    or item.tracked != (key in tracked) or relative != item.relative_path
                ):
                    drift.add(relative)
            except (OSError, AssetDNAError):
                if strict_tree:
                    raise
                errors.add(relative)

    root = root.absolute()
    if any(reparse_or_symlink(path.lstat()) for path in (root, *root.parents)):
        raise AssetDNAError("INVENTORY_ROOT_REPARSE")
    scan(root)
    for row in expected.values():
        if any(dependency not in ids or dependency == row.uuid for dependency in row.dependencies):
            broken.add(row.relative_path)
    missing = {expected[key].relative_path for key in expected.keys() - seen.keys()}
    # A missing tracked file must not disappear simply because it has no asset entry yet.
    missing.update(
        path for path in tracked_paths
        if portable_key(path) not in seen and not omission(path, custom)
        and not (strict_tree and _survey_private_path(path))
    )
    for path in tracked_paths:
        if portable_key(path) not in seen and (omission(path, custom) or (strict_tree and _survey_private_path(path))):
            excluded.setdefault(path, "tracked file under a documented exclusion")
    return AssetAudit(
        tuple(sorted(unmatched)), tuple(sorted(missing)), tuple(sorted(duplicate)), tuple(sorted(drift)),
        tuple(sorted(broken)), tuple(sorted(excluded.items())), tuple(sorted(errors)),
    )


def omission(path: str, custom: Mapping[str, str]) -> bool:
    parts = path.split("/")
    return any(exclusion(prefix) or custom.get(portable_key(prefix))
               for prefix in ("/".join(parts[:index]) for index in range(1, len(parts) + 1)))
