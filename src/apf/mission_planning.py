"""Planning adapter for existing Foundry controls. Never fetches, delegates or executes."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from datetime import date
from math import isfinite
from urllib.parse import urlsplit

from .development_control import controller_capabilities, ready_queue
from .development_ledger import digest
from .development_orchestrator import TaskResult
from .domain import IntentDNA
from .external_learning import EXTERNAL_KINDS, LearningSource, plan_learning
from .intent_dna import evaluate_gate, fingerprint
from .learning_memory import LearningMemory, LessonOutcome

OBSERVATION_MODES = frozenset({"public-read", "manual-research", "fixture"})


@dataclass(frozen=True)
class KnowledgeNeed:
    key: str
    terms: tuple[str, ...]


@dataclass(frozen=True)
class SourceCitation:
    need: str
    source: LearningSource
    url: str
    observed_on: date
    license_ref: str
    content_sha256: str
    stance: str
    observation_mode: str
    published_on: date | None = None


@dataclass(frozen=True)
class MissionStep:
    key: str
    dependencies: tuple[str, ...] = ()
    needs: tuple[str, ...] = ()
    checks: tuple[str, ...] = ()
    minutes_estimate: int = 0


@dataclass(frozen=True)
class MissionOption:
    key: str
    steps: tuple[MissionStep, ...]
    cost_krw_estimate: int = 0


def _key(value: str) -> bool:
    return bool(re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", value))


def _unique(values: tuple[str, ...]) -> set[str]:
    if not all(_key(value) for value in values) or len(values) != len(set(values)):
        raise ValueError("invalid or duplicate planning key")
    return set(values)


def _provenance(
    citations: tuple[SourceCitation, ...], needs: set[str], hosts: frozenset[str], as_of: date,
) -> tuple[list[dict], dict[str, set[str]]]:
    # Keep contradictory annotations even if they refer to the same content. Same-stance
    # mirrors retain their URLs but count as one piece of evidence.
    groups: dict[tuple[str, str, str, str], list[SourceCitation]] = {}
    for row in citations:
        if not row.url.startswith("https://") or any(c.isspace() or c == "\\" for c in row.url):
            raise ValueError("source URL is not allowed")
        url = urlsplit(row.url)
        if (
            url.hostname not in hosts or url.netloc.lower() != url.hostname
            or row.source.kind not in EXTERNAL_KINDS or row.need not in needs
            or row.observation_mode not in OBSERVATION_MODES or row.stance not in {"for", "against"}
            or not re.fullmatch(r"[0-9a-f]{64}", row.content_sha256)
            or not row.license_ref.strip() or len(row.license_ref) > 160
            or any(ord(char) < 32 for char in row.license_ref)
            or row.observed_on > as_of
            or (row.published_on is not None and row.published_on > row.observed_on)
            or not _key(row.source.source_id)
            or not all(isfinite(value) and 0 <= value <= 1 for value in (
                row.source.intent_relevance, row.source.authority, row.source.license_clarity,
                row.source.recency, row.source.novelty,
            ))
        ):
            raise ValueError("source metadata is outside the planning policy")
        group = (row.need, row.content_sha256, row.stance, row.observation_mode)
        groups.setdefault(group, []).append(row)

    stances: dict[str, set[str]] = {need: set() for need in needs}
    evidence = []
    for (need, content_hash, stance, mode), rows in sorted(groups.items()):
        by_ref = {(row.source.source_id, row.url): row for row in rows}
        if any(by_ref[(row.source.source_id, row.url)] != row for row in rows):
            raise ValueError("conflicting metadata for the same source reference")
        sources = {row.source.source_id: row.source for row in by_ref.values()}
        if any(sources[row.source.source_id] != row.source for row in rows):
            raise ValueError("conflicting ranking input for the same source identity")
        ranked = plan_learning(list(sources.values()), max_sources=len(sources))
        # A contrary source still flags a conflict even when it is below the reuse rank threshold.
        if ranked or stance == "against":
            stances[need].add(stance)
        evidence.append({
            "need": need, "content_sha256": content_hash, "stance": stance, "mode": mode,
            "ranked_sources": [asdict(item) for item in ranked],
            "references": [
                {
                    "id": item.source.source_id, "kind": item.source.kind.value,
                    "url": item.url, "license": item.license_ref,
                    "observed_on": item.observed_on.isoformat(),
                    "published_on": item.published_on.isoformat() if item.published_on else None,
                }
                for _, item in sorted(by_ref.items())
            ],
        })
    return evidence, stances


def _option_card(option: MissionOption, needs: set[str], held: set[str], checks: set[str]) -> dict:
    steps = option.steps
    if not 1 <= len(steps) <= 64 or type(option.cost_krw_estimate) is not int:
        raise ValueError("invalid option size or estimate")
    if option.cost_krw_estimate < 0:
        raise ValueError("invalid cost estimate")
    keys = _unique(tuple(step.key for step in steps))
    for step in steps:
        if (
            not _unique(step.dependencies) <= keys or not _unique(step.needs) <= needs
            or not set(step.checks) <= checks
            or type(step.minutes_estimate) is not int or step.minutes_estimate < 0
        ):
            raise ValueError("invalid dependency, knowledge need, check or duration")
    graph = ready_queue([
        {"task_id": step.key, "dependencies": step.dependencies, "blocked": bool(held & set(step.needs))}
        for step in sorted(steps, key=lambda step: step.key)
    ])
    if not graph["accepted"]:
        raise ValueError("invalid mission graph: " + graph["reason"])
    paths: dict[str, tuple[int, tuple[str, ...]]] = {}
    remaining = {step.key: step for step in steps}
    while remaining:
        for key in sorted(remaining):
            step = remaining[key]
            if not set(step.dependencies) <= paths.keys():
                continue
            minutes, path = min(
                (paths[name] for name in step.dependencies),
                key=lambda item: (-item[0], item[1]),
                default=(0, ()),
            )
            paths[key] = minutes + step.minutes_estimate, (*path, key)
            del remaining[key]
    nonterminal = {name for step in steps for name in step.dependencies}
    duration, critical_path = min(
        (value for key, value in paths.items() if key not in nonterminal),
        key=lambda item: (-item[0], item[1]),
    )
    missing_checks = sorted(checks - {check for step in steps for check in step.checks})
    return {
        "key": option.key,
        "steps": [
            {"key": step.key, "dependencies": sorted(step.dependencies), "needs": sorted(step.needs),
             "checks": sorted(set(step.checks)), "minutes_estimate": step.minutes_estimate}
            for step in sorted(steps, key=lambda item: item.key)
        ],
        "dependency_state": {key: graph[key] for key in ("ready", "waiting", "held")},
        "missing_checks": missing_checks, "critical_path": list(critical_path),
        "critical_minutes_estimate": duration, "cost_krw_estimate": option.cost_krw_estimate,
    }


def plan_mission(
    dna: IntentDNA, *, domain: str, needs: tuple[KnowledgeNeed, ...],
    citations: tuple[SourceCitation, ...], options: tuple[MissionOption, ...],
    allowed_hosts: frozenset[str], as_of: date, memory: LearningMemory,
) -> dict:
    """Build a reproducible briefing from trusted inputs and untrusted citation metadata."""
    need_keys = _unique(tuple(need.key for need in needs))
    _unique(tuple(option.key for option in options))
    if not options or not domain.strip() or len(citations) > 256:
        raise ValueError("mission requires a domain, options and bounded evidence")
    for need in needs:
        if not 1 <= len(need.terms) <= 8 or any(
            not term.strip() or len(term) > 100 or any(ord(char) < 32 for char in term)
            for term in need.terms
        ):
            raise ValueError("invalid query terms")
    evidence, stances = _provenance(citations, need_keys, allowed_hosts, as_of)
    # A fixture or manually supplied summary is not direct public evidence and cannot close a gap.
    direct_for = {
        row["need"] for row in evidence
        if row["mode"] == "public-read" and row["stance"] == "for" and row["ranked_sources"]
    }
    conflicts = {key for key, values in stances.items() if values == {"for", "against"}}
    gaps = need_keys - direct_for
    brief = {
        axis: sorted(
            (
                {
                    "text": row.canonical_text.strip(),
                    "evidence_refs": sorted(map(str, row.evidence_refs)),
                    "disputed": row.disputed,
                }
                for row in dna.axes.get(axis, ())
            ),
            key=digest,
        )
        for axis in ("why", "outcome", "invariant", "constraint", "signal")
    }
    checks = {row["text"] for row in brief["signal"] if not row["disputed"] and row["text"]}
    gate = evaluate_gate(dna)
    risks = []
    if not gate.ready:
        risks.append(gate.reason)
    if any(not any(row["text"] for row in brief[axis]) for axis in ("outcome", "invariant", "constraint")):
        risks.append("GOAL_OR_CONSTRAINT_MISSING")
    if not checks:
        risks.append("SUCCESS_CRITERIA_MISSING")
    if any(row["disputed"] for axis in brief.values() for row in axis):
        risks.append("DISPUTED_BRIEF")

    cards = [_option_card(option, need_keys, gaps | conflicts, checks) for option in options]
    cards.sort(key=lambda card: (
        bool(card["dependency_state"]["held"] or card["missing_checks"]),
        card["cost_krw_estimate"], card["critical_minutes_estimate"], card["key"],
    ))
    identity = fingerprint(dna)
    lessons = memory.recall(intent_fingerprint=identity, domain=domain)
    lessons_card = [
        {"id": lesson.content_hash, "outcome": lesson.outcome.value,
         "evidence_refs": sorted(lesson.evidence_refs)}
        for lesson in lessons
    ]
    if any(lesson.outcome is LessonOutcome.FAILURE for lesson in lessons):
        risks.append("VERIFIED_FAILURE_HISTORY_REVIEW_REQUIRED")
    recommended = cards[0] if not (
        risks or gaps or conflicts or cards[0]["missing_checks"] or cards[0]["dependency_state"]["held"]
    ) else None
    return {
        "schema": "arkaon.mission-brief/1", "intent_fingerprint": identity, "domain": domain,
        "as_of": as_of.isoformat(), "brief": brief, "missing_intent_axes": list(gate.missing_critical_axes),
        "gaps": sorted(gaps), "conflicts": sorted(conflicts), "risks": risks,
        "queries": [
            {"need": need.key, "terms": list(need.terms), "allowed_hosts": sorted(allowed_hosts)}
            for need in sorted(needs, key=lambda item: item.key) if need.key in gaps | conflicts
        ],
        "citations": evidence, "reuse_candidates": lessons_card, "alternatives": cards,
        "recommendation": recommended["key"] if recommended else None,
        "existing_controls": {
            f"W{index:02}": row["existing"]
            for index, row in enumerate(controller_capabilities(), 1)
        },
        "execution_allowed": False, "cursor_called": False,
    }


def mission_context(plan: dict) -> dict:
    """Keep the original constraints/checks and content-address the expandable details."""
    brief = plan["brief"]
    return {
        "plan_sha256": digest(plan), "intent_fingerprint": plan["intent_fingerprint"],
        "brief": {axis: brief[axis] for axis in ("outcome", "invariant", "constraint", "signal")},
        "gaps": plan["gaps"], "conflicts": plan["conflicts"], "risks": plan["risks"],
        "recommendation": plan["recommendation"], "execution_allowed": False,
    }


def validation_feedback(
    plan: dict, *, option_key: str, step_key: str, result: TaskResult, evidence_sha256: str,
) -> dict:
    """Translate a check result into a review item, never a verified lesson or retry."""
    steps = next((row["steps"] for row in plan["alternatives"] if row["key"] == option_key), ())
    step = next((step for step in steps if step["key"] == step_key), None)
    if step is None or not re.fullmatch(r"[a-f0-9]{64}", evidence_sha256):
        raise ValueError("feedback must point to a planned step and evidence")
    expected_checks = set(step["checks"])
    reported_checks = set(result.checks)
    if not reported_checks <= expected_checks or result.outcome not in {"PASS", "FAIL"}:
        raise ValueError("feedback does not match the validation plan")
    complete = result.outcome == "PASS" and bool(expected_checks) and reported_checks == expected_checks
    return {
        "plan_sha256": digest(plan), "option": option_key, "step": step_key,
        "evidence_sha256": evidence_sha256, "reported_outcome": result.outcome,
        "missing_checks": sorted(expected_checks - reported_checks),
        "needs_failure_review": not complete, "independently_verified": False,
        "next_stage": "FUNDAMENTAL_REVIEW_REQUIRED", "retry_allowed": False,
    }
