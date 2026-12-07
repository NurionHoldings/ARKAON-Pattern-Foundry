"""Receipt-only Cursor bridge. No agent, test-code execution, activation or sending."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from hashlib import file_digest, sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import NAMESPACE_URL, UUID, uuid5

from .asset_dna import _survey_private_path, exclusion, portable_key
from .development_control import included_usage_gate
from .development_executor import _EXECUTION_TIMEOUT_SECONDS, _cursor_argv, _task_digest
from .development_orchestrator import TaskContract, TaskKind
from .development_relay import parse_blocks
from .execution_sandbox import prepare_execution_sandbox
from .supervisor_activation import BRANCH, REPOSITORY, PilotJournal, build_scope

TEST_PROFILE = "allowed-branch-continue"
REFERENCE_FIELDS = ("base_sha", "reference_sha")
BRIDGE_OPERATIONS = ("READ_WORKTREE", "WRITE_WORKTREE", "RUN_TESTS")
MAX_FILE_BYTES = 1024 * 1024
MAX_FILES = 32
ISSUE_URL = f"https://api.github.com/repos/{REPOSITORY}/issues/191"
UNRESOLVED = frozenset({"LPAC_NETWORK_UNPROVEN", "PROTECTED_HOST_UNPROVISIONED", "COST_CAP_UNVERIFIED"})


class BridgeDenied(ValueError):
    pass


def _encoded(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":"), allow_nan=False).encode()


def _is_hex(value: object, size: int) -> bool:
    return isinstance(value, str) and re.fullmatch(rf"[0-9a-f]{{{size}}}", value) is not None


def _number(value: object) -> bool:
    return type(value) is int and value > 0


def _timestamp(value: str) -> datetime:
    try:
        time = datetime.fromisoformat(value)
        if time.utcoffset() is not None:
            return time
    except (TypeError, ValueError):
        pass
    raise BridgeDenied("TIMEZONE_REQUIRED")


@dataclass(frozen=True)
class Candidate:
    task_id: UUID
    comment_id: int
    body_sha256: str
    base_sha: str
    expires_at: str | None


def receive_candidate(comment: dict) -> Candidate:
    """Keep provenance, never instructions or authority from a GitHub comment."""
    identifier, body = comment.get("id"), comment.get("body")
    if (comment.get("issue_url") != ISSUE_URL or not _number(identifier)
            or not isinstance(body, str) or len(body) > 65536):
        raise BridgeDenied("INVALID_COMMENT")
    rows = parse_blocks(body)
    if len(rows) != 1:
        raise BridgeDenied("AMBIGUOUS_COMMENT")
    row = rows[0]
    refs = [
        value.strip() for raw in body.splitlines() if ":" in raw
        for key, value in [raw.split(":", 1)] if key.strip() in REFERENCE_FIELDS
    ]
    dedup = row.get("deduplication_key", "")
    if (
        row.get("_duplicate") or row.get("state") not in {"TASK_REQUEST", "NEXT_TASK"}
        or row.get("repository") != REPOSITORY or row.get("branch") != BRANCH
        or row.get("cursor_auto_execute") != "false" or row.get("budget_limit") not in {None, "0", "0원"}
        or len(refs) != 1 or not _is_hex(refs[0], 40)
        or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_:-]{0,127}", dedup)
        or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,127}", row.get("task_id", ""))
    ):
        raise BridgeDenied("COMMENT_OUTSIDE_BRIDGE_SCOPE")
    return Candidate(uuid5(NAMESPACE_URL, f"arkaon-cursor-control/v1/{REPOSITORY}/{dedup}"),
                     identifier, sha256(body.encode()).hexdigest(), refs[0], row.get("expires_at"))


@dataclass(frozen=True)
class Handoff:
    task: TaskContract
    candidate: Candidate
    expires_at: str
    manifest: bytes
    profile: str
    prior_result: str | None


def prepare_handoff(
    candidate: Candidate, *, paths: tuple[str, ...], local_objective: str,
    expires_at: str, now: datetime, profile: str = TEST_PROFILE,
    prior_result: str | None = None,
) -> Handoff:
    # Local operator-selected text, never copied from the comment as executable instructions.
    if not isinstance(local_objective, str) or not 1 <= len(local_objective.strip()) <= 4096:
        raise BridgeDenied("LOCAL_OBJECTIVE_REQUIRED")
    expiry = _timestamp(expires_at)
    if (
        not isinstance(now, datetime) or now.utcoffset() is None or now >= expiry
        or (candidate.expires_at is not None and expiry > _timestamp(candidate.expires_at))
    ):
        raise BridgeDenied("HANDOFF_EXPIRED")
    if profile != TEST_PROFILE:
        raise BridgeDenied("TEST_PROFILE_NOT_ALLOWED")
    if not 1 <= len(paths) <= MAX_FILES or any(
        not isinstance(path, str) or len(path) > 200
        or not re.fullmatch(r"(?:src/apf|tests)/[a-zA-Z0-9_./-]+\.py", path)
        or exclusion(path) or _survey_private_path(path) for path in paths
    ) or len({portable_key(path) for path in paths}) != len(paths):
        raise BridgeDenied("FILES_OUTSIDE_BRIDGE_SCOPE")
    if prior_result is not None and (not _is_hex(prior_result, 40) or prior_result != candidate.base_sha):
        raise BridgeDenied("REWORK_REQUIRES_VERIFIED_BASE")
    task_id = candidate.task_id if prior_result is None else uuid5(candidate.task_id, f"rework:{prior_result}")
    paths = tuple(sorted(paths))
    expiry_text = expiry.isoformat()
    scope = {
        "schema": "arkaon.cursor-control-bridge/1",
        "repository": REPOSITORY, "branch": BRANCH, "base_sha": candidate.base_sha,
        "source_comment_id": candidate.comment_id, "body_sha256": candidate.body_sha256,
        "task_id": str(task_id), "expires_at": expiry_text, "paths": paths, "profile": profile,
        "operations": BRIDGE_OPERATIONS, "objective": local_objective, "prior_result": prior_result,
        "additional_cost_limit_krw": 0, "execution_allowed": False,
    }
    intent = sha256(_encoded(scope)).hexdigest()
    task = TaskContract(task_id, TaskKind.BUILD, intent, local_objective, paths,
                        ("change-set", "independent-test-evidence"), requested_operations=BRIDGE_OPERATIONS)
    manifest = _encoded({"task_id": str(task_id), "intent_digest": intent, "instructions": local_objective})
    return Handoff(task, candidate, expiry_text, manifest, profile, prior_result)


def prepare_owner_scope(handoff: Handoff, *, model: str, pid: int, started_at: str, nonce: str) -> dict:
    """Reuse the scoped owner challenge; return a draft, not an approval."""
    return build_scope(
        model=model, head=handoff.candidate.base_sha, pid=pid, started_at=started_at,
        expires_at=handoff.expires_at, paths=handoff.task.allowed_paths, nonce=nonce,
        task_digests=(sha256(handoff.manifest).hexdigest(),),
        intent_digest=handoff.task.intent_fingerprint, operations=("RUN_INCLUDED_CYCLE",),
    )


def _git(repo: Path, *args: str) -> bytes:
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith("GIT_")}
    env.update(GIT_OPTIONAL_LOCKS="0", GIT_NO_REPLACE_OBJECTS="1", GIT_TERMINAL_PROMPT="0",
               GIT_NO_LAZY_FETCH="1")
    try:
        return subprocess.run(
            ["git", "-C", str(repo), "--no-pager", *args], env=env, stdin=subprocess.DEVNULL,
            capture_output=True, check=True, timeout=15,
        ).stdout
    except (OSError, subprocess.SubprocessError) as error:
        raise BridgeDenied("GIT_READ_FAILED") from error


def _checkout_identity(repo: Path, head: str) -> None:
    origin = _git(repo, "config", "--local", "--get", "remote.origin.url").strip()
    allowed = (f"https://github.com/{REPOSITORY}", f"git@github.com:{REPOSITORY}")
    if (
        origin not in {item.encode() for url in allowed for item in (url, url + ".git")}
        or _git(repo, "symbolic-ref", "--short", "HEAD").strip() != BRANCH.encode()
        or _git(repo, "rev-parse", "HEAD").strip() != head.encode()
    ):
        raise BridgeDenied("CHECKOUT_IDENTITY_CHANGED")


def _blob(repo: Path, oid: bytes) -> bytes:
    if not _is_hex(oid.decode("ascii"), 40):
        raise BridgeDenied("INVALID_BLOB")
    key = oid.decode("ascii")
    if _git(repo, "cat-file", "-t", key).strip() != b"blob" or int(_git(repo, "cat-file", "-s", key)) > MAX_FILE_BYTES:
        raise BridgeDenied("BLOB_OUTSIDE_LIMITS")
    return _git(repo, "cat-file", "blob", key)


@contextmanager
def isolated_fixture(repo: Path, handoff: Handoff, *, now: datetime):
    """Export only ordinary approved Git blobs; no shared .git, hooks or workspace contents.

    This is filesystem separation for a synthetic adapter, not an OS sandbox.
    """
    if now.utcoffset() is None or now >= _timestamp(handoff.expires_at):
        raise BridgeDenied("HANDOFF_EXPIRED")
    head = handoff.candidate.base_sha
    _checkout_identity(repo, head)
    with TemporaryDirectory(prefix="arkaon-cursor-fixture-") as directory:
        root = Path(directory).resolve()
        prepare_execution_sandbox(handoff.task, worktree_root=root)
        for path in handoff.task.allowed_paths:
            entry = _git(repo, "ls-tree", "-z", head, "--", path)
            metadata, separator, name = entry.partition(b"\t")
            fields = metadata.split()
            if not separator or name != path.encode() + b"\0" or fields[:2] != [b"100644", b"blob"] or len(fields) != 3:
                raise BridgeDenied("APPROVED_PATH_NOT_NORMAL_TRACKED_FILE")
            target = root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(_blob(repo, fields[2]))
        _checkout_identity(repo, head)
        (root / ".asv-local-task.json").write_bytes(handoff.manifest)
        yield root


def inspect_changes(repo: Path, handoff: Handoff, result_sha: str) -> dict:
    """Independently inspect committed Git objects, without executing submitted code."""
    if not _is_hex(result_sha, 40):
        raise BridgeDenied("INVALID_RESULT_SHA")
    head = handoff.candidate.base_sha
    commit = _git(repo, "cat-file", "commit", result_sha).partition(b"\n\n")[0]
    if [line for line in commit.splitlines() if line.startswith(b"parent ")] != [b"parent " + head.encode()]:
        raise BridgeDenied("RESULT_NOT_DIRECT_CHILD")
    raw = _git(repo, "diff-tree", "-r", "--raw", "--no-commit-id", "--no-renames", "--no-abbrev", "-z", head, result_sha)
    tokens = raw.split(b"\0")
    if not raw or len(tokens) % 2 != 1:
        raise BridgeDenied("EMPTY_OR_INVALID_DIFF")
    if len(tokens) > 2 * len(handoff.task.allowed_paths) + 1:
        raise BridgeDenied("DIFF_OUTSIDE_APPROVAL")
    rows = []
    for metadata, raw_path in zip(tokens[:-1:2], tokens[1::2]):
        parts = metadata.split()
        path = raw_path.decode("utf-8", errors="replace")
        if (
            path not in handoff.task.allowed_paths or len(parts) != 5
            or parts[:2] != [b":100644", b"100644"] or parts[-1] != b"M"
        ):
            raise BridgeDenied("DIFF_OUTSIDE_APPROVAL")
        data = _blob(repo, parts[3])
        rows.append({"relative_path": path, "before_sha256": sha256(_blob(repo, parts[2])).hexdigest(),
                     "sha256": sha256(data).hexdigest(), "size": len(data)})
    rows.sort(key=lambda row: row["relative_path"])
    return {"base_sha": head, "result_sha": result_sha, "files": rows,
            "diff_sha256": sha256(_encoded(rows)).hexdigest()}


def assess_cost(*, provider_zero_cap_confirmed: bool, **usage) -> dict:
    decision = included_usage_gate(**usage)
    return {
        "included_path": decision["included_path"] and provider_zero_cap_confirmed is True,
        "reasons": decision["reasons"] + ([] if provider_zero_cap_confirmed is True else ["provider zero cap unconfirmed"]),
        "paid_reservation": False, "actual_cost_krw": None, "execution_allowed": False,
    }


@dataclass(frozen=True)
class CursorInvocationDraft:
    argv: tuple[str, ...]
    manifest_sha256: str
    bundle_sha256: tuple[tuple[str, str], ...]
    timeout_seconds: int
    execution_allowed: bool = False


def prepare_invocation(handoff: Handoff, workspace: Path, *, model: str, now: datetime) -> CursorInvocationDraft:
    """Prepare but never dispatch the installed CLI command. Do not treat the hashes as trust pins."""
    from .cli_readiness_probe import _installed_bundle

    if now.utcoffset() is None or now >= _timestamp(handoff.expires_at):
        raise BridgeDenied("HANDOFF_EXPIRED")
    if workspace.resolve(strict=True) != workspace or not workspace.is_dir() or (workspace / ".git").exists():
        raise BridgeDenied("WORKSPACE_IS_NOT_AN_EXPORTED_FIXTURE")
    digest = _task_digest(workspace, str(handoff.task.task_id), handoff.task.intent_fingerprint)
    if digest != sha256(handoff.manifest).hexdigest():
        raise BridgeDenied("MANIFEST_BYTES_CHANGED")
    node, entry = _installed_bundle()
    argv = tuple(_cursor_argv(node, entry, workspace, model))
    observed = []
    for path in (node, entry):
        with path.open("rb") as stream:
            observed.append((path.name, file_digest(stream, "sha256").hexdigest()))
    return CursorInvocationDraft(argv, digest, tuple(observed), _EXECUTION_TIMEOUT_SECONDS)


def progress(*, control: tuple[int, bool], attempt: dict | None) -> str:
    if control[1]:
        return "EMERGENCY_HOLD"
    if attempt is None:
        return "AWAITING_LOCAL_APPROVAL"
    if attempt["receipt_status"] in {None, "cleanup-unverified"}:
        return "RECOVERY_REQUIRED"  # No automatic replay even after an apparent crash.
    if attempt["receipt_status"] != "exited":
        return "STOPPED" if attempt["receipt_status"] == "cancelled" else "ATTEMPT_FAILED"
    return "VERIFIED_REVIEW_DRAFT" if attempt["verified"] else "AWAITING_INDEPENDENT_VERIFICATION"


def verification_draft(
    journal: PilotJournal, repo: Path, handoff: Handoff, result_sha: str, *,
    control: tuple[int, bool], test_exit: int, test_log_sha256: str, provider_event_sha256: str,
    additional_cost_krw: int, started_at: str, ended_at: str, unresolved: tuple[str, ...] = (),
) -> dict:
    """Bind independent evidence to the exact attempt and Git result; this does not sign it."""
    digest = sha256(handoff.manifest).hexdigest()
    receipt = journal.bridge_checkpoint(digest, handoff.task.intent_fingerprint)
    if progress(control=control, attempt=receipt) != "AWAITING_INDEPENDENT_VERIFICATION":
        raise BridgeDenied("NO_SUCCESSFUL_ATTEMPT_TO_VERIFY")
    started, ended = _timestamp(started_at), _timestamp(ended_at)
    if (
        type(test_exit) is not int or test_exit != 0
        or type(additional_cost_krw) is not int or additional_cost_krw != 0
        or not _is_hex(test_log_sha256, 64) or not _is_hex(provider_event_sha256, 64)
        or ended < started or started >= _timestamp(handoff.expires_at)
        or not isinstance(unresolved, tuple) or any(type(code) is not str or code not in UNRESOLVED for code in unresolved)
        or len(set(unresolved)) != len(unresolved)
    ):
        raise BridgeDenied("TEST_OR_COST_EVIDENCE_INCOMPLETE")
    changes = inspect_changes(repo, handoff, result_sha)
    return {
        "scope": receipt["scope"], "ordinal": receipt["ordinal"], "task": digest,
        "process_receipt_sha256": receipt["process_receipt_sha256"],
        "base_sha": changes["base_sha"], "result_sha": result_sha,
        "diff_sha256": changes["diff_sha256"], "test_profile": handoff.profile, "test_exit": test_exit,
        "test_log_sha256": test_log_sha256, "provider_event_sha256": provider_event_sha256,
        "additional_cost_krw": additional_cost_krw, "source_comment_id": handoff.candidate.comment_id,
        "started_at": started.isoformat(), "ended_at": ended.isoformat(), "task_id": str(handoff.task.task_id),
        "unresolved": sorted(unresolved),
    }


def prepare_review(
    journal: PilotJournal, repo: Path, handoff: Handoff, *, control: tuple[int, bool],
) -> dict:
    """Read the scoped, signed outbox; never claim a delivery or modify ASSET DNA."""
    task_digest = sha256(handoff.manifest).hexdigest()
    receipt = journal.bridge_checkpoint(task_digest, handoff.task.intent_fingerprint)
    state = progress(control=control, attempt=receipt)
    report = {"state": state, "task_id": str(handoff.task.task_id), "source_comment_id": handoff.candidate.comment_id,
              "control_epoch": control[0], "attempt": receipt,
              "automatic_retry": False, "execution_allowed": False, "sent": 0}
    if state == "VERIFIED_REVIEW_DRAFT":
        evidence = receipt["evidence"]
        changes = inspect_changes(repo, handoff, evidence["result_sha"])
        if (
            evidence.get("diff_sha256") != changes["diff_sha256"]
            or evidence.get("test_profile") != handoff.profile
            or evidence.get("source_comment_id") != handoff.candidate.comment_id
        ):
            raise BridgeDenied("VERIFIED_EVIDENCE_OUTSIDE_HANDOFF")
        report.update(changes=changes, asset_dna_candidates=[
            {**file, "commit_sha": changes["result_sha"], "permanent_id": None} for file in changes["files"]
        ], lesson_codes=["SIGNED_SCOPE_AND_DIFF_VERIFIED", "CANDIDATES_ONLY_NO_REGISTRATION"])
    return report


def prepare_delivery_draft(
    journal: PilotJournal, repo: Path, handoff: Handoff, *, control: tuple[int, bool],
) -> dict:
    """Preview a canonical report bound to the existing signed outbox identity. No carrier."""
    review = prepare_review(journal, repo, handoff, control=control)
    if review["state"] != "VERIFIED_REVIEW_DRAFT":
        raise BridgeDenied("INDEPENDENT_APPROVAL_REQUIRED")
    attempt = review["attempt"]
    evidence = attempt["evidence"]
    changes = review["changes"]
    unresolved = evidence.get("unresolved")
    if (
        evidence.get("task_id") != str(handoff.task.task_id) or not isinstance(unresolved, list)
        or any(type(code) is not str or code not in UNRESOLVED for code in unresolved)
        or len(set(unresolved)) != len(unresolved)
    ):
        raise BridgeDenied("INCOMPLETE_SIGNED_DELIVERY_EVIDENCE")
    rows = [item for item in journal.verified_agent_outbox(read_only=True) if item["ordinal"] == attempt["ordinal"]]
    if len(rows) != 1:
        raise BridgeDenied("OUTBOX_EVIDENCE_REQUIRED")
    row = rows[0]
    if (
        row["task_digest"] != sha256(handoff.manifest).hexdigest()
        or row["source_comment_id"] != handoff.candidate.comment_id
        or row["result_sha"] != changes["result_sha"]
        or row["test_log_sha256"] != evidence["test_log_sha256"]
        or row["process_receipt_sha256"] != attempt["process_receipt_sha256"]
        or row["provider_event_sha256"] != evidence["provider_event_sha256"]
        or type(row["additional_cost_krw"]) is not int or row["additional_cost_krw"] != 0
        or type(evidence.get("test_exit")) is not int or evidence["test_exit"] != 0
    ):
        raise BridgeDenied("OUTBOX_EVIDENCE_MISMATCH")
    payload = {
        "schema": "arkaon.cursor-result/1", "task_id": review["task_id"],
        "source_comment_id": review["source_comment_id"], "base_sha": changes["base_sha"],
        "result_sha": changes["result_sha"], "diff_sha256": changes["diff_sha256"],
        "changed_files": changes["files"],
        "test": {"profile": evidence["test_profile"], "exit_code": 0, "sha256": row["test_log_sha256"]},
        "additional_cost_krw": 0, "provider_evidence_sha256": row["provider_event_sha256"],
        "unresolved": unresolved, "attempt_id": attempt["run_id"], "delivery_key": row["delivery_key"],
    }
    state = "CONFIRMED" if row["comment_id"] is not None else (
        "AWAITING_RECONCILIATION" if row["delivery_reserved"] else "DRAFT"
    )
    return {
        "state": state,
        "comment_id": row["comment_id"], "payload": payload, "payload_sha256": sha256(_encoded(payload)).hexdigest(),
        "automatic_delivery_allowed": False, "sent": 0,
    }


def prepare_rework(
    journal: PilotJournal, repo: Path, previous: Handoff, request: Candidate, *,
    control: tuple[int, bool], now: datetime, expires_at: str, local_objective: str,
) -> Handoff:
    """At most one repair proposal; an unverified, stopped or uncertain run is never replayed."""
    if (previous.prior_result is not None or previous.candidate.comment_id == request.comment_id
            or previous.candidate.task_id == request.task_id):
        raise BridgeDenied("REWORK_REQUIRES_NEW_REQUEST")
    report = prepare_review(journal, repo, previous, control=control)
    if report["state"] != "VERIFIED_REVIEW_DRAFT" or request.base_sha != report["changes"]["result_sha"]:
        raise BridgeDenied("REWORK_REQUIRES_VERIFIED_BASE")
    return prepare_handoff(request, paths=previous.task.allowed_paths, local_objective=local_objective,
                           now=now, expires_at=expires_at, profile=previous.profile, prior_result=request.base_sha)


def main() -> None:
    """Preview one candidate from a GitHub JSON response provided on stdin."""
    try:
        raw = sys.stdin.buffer.read(512 * 1024 + 1)
        if len(raw) > 512 * 1024:
            raise BridgeDenied("RESPONSE_TOO_LARGE")
        document = json.loads(raw)
        if not isinstance(document, dict):
            raise BridgeDenied("INVALID_COMMENT")
        candidate = receive_candidate(document)
    except (ValueError, UnicodeError) as error:
        sys.exit(f"Candidate refused: {error if isinstance(error, BridgeDenied) else 'INVALID_JSON'}")
    print(json.dumps({
        "state": "AWAITING_LOCAL_APPROVAL", "task_id": str(candidate.task_id),
        "source_comment_id": candidate.comment_id, "body_sha256": candidate.body_sha256,
        "base_sha": candidate.base_sha, "execution_allowed": False, "sent": 0,
    }))


if __name__ == "__main__":
    main()
