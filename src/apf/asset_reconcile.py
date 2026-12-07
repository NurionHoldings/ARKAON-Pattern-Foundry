"""Reconcile a closed Asset DNA catalog against an unchanged candidate snapshot."""
from __future__ import annotations

import re
from collections import Counter

from .asset_dna import AssetDNAError, AssetIdentity, portable_key


def reconcile(survey: dict, records: tuple[AssetIdentity, ...]) -> dict:
    if survey.get("schema") != "arkaon.asset-survey-candidates/v1" or survey.get("status") != "review-only":
        raise AssetDNAError("REVIEW_ONLY_CANDIDATES_REQUIRED")
    indexes, omitted = {}, {}
    for row in survey["projects"]:
        project = row["project"].casefold()
        if project in indexes or row.get("ledger_snapshot_supplied") or row.get("read_errors"):
            raise AssetDNAError("COMPLETE_UNRECONCILED_SURVEY_REQUIRED")
        observed = row["new_or_unreconciled_candidates"]
        keys = [portable_key(item["relative_path"]) for item in observed]
        if len(set(keys)) != len(keys) or len(keys) != row["files_measured"]:
            raise AssetDNAError("SURVEY_PATH_COLLISION_OR_COUNT_MISMATCH")
        if any(not re.fullmatch(r"[a-f0-9]{64}", item["sha256"]) for item in observed):
            raise AssetDNAError("SURVEY_DIGEST_INVALID")
        indexes[project] = dict(zip(keys, observed, strict=True))
        omitted[project] = {portable_key(path) for path, _ in row["exclusions"]}

    identities = Counter(record.uuid for record in records)
    serials = Counter(record.serial for record in records)
    paths = Counter((record.project.casefold(), portable_key(record.relative_path)) for record in records)
    matches, unmeasured = [], []
    for record in records:
        project, path = record.project.casefold(), portable_key(record.relative_path)
        expected = {"project": record.project, "path": record.relative_path,
                    "permanent_uuid": record.uuid, "permanent_serial": record.serial}
        ancestors = ("/".join(path.split("/")[:n + 1]) for n in range(path.count("/") + 1))
        if project not in indexes or any(prefix in omitted[project] for prefix in ancestors):
            unmeasured.append(expected)
            continue
        candidate = indexes[project].get(path)
        duplicates = identities[record.uuid] != 1 or serials[record.serial] != 1 or paths[(project, path)] != 1
        dependency_issues = sorted(dep for dep in set(record.dependencies)
                                   if dep == record.uuid or identities[dep] != 1)
        if candidate is None:
            status = "missing"
        elif record.sha256 != candidate["sha256"] or record.size != candidate["bytes"]:
            status = "changed"
        else:
            status = "unchanged"
        matches.append(expected | {"state": status, "duplicate_identity": duplicates,
                                   "dependency_issues": dependency_issues})

    return {
        "schema": "arkaon.asset-reconciliation/v1", "status": "review-only",
        "summary": dict(Counter(row["state"] for row in matches)),
        "matched_catalog_paths": matches, "catalog_paths_not_measured": unmeasured,
        "unreconciled_candidates": [
            {"project": project, "relative_path": item["relative_path"]}
            for project, observed in indexes.items() for key, item in observed.items() if not paths[(project, key)]
        ],
        "duplicate_catalog_uuids": sorted(value for value, n in identities.items() if n > 1),
        "duplicate_catalog_serials": sorted(value for value, n in serials.items() if n > 1),
        "logical_views_not_reallocated": len(survey.get("logical_candidate_views", [])),
        "operating_ledger_changed": False,
    }
