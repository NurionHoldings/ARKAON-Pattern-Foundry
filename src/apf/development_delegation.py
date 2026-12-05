"""Local standing delegation. A GitHub comment cannot create or widen this policy."""
from __future__ import annotations

import json
from pathlib import Path

ALLOWED = {
    "NurionHoldings/ARKAON-Pattern-Foundry": frozenset({"feat/image-quality-guard"}),
    "NurionHoldings/ARKAON-Document-Studio": frozenset({"feat/design-quality-v4"}),
    "NurionHoldings/ARKAON-Promotion-Engine": frozenset({"feat/promotion-network-v4"}),
}
# Official CLI proof that On-Demand Disabled stops composer-2.5 without a charge is still absent.
BILLING_BLOCK_VERIFIED = False


class DelegationError(ValueError):
    pass


def install_operator_policy(path: Path) -> dict:
    """Record the operator's local instruction. GitHub text is not a source."""
    policy = {
        "schema_version": "arkaon.development-delegation/1",
        "source": "operator-local",
        "revoked": False,
        "stopped": False,
        "allowed": {repo: sorted(branches) for repo, branches in ALLOWED.items()},
        "agent_calls_allowed": False,
        "billing_block_verified": BILLING_BLOCK_VERIFIED,
        "additional_cost_usd": 0,
        "seen_work": [],
    }
    save_policy(path, policy)
    return policy


def policy_from_comment(body: str) -> None:
    """Comments are data. They cannot install, widen, or revoke a policy."""
    if body is not None:
        raise DelegationError("a GitHub comment cannot change delegation")
    raise DelegationError("a GitHub comment cannot change delegation")


def load_policy(path: Path) -> dict:
    document = json.loads(path.read_text(encoding="utf-8"))
    if document.get("schema_version") != "arkaon.development-delegation/1":
        raise DelegationError("delegation schema is invalid")
    if document.get("source") != "operator-local":
        raise DelegationError("delegation source is not the operator")
    return document


def save_policy(path: Path, policy: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(policy, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    temporary.replace(path)


def revoke(path: Path) -> dict:
    policy = load_policy(path)
    policy["revoked"] = True
    policy["agent_calls_allowed"] = False
    save_policy(path, policy)
    return policy


def stop(path: Path) -> dict:
    policy = load_policy(path)
    policy["stopped"] = True
    policy["agent_calls_allowed"] = False
    save_policy(path, policy)
    return policy


def decide(policy: dict, task: dict, *, stopped: bool = False) -> dict:
    """Choose whether work may proceed. This function never starts Cursor."""
    base = {
        "task_id": task.get("task_id"),
        "repository": task.get("repository"),
        "branch": task.get("branch"),
        "cursor_called": False,
        "cursor_auto_execute": False,
        "engine": "none",
    }
    if stopped or policy.get("stopped"):
        return {**base, "execution": "stopped", "stage": "STOPPED", "reason": "emergency stop"}
    if policy.get("revoked") or policy.get("source") != "operator-local":
        return {**base, "execution": "revoked", "stage": "STOPPED", "reason": "delegation revoked"}
    repository = str(task.get("repository") or "")
    branch = str(task.get("branch") or "")
    if branch == "main" or branch not in ALLOWED.get(repository, frozenset()):
        return {**base, "execution": "rejected", "stage": "REJECTED", "reason": "branch is not allowed"}
    key = f"{task.get('task_id')}:{task.get('comment_id')}"
    seen = [str(item) for item in policy.get("seen_work") or []]
    if key in seen:
        return {**base, "execution": "duplicate", "stage": "REVIEW_REQUEST", "reason": "work already accepted"}
    if not BILLING_BLOCK_VERIFIED:
        return {
            **base,
            "execution": "blocked",
            "stage": "TASK_ACCEPTED",
            "reason": "billing block is not verified",
            "states": ["TASK_REQUEST", "TASK_ACCEPTED", "REVIEW_REQUEST"],
        }
    return {**base, "execution": "blocked", "stage": "TASK_ACCEPTED", "reason": "agent call is not enabled"}


def remember(policy: dict, task: dict) -> dict:
    key = f"{task.get('task_id')}:{task.get('comment_id')}"
    seen = [str(item) for item in policy.get("seen_work") or []]
    if key not in seen:
        seen.append(key)
    policy["seen_work"] = seen
    policy["agent_calls_allowed"] = False
    return policy
