"""Shared collaboration cycle. A comment is data, and this module does not start Cursor."""
from __future__ import annotations

import json
import os
import subprocess
import time
from hashlib import sha256
from pathlib import Path

from apf.development_delegation import ALLOWED, BILLING_BLOCK_VERIFIED
from apf.development_relay import _lock_is_stale, discard_stale_lock_object, release_owned_lock

SCHEMA = "arkaon.collaboration/1"
STORE_SCHEMA = "arkaon.collaboration-store/1"
DNA_SCHEMA = "arkaon.experience-dna/1"
POLL_SECONDS = 300
REQUESTERS = frozenset({"requester-eternion", "requester-arkaon"})
IMPLEMENTER = "implementer"
AUDITOR = "auditor"
ROLES = REQUESTERS | {IMPLEMENTER, AUDITOR}
DNA_FIELDS = ("cause", "conditions", "resolution", "scope", "counterexample", "prevention_test")
TRANSITIONS = {
    "TASK_REQUEST": frozenset({"TASK_ACCEPTED"}),
    "TASK_ACCEPTED": frozenset({"IMPLEMENTING"}),
    "IMPLEMENTING": frozenset({"TESTING"}),
    "TESTING": frozenset({"REVIEW_REQUEST"}),
    "REVIEW_REQUEST": frozenset({"AUDIT_REVIEW"}),
    "AUDIT_REVIEW": frozenset({"NEXT_TASK", "FIX_REQUEST"}),
    "FIX_REQUEST": frozenset({"IMPLEMENTING"}),
    "NEXT_TASK": frozenset(),
}
HOLD_FALSE = (
    "main_merge_allowed",
    "production_deploy_allowed",
    "payment_allowed",
    "external_post_allowed",
    "model_download_allowed",
    "cursor_auto_execute",
)
IMPLEMENT_STATES = frozenset({"TASK_ACCEPTED", "IMPLEMENTING", "TESTING", "REVIEW_REQUEST"})
AUDIT_STATES = frozenset({"AUDIT_REVIEW", "FIX_REQUEST", "NEXT_TASK"})


class CollaborationError(ValueError):
    pass


def standard_roster() -> dict:
    """Local test roster. Secrets here are fixtures, not account credentials."""
    roster: dict = {"__meta__": {"source": "fixture"}}
    register_member(roster, "eternion", "requester-eternion", "eternion-local")
    register_member(roster, "arkaon", "requester-arkaon", "arkaon-local")
    register_member(roster, "worker", "implementer", "worker-local")
    register_member(roster, "auditor", "auditor", "auditor-local")
    return roster


def require_trusted_roster(roster: dict) -> dict:
    """A fixture roster can rehearse a cycle. It cannot authenticate an operator."""
    meta = roster.get("__meta__") if isinstance(roster, dict) else None
    if not isinstance(meta, dict) or meta.get("source") != "operator-local":
        raise CollaborationError("fixture roster is not authentication")
    return roster


def install_trusted_roster(path: Path, roster: dict) -> dict:
    require_trusted_roster(roster)
    path.parent.mkdir(parents=True, exist_ok=True)
    body = {
        "schema_version": "arkaon.collaboration-roster/1",
        "source": "operator-local",
        "members": {key: value for key, value in roster.items() if key != "__meta__"},
    }
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(body, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    temporary.replace(path)
    return body


def register_member(roster: dict, identity_id: str, role: str, secret: str) -> dict:
    if role not in ROLES:
        raise CollaborationError("role is not allowed")
    if not identity_id or not secret:
        raise CollaborationError("identity is incomplete")
    if identity_id in roster:
        raise CollaborationError("identity already registered")
    roster[identity_id] = {"role": role, "digest": _digest(secret)}
    return roster


def register_from_comment(body: str) -> None:
    if body is not None:
        raise CollaborationError("a GitHub comment cannot grant a role")
    raise CollaborationError("a GitHub comment cannot grant a role")


def authenticate(roster: dict, identity_id: str, secret: str) -> str:
    record = roster.get(identity_id)
    if not record or record.get("digest") != _digest(secret):
        raise CollaborationError("identity is not authenticated")
    return str(record["role"])


def open_request(
    *,
    roster: dict,
    identity_id: str,
    secret: str,
    task_id: str,
    repository: str,
    branch: str,
    comment_id: int,
    objective: str,
) -> dict:
    role = authenticate(roster, identity_id, secret)
    if role not in REQUESTERS:
        raise CollaborationError("requester role is required")
    if branch == "main" or branch not in ALLOWED.get(repository, frozenset()):
        raise CollaborationError("branch is not allowed")
    if not str(objective).strip():
        raise CollaborationError("objective is required")
    document = {
        "schema_version": SCHEMA,
        "task_id": task_id,
        "comment_id": int(comment_id),
        "repository": repository,
        "branch": branch,
        "objective": objective.strip(),
        "requester": role,
        "state": "TASK_REQUEST",
        "acted": [role],
        "identities": {"requester": identity_id},
        "identity_roles": {identity_id: role},
        "poll_seconds": POLL_SECONDS,
        "cursor_called": False,
        "cursor_auto_execute": False,
        "main_merge_allowed": False,
        "production_deploy_allowed": False,
        "payment_allowed": False,
        "external_post_allowed": False,
        "model_download_allowed": False,
        "approved_by_requester": False,
        "delivery": "mock",
    }
    return _frozen(document)


def discover(finding: str, *, roster: dict, identity_id: str, secret: str, repository: str, branch: str, comment_id: int) -> dict:
    """Arkaon may report a problem. The report does not approve itself."""
    return open_request(
        roster=roster,
        identity_id=identity_id,
        secret=secret,
        task_id="discover-" + _signature(finding),
        repository=repository,
        branch=branch,
        comment_id=comment_id,
        objective=finding,
    )


def act(document: dict, state: str, *, roster: dict, identity_id: str, secret: str) -> dict:
    return transition(document, state, roster=roster, identity_id=identity_id, secret=secret)


def transition(document: dict, state: str, *, roster: dict, identity_id: str, secret: str) -> dict:
    actor = authenticate(roster, identity_id, secret)
    current = _frozen(document)
    if state not in TRANSITIONS[current["state"]]:
        raise CollaborationError(f"{current['state']} cannot move to {state}")
    _require_actor(current, state, actor, identity_id)
    updated = dict(current)
    updated["state"] = state
    updated["acted"] = [*current["acted"], actor]
    updated["identities"] = {**current.get("identities", {}), _role_key(actor): identity_id}
    updated["identity_roles"] = {**current.get("identity_roles", {}), identity_id: actor}
    updated["cursor_called"] = False
    updated["approved_by_requester"] = False
    if state != "NEXT_TASK":
        updated["delivery"] = "mock"
    return _frozen(updated)


def cursor_handoff(document: dict) -> dict:
    """Describe the future CLI handoff. Billing stays closed, so nothing is launched."""
    _frozen(document)
    return {
        "ready": False,
        "cursor_called": False,
        "poll_seconds": POLL_SECONDS,
        "billing_block_verified": BILLING_BLOCK_VERIFIED,
        "reason": "billing block is not verified" if not BILLING_BLOCK_VERIFIED else "agent call is not enabled",
    }


def launch(packet: dict) -> None:
    if packet.get("cursor_called") or packet.get("ready") or not BILLING_BLOCK_VERIFIED:
        raise CollaborationError("agent call is not enabled")
    raise CollaborationError("agent call is not enabled")


def record_experience(store: dict, *, signature: str, outcome: str, lesson: str = "", **dna: str) -> dict:
    if outcome not in {"success", "failure"}:
        raise CollaborationError("experience outcome is invalid")
    fields = {name: str(dna.get(name) or "") for name in DNA_FIELDS}
    if lesson and not fields["resolution"]:
        fields["resolution"] = lesson
    if outcome == "failure" and not all(fields.values()):
        raise CollaborationError("failure experience is incomplete")
    experiences = [*store.get("experiences", []), {
        "schema_version": DNA_SCHEMA,
        "signature": signature,
        "outcome": outcome,
        "prevent": outcome == "failure",
        **fields,
    }]
    store["experiences"] = experiences
    return store


CONTINUE_INCIDENT = {
    "signature": "continue-command-can-capture-unrelated-work",
    "cause": "a free test command and a HEAD restore can run outside the task and erase unrelated edits",
    "conditions": "the operator has staged or uncommitted files and the script accepts an external test command",
    "resolution": "only a fixed test profile may run, and failure restores the captured bytes",
    "scope": "allowed development branches of Foundry, Document Studio, and Promotion Engine",
    "counterexample": "a clean selected file with no other staged files and a fixed profile",
    "prevention_test": "test_existing_staged_work_and_prior_edits_are_preserved",
}


def recurrence_blocked(store: dict, signature: str) -> str | None:
    for item in store.get("experiences") or []:
        if item.get("signature") == signature and item.get("prevent"):
            return str(item.get("resolution") or "")
    return None


DANGEROUS_ACTIONS = frozenset({"external-test-command", "restore-from-head"})


def reuse_lesson(store: dict, *, signature: str, conditions: str, scope: str, action: str, project: str) -> dict:
    """Apply one recorded incident to another project only when its conditions and scope match."""
    lesson = incident_applies(store, signature, conditions=conditions, scope=scope)
    prevented = lesson is not None and action in DANGEROUS_ACTIONS
    if lesson is None:
        execution = "not-applicable"
    elif prevented:
        execution = "prevented"
    else:
        execution = "counterexample"
    return {
        "prevented": prevented,
        "project": project,
        "lesson": lesson,
        "action": action,
        "execution": execution,
        "cursor_called": False,
        "delivery": "decision",
    }


def learning_report(*, reused: bool) -> dict:
    """One prevented recurrence is not a measure of judgment accuracy or design quality."""
    return {
        "problem_recorded": "partial",
        "solution_derived": "partial",
        "implemented_and_tested": "partial",
        "failure_analysis": "partial",
        "experience_stored": "partial",
        "reused_on_another_project": "one-case" if reused else "unverified",
        "judgment_accuracy": "unverified",
        "design_quality": "unverified",
        "autonomous_development": "blocked",
    }


def incident_applies(store: dict, signature: str, *, conditions: str, scope: str) -> str | None:
    """Use the recorded cause conditions and scope. A matching signature alone is not enough."""
    for item in store.get("experiences") or []:
        if item.get("signature") != signature or not item.get("prevent"):
            continue
        if item.get("conditions") != conditions or item.get("scope") != scope:
            continue
        if not all(item.get(name) for name in DNA_FIELDS):
            continue
        return str(item.get("resolution") or "")
    return None


def assess_evidence(evidence: dict) -> dict:
    sha = str(evidence.get("commit_sha") or "")
    artifact = str(evidence.get("artifact_sha256") or "")
    files = [str(item) for item in evidence.get("files") or []]
    if len(sha) != 40 or any(char not in "0123456789abcdef" for char in sha):
        raise CollaborationError("commit sha is not evidence")
    if not files or any(not item.strip() for item in files):
        raise CollaborationError("changed files are required")
    if len(artifact) != 64 or any(char not in "0123456789abcdef" for char in artifact):
        raise CollaborationError("artifact hash is not evidence")
    if evidence.get("engine") == "mock" and (evidence.get("delivery") == "real" or evidence.get("observed") == "git"):
        raise CollaborationError("mock result is not real delivery")
    observed = evidence.get("observed")
    if observed not in {"fixture", "git"}:
        raise CollaborationError("evidence source is required")
    return {
        "commit_sha": sha,
        "files": files,
        "test_result": evidence.get("test_result"),
        "artifact_sha256": artifact,
        "observed": observed,
        "delivery": "mock",
        "verified": False,
    }


def verify_commit_evidence(repo: Path, *, commit_sha: str, files: list[str]) -> dict:
    """Mark delivery real only after this repository reports the commit and its files."""
    kind = subprocess.run(
        ["git", "cat-file", "-t", commit_sha],
        cwd=repo,
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    if kind.returncode != 0 or kind.stdout.strip() != "commit":
        raise CollaborationError("commit sha is not in this repository")
    listed = subprocess.run(
        ["git", "diff-tree", "--root", "--no-commit-id", "--name-only", "-r", commit_sha],
        cwd=repo,
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    if listed.returncode != 0:
        raise CollaborationError("commit files cannot be read")
    names = {line.replace("\\", "/") for line in listed.stdout.splitlines() if line}
    requested = [item.replace("\\", "/") for item in files]
    if not requested or any(item not in names for item in requested):
        raise CollaborationError("files are outside the commit")
    return {
        "commit_sha": commit_sha,
        "files": requested,
        "observed": "git",
        "engine": "git",
        "delivery": "real",
        "verified": True,
    }


def review_tests(document: dict, *, roster: dict, identity_id: str, secret: str, passed: bool, evidence: dict | None = None) -> dict:
    """Auditor records a test result. Failure becomes FIX_REQUEST. Passing evidence can close the task."""
    role = authenticate(roster, identity_id, secret)
    if role != AUDITOR:
        raise CollaborationError("auditor role is required")
    current = document
    if current["state"] == "REVIEW_REQUEST":
        current = act(current, "AUDIT_REVIEW", roster=roster, identity_id=identity_id, secret=secret)
    if not passed:
        if current["state"] != "AUDIT_REVIEW":
            raise CollaborationError(f"{current['state']} cannot move to FIX_REQUEST")
        failed = act(current, "FIX_REQUEST", roster=roster, identity_id=identity_id, secret=secret)
        failed["delivery"] = "mock"
        return _frozen(failed)
    checked = assess_evidence(evidence or {})
    if current["state"] != "AUDIT_REVIEW":
        raise CollaborationError(f"{current['state']} cannot move to NEXT_TASK")
    closed = act(current, "NEXT_TASK", roster=roster, identity_id=identity_id, secret=secret)
    closed["evidence"] = checked
    closed["delivery"] = checked["delivery"]
    return _frozen(closed)


def accept_once(store: dict, document: dict) -> dict:
    key = _slot(document)
    tasks = store.setdefault("tasks", {})
    if key in tasks:
        previous = tasks[key]
        same = previous.get("comment_id") == document["comment_id"] and previous.get("objective") == document["objective"]
        raise CollaborationError("work already accepted" if same else "task id already exists in this repository")
    if int(document.get("poll_seconds") or 0) != POLL_SECONDS:
        raise CollaborationError("intake interval is not 300 seconds")
    tasks[key] = document
    store["seen"] = [*store.get("seen", []), key]
    store["poll_seconds"] = POLL_SECONDS
    return store


def accept_stored(path: Path, document: dict) -> dict:
    def change(store: dict) -> dict:
        accept_once(store, document)
        return document

    return commit_store(path, change)


def mock_cycle(document: dict, store: dict, *, roster: dict, failure_signature: str | None = None) -> dict:
    """Walk one collaboration cycle with a mock implementer. Cursor is not started."""
    _frozen(document)
    lesson = recurrence_blocked(store, failure_signature or "")
    if failure_signature and lesson is not None:
        return {
            "execution": "prevented",
            "cursor_called": False,
            "engine": "mock",
            "delivery": "mock",
            "task_id": document["task_id"],
            "lesson": lesson,
            "states": [document["state"]],
        }
    states = [document["state"]]
    current = document
    for state, identity_id, secret in (
        ("TASK_ACCEPTED", "worker", "worker-local"),
        ("IMPLEMENTING", "worker", "worker-local"),
        ("TESTING", "worker", "worker-local"),
        ("REVIEW_REQUEST", "worker", "worker-local"),
        ("AUDIT_REVIEW", "auditor", "auditor-local"),
        ("NEXT_TASK", "auditor", "auditor-local"),
    ):
        current = act(current, state, roster=roster, identity_id=identity_id, secret=secret)
        states.append(current["state"])
    handoff = cursor_handoff(current)
    result = {
        "execution": "mock",
        "cursor_called": False,
        "engine": "mock",
        "delivery": "mock",
        "final": True,
        "task_id": current["task_id"],
        "repository": current["repository"],
        "state": current["state"],
        "states": states,
        "handoff": handoff,
    }
    record_experience(
        store,
        signature=f"mock:{current['task_id']}",
        outcome="success",
        lesson="mock cycle is not delivery",
        cause="rehearsal",
        conditions="billing block is not verified",
        scope=current["repository"],
        counterexample="a git-observed commit with passing tests",
        prevention_test="test_three_tracks_mock_cycle_without_calling_agent",
    )
    _append_final(store, result)
    store.setdefault("tasks", {})[_slot(current)] = current
    return result


def save_store(path: Path, store: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    body = {
        "schema_version": STORE_SCHEMA,
        "experiences": [],
        "results": [],
        "recoveries": [],
        "seen": [],
        "tasks": {},
        **store,
    }
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(body, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
    temporary.replace(path)


def load_store(path: Path) -> dict:
    if not path.is_file():
        return {"schema_version": STORE_SCHEMA, "experiences": [], "results": [], "recoveries": [], "seen": [], "tasks": {}}
    document = json.loads(path.read_text(encoding="utf-8"))
    if document.get("schema_version") != STORE_SCHEMA:
        raise CollaborationError("collaboration store schema is invalid")
    document.setdefault("recoveries", [])
    document.setdefault("results", [])
    document.setdefault("tasks", {})
    return document


def commit_store(path: Path, change) -> dict:
    """Apply one store change under an exclusive lock so concurrent writers do not drop records."""
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = path.with_suffix(".lock")
    descriptor = None
    deadline = time.time() + 10
    while time.time() < deadline:
        try:
            flags = os.O_CREAT | os.O_EXCL | os.O_WRONLY
            if hasattr(os, "O_BINARY"):
                flags |= os.O_BINARY
            descriptor = os.open(str(lock), flags)
            os.write(descriptor, f"{os.getpid()}\n".encode("ascii"))
            break
        except FileExistsError:
            if _lock_is_stale(lock):
                discard_stale_lock_object(lock)
            else:
                time.sleep(0.01)
    if descriptor is None:
        raise CollaborationError("collaboration store lock busy")
    try:
        store = load_store(path)
        result = change(store)
        save_store(path, store)
        return result
    finally:
        os.close(descriptor)
        release_owned_lock(lock, f"{os.getpid()}\n")


def resume(path: Path, task_id: str, *, roster: dict, identity_id: str, secret: str) -> dict:
    """Continue one saved step. The caller must authenticate the next role; resume does not assign one."""

    def change(store: dict) -> dict:
        finals = [item for item in store.get("results") or [] if item.get("task_id") == task_id and item.get("final")]
        if finals:
            return {**finals[-1], "resumed": True, "duplicated": False}
        matches = [item for item in store.get("tasks", {}).values() if item.get("task_id") == task_id]
        if len(matches) != 1:
            raise CollaborationError("task storage is ambiguous")
        current = dict(matches[0])
        state = _next_state(current["state"])
        if authenticate(roster, identity_id, secret) != _actor_for(state):
            raise CollaborationError("credentials do not match the next role")
        advanced = transition(current, state, roster=roster, identity_id=identity_id, secret=secret)
        store["tasks"][_slot(advanced)] = advanced
        if advanced["state"] == "NEXT_TASK":
            result = {
                "execution": "mock",
                "cursor_called": False,
                "engine": "mock",
                "delivery": "mock",
                "final": True,
                "task_id": task_id,
                "state": advanced["state"],
                "duplicated": False,
            }
            _append_final(store, result)
            return result
        recovery = {
            "execution": "recovered",
            "cursor_called": False,
            "engine": "mock",
            "delivery": "mock",
            "final": False,
            "task_id": task_id,
            "state": advanced["state"],
            "duplicated": False,
        }
        store.setdefault("recoveries", []).append(recovery)
        return recovery

    return commit_store(path, change)


def _next_state(state: str) -> str:
    order = {
        "TASK_REQUEST": "TASK_ACCEPTED",
        "TASK_ACCEPTED": "IMPLEMENTING",
        "IMPLEMENTING": "TESTING",
        "TESTING": "REVIEW_REQUEST",
        "REVIEW_REQUEST": "AUDIT_REVIEW",
        "AUDIT_REVIEW": "NEXT_TASK",
        "FIX_REQUEST": "IMPLEMENTING",
    }
    if state not in order:
        raise CollaborationError("cycle is already closed")
    return order[state]


def _actor_for(state: str) -> str:
    if state in AUDIT_STATES:
        return AUDITOR
    return IMPLEMENTER


def _identity_for_role(store: dict, role: str) -> str:
    matches = [key for key, item in (store.get("roster") or {}).items() if item.get("role") == role]
    if len(matches) != 1:
        raise CollaborationError("required identity is not bound")
    return matches[0]


def _append_final(store: dict, result: dict) -> None:
    results = store.setdefault("results", [])
    if any(item.get("task_id") == result["task_id"] and item.get("final") for item in results):
        raise CollaborationError("result already recorded")
    results.append(result)


def _require_actor(document: dict, state: str, actor: str, identity_id: str) -> None:
    if not identity_id:
        raise CollaborationError("identity is not authenticated")
    roles = document.get("identity_roles", {})
    if identity_id in roles and roles[identity_id] != actor:
        raise CollaborationError("identity cannot hold two roles")
    if actor in REQUESTERS or actor == document["requester"]:
        raise CollaborationError("requester cannot implement or verify")
    if state in IMPLEMENT_STATES and actor != IMPLEMENTER:
        raise CollaborationError("implementer role is required")
    if state in AUDIT_STATES and actor != AUDITOR:
        raise CollaborationError("auditor role is required")
    identities = document.get("identities", {})
    if state in AUDIT_STATES and identity_id in {identities.get("requester"), identities.get("implementer")}:
        raise CollaborationError("auditor must be independent")


def _slot(document: dict) -> str:
    return f"{document['repository']}|{document['task_id']}"


def _frozen(document: dict) -> dict:
    if document.get("schema_version") != SCHEMA:
        raise CollaborationError("unsupported collaboration schema")
    for key in HOLD_FALSE:
        if document.get(key) is not False:
            raise CollaborationError(f"{key} must stay false")
    if document.get("approved_by_requester") is not False:
        raise CollaborationError("requester cannot approve the work")
    return document


def _digest(secret: str) -> str:
    return sha256(secret.encode("utf-8")).hexdigest()


def _signature(text: str) -> str:
    kept = "".join(char for char in text.lower() if char.isalnum())[:24]
    return kept or "finding"


def _role_key(actor: str) -> str:
    if actor in REQUESTERS:
        return "requester"
    if actor == AUDITOR:
        return "auditor"
    return "implementer"
