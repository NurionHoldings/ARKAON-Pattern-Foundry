"""Fitting handover gate.

The working engine is the 2D canvas compositor. The generative engine stays
on hold until commercial rights, GPU checks, and local weights are verified.
This module does not run a generative model and does not edit the education ledger.
"""

from __future__ import annotations

import json
from pathlib import Path

HANDOVER_ROOT = Path(__file__).resolve().parents[2] / "handover" / "fitting"
ACTIVE_ENGINE = "canvas-2d-v1"
ADVANCED_ENGINE = "generative-vton-v1"


class FittingHold(ValueError):
    pass


def load_contract() -> dict[str, object]:
    path = HANDOVER_ROOT / "spec" / "fitting-engine-contract.json"
    contract = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(contract, dict):
        raise FittingHold("fitting contract must be an object")
    return contract


def handover_status() -> dict[str, object]:
    contract = load_contract()
    source = HANDOVER_ROOT / "source" / "js"
    required = ("tryon.mjs", "tryon-model.mjs", "tryon-engine.mjs")
    missing = [name for name in required if not (source / name).is_file()]
    spec = HANDOVER_ROOT / "spec" / "FITTING-ENGINE-SPEC.md"
    return {
        "activeEngine": ACTIVE_ENGINE,
        "advancedEngine": ADVANCED_ENGINE,
        "advancedReady": False,
        "generationReported": False,
        "educationLedgerChanged": False,
        "photoLeavesDevice": False,
        "sourcePresent": not missing,
        "specPresent": spec.is_file(),
        "missingSource": missing,
        "blockers": list(contract.get("blockers", [])),
    }


def assert_active_engine(engine: str = ACTIVE_ENGINE) -> str:
    if engine != ACTIVE_ENGINE:
        raise FittingHold("GENERATIVE_ENGINE_HOLD")
    status = handover_status()
    if status["generationReported"] is not False or status["educationLedgerChanged"] is not False:
        raise FittingHold("fitting handover contract was altered")
    if not status["sourcePresent"] or not status["specPresent"]:
        raise FittingHold("fitting source or spec is missing")
    return ACTIVE_ENGINE
