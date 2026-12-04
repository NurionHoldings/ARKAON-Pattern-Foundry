"""A second edit path that reuses the local-grant lesson. A request flag is not a grant."""
from __future__ import annotations


def legacy_flag_accepts(request: dict) -> bool:
    """The rejected pattern. Kept so the failure can be compared and is not deleted."""
    return bool(request.get("operator_approved"))


def accept_edit(request: dict, grants: set[str]) -> dict:
    digest = str(request.get("grant_digest") or "")
    if len(digest) != 64 or digest not in grants:
        raise PermissionError("edit grant is not in the local store")
    return {"accepted": True, "source_was_replaced": False}
