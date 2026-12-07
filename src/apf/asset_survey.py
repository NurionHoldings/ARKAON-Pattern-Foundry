"""Read-only inventory of explicitly approved project roots."""
from __future__ import annotations

import json
import re
import sqlite3
import subprocess
import tomllib
from collections import defaultdict
from contextlib import closing
from pathlib import Path

from .asset_dna import AssetDNAError, AssetIdentity, audit_project, portable_key, reparse_or_symlink

SUMMARY_PROJECTS = {
    "NurionHoldings/ARKAON-Pattern-Foundry": "Pattern Foundry",
    "NurionHoldings/ARKAON-Document-Studio": "Document Studio",
    "NurionHoldings/ARKAON-Promotion-Engine": "Promotion Engine",
}


def _git_index(root: Path) -> tuple[frozenset[str], dict[str, str]]:
    def run(*args):
        return subprocess.run(
            ["git", "-C", str(root), *args], check=True, capture_output=True, timeout=30,
        ).stdout

    top = Path(run("rev-parse", "--show-toplevel").decode("utf-8").strip()).resolve()
    if top != root:
        raise AssetDNAError("APPROVED_ROOT_IS_NOT_GIT_TOP_LEVEL")
    tracked, excluded = set(), {}
    for row in run("ls-files", "--stage", "-z").decode("utf-8", "surrogateescape").split("\0"):
        if not row:
            continue
        prefix, path = row.split("\t", 1)
        mode = prefix.split()[0]
        if mode == "160000":
            excluded[path] = "external Git submodule; approve its root separately"
        else:
            tracked.add(path)
    return frozenset(tracked), excluded


def load_catalog_snapshot(path: Path) -> tuple[AssetIdentity, ...]:
    if not path.is_absolute() or any(reparse_or_symlink(item.lstat()) for item in (path, *path.parents)):
        raise AssetDNAError("ABSOLUTE_NON_REPARSE_SNAPSHOT_REQUIRED")
    path = path.resolve(strict=True)
    before = path.stat()
    if not path.is_file() or before.st_nlink != 1:
        raise AssetDNAError("SINGLE_LINK_CATALOG_REQUIRED")
    if any(Path(f"{path}{suffix}").exists() for suffix in ("-wal", "-shm", "-journal")):
        raise AssetDNAError("CLOSED_CATALOG_SNAPSHOT_REQUIRED")
    # Caller supplies a separate approved, fully closed snapshot, never the active ledger.
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)) as db:
        rows = []
        if db.execute("PRAGMA quick_check(1)").fetchone() != ("ok",):
            raise AssetDNAError("CATALOG_INTEGRITY_CHECK_FAILED")
        for (payload,) in db.execute("SELECT payload FROM asset_dna WHERE live_path IS NOT NULL"):
            record = json.loads(payload)
            record["dependencies"], record["evidence"] = tuple(record["dependencies"]), tuple(record["evidence"])
            rows.append(AssetIdentity(**record))
    after = path.stat()
    if (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns) != (
        after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns,
    ):
        raise AssetDNAError("CATALOG_CHANGED_DURING_READ")
    return tuple(rows)


def _declared_dependencies(root: Path, seen: set[str]) -> tuple[dict, list[str], list[str]]:
    declared, external, errors = {}, [], []
    for name in ("pyproject.toml", "package.json", "requirements.txt"):
        if name not in seen:
            continue
        try:
            with (root / name).open("rb") as stream:
                body = stream.read(1024 * 1024 + 1)
            if len(body) > 1024 * 1024:
                raise ValueError("manifest too large")
            text = body.decode("utf-8")
            if name == "pyproject.toml":
                project = tomllib.loads(text).get("project", {})
                declared[name] = sorted(
                    project.get("dependencies", [])
                    + [item for group in project.get("optional-dependencies", {}).values() for item in group],
                )
            elif name == "package.json":
                package = json.loads(text)
                declared[name] = sorted(
                    f"{dependency}={constraint}"
                    for kind in ("dependencies", "devDependencies", "optionalDependencies", "peerDependencies")
                    for dependency, constraint in package.get(kind, {}).items()
                )
            else:
                declared[name] = sorted(
                    line.strip() for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")
                )
            # Never include authenticated URLs or secret-bearing manifest text in the report.
            safe = []
            for entry in declared[name]:
                if re.search(r"://|(?:^|[\s=@])(?:file:|link:|\.\.?[/\\]|[A-Za-z]:[/\\])|^-[rc]\b", entry):
                    external.append(f"{name}: external or local-path reference")
                    safe.append("[reference withheld; inspect privately]")
                elif re.fullmatch(r"[a-zA-Z0-9_@/.,;: +<>=!*'\"~\[\]()-]{1,256}", entry):
                    safe.append(entry)
                else:
                    safe.append("[non-simple declaration withheld]")
            declared[name] = sorted(set(safe))
        except (OSError, ValueError, TypeError, AttributeError):
            errors.append(name)
    return declared, sorted(set(external)), errors


def survey_project(
    root: Path, project: str, *, git_root: bool, exclusions: dict[str, str],
    records: tuple[AssetIdentity, ...] | None = None,
    strict_tree: bool = False,
) -> dict:
    root = root.absolute()
    if any(reparse_or_symlink(path.lstat()) for path in (root, *root.parents)):
        raise AssetDNAError("INVENTORY_ROOT_REPARSE")
    root = root.resolve(strict=True)
    tracked, external = _git_index(root) if git_root else (frozenset(), {})
    observed = {}

    def capture(path, size, digest, indexed):
        observed[path] = (size, digest, indexed)

    audit = audit_project(
        root, project, records or (), tracked_paths=tracked,
        exclusions=exclusions | external, observe_file=capture, strict_tree=strict_tree,
    )
    saved = {portable_key(row.relative_path) for row in records or () if row.project.casefold() == project.casefold()}
    buckets = defaultdict(list)
    candidates = []
    registered = 0
    for name, (size, digest, indexed) in sorted(observed.items()):
        buckets[(size, digest)].append(name)
        if portable_key(name) in saved:
            registered += 1
        else:
            candidates.append({"relative_path": name, "bytes": size, "sha256": digest, "git_tracked": indexed,
                               "approval": "candidate-only"})
    dependencies, references, dependency_errors = _declared_dependencies(root, set(observed))
    tracked_count = sum(indexed for _, _, indexed in observed.values())
    return {
        "project": project, "files_measured": len(observed), "bytes_measured": sum(x[0] for x in observed.values()),
        "git_tracked": tracked_count if git_root else None,
        "git_untracked": len(observed) - tracked_count if git_root else None,
        "registered_serials_found": registered if records is not None else None,
        "new_or_unreconciled_candidates": candidates, "missing": audit.missing,
        "id_or_path_collisions": audit.duplicate, "hash_or_index_drift": audit.drift,
        "unresolved_asset_dependencies": audit.broken_dependencies,
        "duplicate_content_groups": sorted(group for group in buckets.values() if len(group) > 1),
        "manifest_dependencies": dependencies, "manifest_read_errors": dependency_errors,
        "external_references": references + sorted(path for path, why in audit.excluded if (
            "submodule" in why or "reparse point" in why
        )),
        "exclusions": audit.excluded, "read_errors": audit.errors,
        "ledger_snapshot_supplied": records is not None, "operating_ledger_changed": False,
    }


def survey_manifest(manifest: Path, output: Path) -> dict:
    """Run only for the roots provided in an operator-reviewed manifest."""
    spec = json.loads(manifest.read_text(encoding="utf-8-sig"))
    if spec.get("schema") != "arkaon.asset-survey-roots/v1" or not spec.get("projects"):
        raise AssetDNAError("APPROVED_ROOT_MANIFEST_REQUIRED")
    roots = [(item, Path(item["root"])) for item in spec["projects"]]
    if any(not root.is_absolute() or ".." in root.parts for _, root in roots):
        raise AssetDNAError("ABSOLUTE_APPROVED_ROOT_REQUIRED")
    strict_tree = spec.get("strict_tree", False)
    if type(strict_tree) is not bool:
        raise AssetDNAError("INVALID_TREE_POLICY")
    if strict_tree and any(reparse_or_symlink(item.lstat()) for _, root in roots for item in (root, *root.parents)):
        raise AssetDNAError("INVENTORY_ROOT_REPARSE")
    canonical = [root.resolve(strict=True) for _, root in roots]
    if len({item["project"].casefold() for item, _ in roots}) != len(roots) or any(
        left.is_relative_to(right) or right.is_relative_to(left)
        for i, left in enumerate(canonical) for right in canonical[i + 1:]
    ):
        raise AssetDNAError("OVERLAPPING_INVENTORY_ROOTS_OR_PROJECTS")
    if strict_tree and (
        not output.is_absolute() or ".." in output.parts
        or any(reparse_or_symlink(item.lstat()) for item in (output, *output.parents)
               if item.exists() or item.is_symlink())
    ):
        raise AssetDNAError("INVENTORY_OUTPUT_REPARSE")
    output = output.resolve()
    if any(root.resolve(strict=True) == output or root.resolve(strict=True) in output.parents for _, root in roots):
        raise AssetDNAError("RESULT_MUST_BE_OUTSIDE_PROJECT_ROOT")
    snapshot = spec.get("immutable_catalog_snapshot")
    records = load_catalog_snapshot(Path(snapshot)) if snapshot else None
    projects = [survey_project(root, item["project"], git_root=item.get("git_root", True),
                               exclusions=item.get("exclusions", {}), records=records, strict_tree=strict_tree)
                for item, root in roots]
    by_name = {item["project"]: item for item in projects}
    views = []
    seen = {name.casefold() for name in by_name}
    for view in spec.get("logical_candidate_views", []):
        project, source = view["project"], view["source_project"]
        if project.casefold() in seen or source not in by_name or not view["prefixes"]:
            raise AssetDNAError("INVALID_LOGICAL_VIEW")
        seen.add(project.casefold())
        prefixes = tuple(portable_key(path) + "/" for path in view["prefixes"])
        refs = [{"project": source, "relative_path": row["relative_path"]}
                for row in by_name[source]["new_or_unreconciled_candidates"]
                if portable_key(row["relative_path"]).startswith(prefixes)]
        views.append({"project": project, "source_project": source, "candidate_refs": refs,
                      "allocated_new_asset_ids": 0, "added_transfer_bytes": 0})

    content = defaultdict(list)
    for project in projects:
        for row in project["new_or_unreconciled_candidates"]:
            content[(row["bytes"], row["sha256"])].append((project["project"], row["relative_path"]))
    result = {
        "schema": "arkaon.asset-survey-candidates/v1", "status": "review-only",
        "projects": projects, "logical_candidate_views": views,
        "measured_transfer_payload_bytes": sum(item["bytes_measured"] for item in projects),
        "cross_project_candidate_duplicates": sorted(
            group for group in content.values() if len({name for name, _ in group}) > 1
        ),
    }
    encoded = json.dumps(result, indent=2)
    with output.open("x", encoding="utf-8") as handle:
        handle.write(encoded)
    return result
