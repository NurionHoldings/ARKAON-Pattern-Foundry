"""RC-10: local, read-only view of operator-selected snapshots, with no transport."""
from __future__ import annotations

from datetime import UTC, datetime

from .asset_survey import SUMMARY_PROJECTS
from .development_relay import ALLOWED_BRANCHES

KNOWN_STATUS = {"pending", "in-progress", "blocked", "failed", "passed", "partial", "unknown"}
KNOWN_REASON = {"NATIVE_EMERGENCY_HOLD", "WSASTARTUP_RETURN_10107", "LOCAL_APPROVAL_REQUIRED",
                "INSTALLATION_NOT_VERIFIED", "DEPENDENCY_NOT_VERIFIED"}


def _count(value: object) -> int | None:
    return value if type(value) is int and value >= 0 else None


def _current_candidate(item: dict, head: object, now: datetime) -> bool:
    request = item.get("request", {})
    if not isinstance(head, str) or request.get("base_sha") != head:
        return False
    try:
        expires = datetime.fromisoformat(request["expires_at"])
        return expires.utcoffset() is not None and expires > now
    except (ValueError, KeyError, TypeError):
        return False


def management_snapshot(*, candidates: dict, inventory: dict, projects: dict, native: dict | None = None,
                        now: datetime | None = None) -> dict:
    """Keep unknown evidence unknown; never infer running work from a reserved attempt."""
    now = datetime.now(UTC) if now is None else now
    if now.utcoffset() is None:
        raise ValueError("AWARE_EVIDENCE_TIME_REQUIRED")
    pending = candidates.get("preserved_fields", {}).get("remote_intake_v1", {})
    measured = (
        {row["project"]: row for row in inventory.get("projects", [])}
        if inventory.get("schema") == "arkaon.asset-survey-candidates/v1" and inventory.get("status") == "review-only"
        else {}
    )
    rows = []
    for repo in sorted(ALLOWED_BRANCHES):
        state = projects.get(repo, {})
        assets = measured.get(SUMMARY_PROJECTS.get(repo), {})
        awaiting = [item for item in pending.values() if item.get("state") == "awaiting-local-approval"
                    and item.get("request", {}).get("repository") == repo]
        current = sum(_current_candidate(item, state.get("head"), now) for item in awaiting)
        rows.append({
            "repository": repo,
            "development": state.get("development") if state.get("development") in KNOWN_STATUS else "unknown",
            "blocking_reason": state.get("blocking_reason") if state.get("blocking_reason") in KNOWN_REASON else None,
            "awaiting_local_approval": current, "historical_or_unconfirmed_candidates": len(awaiting) - current,
            "running": None, "running_reason": "no-attested-live-process-snapshot",
            "tests_passed": _count(state.get("tests_passed")), "tests_failed": _count(state.get("tests_failed")),
            "asset_count": _count(assets.get("files_measured")), "asset_bytes": _count(assets.get("bytes_measured")),
            "reported_paid_krw": _count(state.get("actual_paid_krw")),
        })
    control = None if native is None else {
        "halted": native.get("halted") if type(native.get("halted")) is bool else None,
        "unresolved": _count(native.get("unresolved")), "verified": _count(native.get("verified")),
    }
    return {"operation": "ARK-RC-10", "source": "local-snapshots", "projects": rows, "native": control,
            "execution_allowed": False, "sent": False}
