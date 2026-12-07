"""Codex review adapter: inert drafts and bounded JSONL evidence, never dispatch."""
from dataclasses import dataclass
from hashlib import sha256
import json
import re

MODEL = "gpt-6.1-sol"  # observed successful operator test; not an entitlement guarantee
MAX_LOG = 2 * 1024 * 1024

@dataclass(frozen=True)
class ReviewDraft:
    manifest: bytes
    digest: str
    execution_allowed: bool = False

def prepare_review(handoff, *, model=MODEL):
    """Reuse Bridge provenance, but bind provider and review-only purpose separately."""
    if model != MODEL:
        raise ValueError("MODEL_NOT_VALIDATED")
    paths = handoff.task.allowed_paths
    if not 1 <= len(paths) <= 4 or any(
        not re.fullmatch(r"(?:src/apf|tests)/[a-zA-Z0-9_/-]+\.py", p)
        or any(x in ("", ".", "..") for x in p.split("/")) for p in paths
    ) or len({p.casefold() for p in paths}) != len(paths):
        raise ValueError("NARROW_SCOPE_REQUIRED")
    objective = handoff.task.objective if hasattr(handoff.task, "objective") else None
    # Use the existing manifest rather than relying on a TaskContract field name.
    original = json.loads(handoff.manifest)
    objective = original["instructions"]
    if not isinstance(objective, str) or not 1 <= len(objective.strip()) <= 1200:
        raise ValueError("NARROW_OBJECTIVE_REQUIRED")
    payload = dict(schema="arkaon.codex-review/1", provider="codex-chatgpt",
                   model=model, base_sha=handoff.candidate.base_sha,
                   source_comment_id=handoff.candidate.comment_id,
                   parent_manifest_sha256=sha256(handoff.manifest).hexdigest(),
                   expires_at=handoff.expires_at, paths=list(paths),
                   objective=objective, sandbox="read-only",
                   additional_cost_limit_krw=0, execution_allowed=False)
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return ReviewDraft(raw, sha256(raw).hexdigest())

def parse_evidence(raw: bytes, *, exit_code: int):
    """Untrusted CLI output is observational, never independent test evidence."""
    if not isinstance(raw, bytes) or len(raw) > MAX_LOG:
        raise ValueError("LOG_LIMIT")
    thread = None
    started = completed = failed = False
    usage = None
    for line in raw.splitlines():
        row = json.loads(line)
        if not isinstance(row, dict):
            raise ValueError("INVALID_EVENT")
        kind = row.get("type")
        if completed or failed:
            raise ValueError("EVENT_AFTER_TERMINAL")
        if kind == "thread.started":
            if thread is not None or started:
                raise ValueError("DUPLICATE_THREAD")
            thread = row.get("thread_id")
            if not isinstance(thread, str) or not thread or len(thread) > 128:
                raise ValueError("INVALID_THREAD")
        elif kind == "turn.started":
            if thread is None or started:
                raise ValueError("INVALID_START")
            started = True
        elif kind == "turn.completed":
            if not started:
                raise ValueError("INVALID_COMPLETION")
            usage = row.get("usage")
            if not isinstance(usage, dict):
                raise ValueError("MISSING_USAGE")
            keys = ("input_tokens", "cached_input_tokens", "output_tokens")
            if any(type(usage.get(k)) is not int or usage[k] < 0 for k in keys):
                raise ValueError("INVALID_USAGE")
            if usage["cached_input_tokens"] > usage["input_tokens"]:
                raise ValueError("INVALID_CACHE_USAGE")
            usage = {k: usage[k] for k in keys}
            completed = True
        elif kind in ("error", "turn.failed"):
            # error may precede turn.failed; terminal only on turn.failed
            if kind == "turn.failed":
                failed = True
            else:
                exit_code = -1
    return dict(status="REPORTED_COMPLETE" if completed and exit_code == 0 else "UNCONFIRMED",
                usage=usage, log_sha256=sha256(raw).hexdigest(),
                actual_cost_krw=None, independently_verified=False, execution_allowed=False)

def authority_boundary():
    """Existing Cursor-specific signed model/pool cannot authorize Codex."""
    return dict(status="PROVIDER_SCOPE_REQUIRED", execution_allowed=False,
                additional_cost_limit_krw=0, reuse_cursor_execution_approval=False)
