"""Keep the trial image server off the live 4183 and 4184 processes."""
from __future__ import annotations

from pathlib import Path

LIVE_PORTS = {4183, 4184, 4186}


def trial_paths(port: int, state: Path) -> tuple[Path, Path]:
    if port in LIVE_PORTS:
        raise ValueError("trial bridge cannot use a live port")
    if not 1024 <= port <= 65535:
        raise ValueError("invalid trial port")
    resolved = state.resolve()
    if resolved.name == "state" and resolved.parent.name == "ARKAON-Image-AI":
        raise ValueError("trial bridge cannot use the live image state")
    return resolved / "bridge-token.txt", resolved / "image-jobs.jsonl"
