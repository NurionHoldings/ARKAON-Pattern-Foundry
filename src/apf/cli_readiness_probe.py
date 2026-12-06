"""Local, non-generative Cursor CLI observations. Not a task executor."""
from __future__ import annotations

import json
import os
import re
import subprocess
from argparse import ArgumentParser
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

from apf.development_executor import CURSOR_PROBE
from apf.development_relay import empty_queue, parse_blocks
from apf.development_watch import plan_watch
from apf.supervisor_activation import BRANCH, MODELS, REPOSITORY

ISSUE_URL = f"https://api.github.com/repos/{REPOSITORY}/issues/191"
CHECKS = (
    ("version", ("--version",)),
    ("status", ("status", "--format", "json")),
    ("models", ("models",)),
)
TIMEOUT_SECONDS = 15
_ENV_KEYS = (
    "SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "USERPROFILE", "APPDATA",
    "LOCALAPPDATA", "HOME", "HOMEDRIVE", "HOMEPATH", "TEMP", "TMP", "LANG",
)


def _installed_bundle() -> tuple[Path, Path]:
    # Use the installed package's node/index entry shown in the official Windows
    # shim. Do not run its launcher, which may promote a staged installation.
    if os.name != "nt":
        raise OSError("the installed Windows Cursor CLI is required")
    root = Path(os.environ["LOCALAPPDATA"]).resolve() / "cursor-agent" / "versions"
    version = CURSOR_PROBE["official_cli_version"]
    bundle = root / version
    node, entry = bundle / "node.exe", bundle / "index.js"
    if (
        bundle.resolve() != bundle or not node.is_file() or not entry.is_file()
        or node.resolve() != node or entry.resolve() != entry
    ):
        raise OSError("the observed Cursor CLI bundle is not installed")
    return node, entry


def _sanitize(kind: str, stdout: bytes) -> dict:
    text = stdout.decode("utf-8")
    if kind == "version":
        version = text.strip()
        if not re.fullmatch(r"\d{4}\.\d{1,2}\.\d{1,2}(?:-\d{2}-\d{2}-\d{2})?-[0-9a-f]{7,40}", version):
            raise ValueError("version output not recognized")
        return {"version": version}
    if kind == "status":
        status = json.loads(text)
        if not isinstance(status, dict) or type(status.get("isAuthenticated")) is not bool:
            raise ValueError("auth status not recognized")
        return {"authenticated": status["isAuthenticated"]}
    if kind != "models":
        raise ValueError("unknown check")
    models = sorted(
        model for model in MODELS if re.search(rf"(?m)^[ \t]*{re.escape(model)}(?=\s|:|$)", text)
    )
    return {"gpt_62_models": models}


def _digest(fields: dict) -> str:
    return sha256(json.dumps(fields, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def probe_cli() -> dict:
    """Run only the three preset status queries from a fresh non-repository directory."""
    try:
        node, entry = _installed_bundle()
    except (KeyError, OSError):
        return {"checks": [], "error": "installed CLI unavailable", "cursor_called": False}
    env = {key: os.environ[key] for key in _ENV_KEYS if key in os.environ}
    checks = []
    with TemporaryDirectory(prefix="asv-cli-readiness-") as directory:
        for kind, args in CHECKS:
            started = monotonic()
            fields = {}
            try:
                process = subprocess.run(
                    [str(node), str(entry), *args],
                    cwd=directory, env=env, stdin=subprocess.DEVNULL,
                    capture_output=True, timeout=TIMEOUT_SECONDS, check=False,
                )
                code = process.returncode
                status = "exit-error"
                if code == 0:
                    try:
                        fields = _sanitize(kind, process.stdout)
                        status = "ok"
                    except (TypeError, ValueError):
                        status = "unrecognized-output"
            except subprocess.TimeoutExpired:
                status, code = "timeout", None
            except OSError:
                status, code = "launch-error", None
            checks.append({
                "check": kind, "status": status, "exit_code": code,
                "timeout_seconds": TIMEOUT_SECONDS, "elapsed_ms": round((monotonic() - started) * 1000),
                "sanitized_stdout": fields,
                "sanitized_stdout_sha256": _digest(fields) if status == "ok" else None,
            })
    return {"checks": checks, "cursor_called": False, "generation_allowed": False}


def verify_cli_observations(probe: dict) -> dict:
    """Check the redacted outputs, separately from subprocess exit status."""
    ready = False
    try:
        rows = probe["checks"]
        if [row["check"] for row in rows] == [kind for kind, _ in CHECKS] and all(
            row["status"] == "ok" and type(row["exit_code"]) is int and row["exit_code"] == 0
            and _digest(row["sanitized_stdout"]) == row["sanitized_stdout_sha256"] for row in rows
        ):
            version, status, models = (row["sanitized_stdout"] for row in rows)
            listed = models["gpt_62_models"]
            ready = (
                version == {"version": CURSOR_PROBE["official_cli_version"]}
                and set(status) == {"authenticated"} and status["authenticated"] is True
                and set(models) == {"gpt_62_models"} and isinstance(listed, list)
                and all(model in MODELS for model in listed) and MODELS[0] in listed
            )
    except (AttributeError, KeyError, TypeError, ValueError):
        pass
    return {
        "non_generative_readiness": ready,
        "usage_or_cost_verified": False,
        "execution_allowed": False,
        "cursor_called": False,
    }


def _read_comment(comment_id: int) -> dict:
    if type(comment_id) is not int or comment_id <= 0:
        raise RuntimeError("invalid GitHub comment ID")
    try:
        result = subprocess.run(
            ["gh", "api", "--hostname", "github.com", "--method", "GET",
             f"repos/{REPOSITORY}/issues/comments/{comment_id}"],
            cwd=Path(__file__).resolve().parents[2], stdin=subprocess.DEVNULL,
            capture_output=True, check=True, timeout=30,
        )
        item = json.loads(result.stdout)
        if item["id"] != comment_id or item["issue_url"] != ISSUE_URL or not isinstance(item["body"], str):
            raise ValueError("unexpected response")
        return {"id": comment_id, "body": item["body"]}
    except (OSError, KeyError, TypeError, ValueError, subprocess.SubprocessError):
        raise RuntimeError("could not read the comment from Foundry issue 191") from None


def readiness_report(comment_id: int) -> dict:
    """Replay the receive-only planner in memory; no operational watcher or GitHub write."""
    comment = _read_comment(comment_id)
    blocks = parse_blocks(comment["body"])
    if len(blocks) != 1:
        raise RuntimeError("no unambiguous GitHub request for this comment")
    request = blocks[0]
    if (
        request.get("_duplicate") or request.get("state") not in {"TASK_REQUEST", "NEXT_TASK"}
        or request.get("repository") != REPOSITORY or request.get("branch") != BRANCH
        or request.get("cursor_auto_execute") not in {None, "false"}
        or request.get("budget_limit") not in {None, "0", "0원"}
        or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,127}", request.get("task_id", ""))
    ):
        raise RuntimeError("the request is outside the read-only diagnostic scope")
    queue = empty_queue()
    queue["watermark_set"] = True
    actions = plan_watch([comment], queue, [], datetime.now(timezone.utc), receive_only=True)
    if len(actions) != 1 or actions[0]["kind"] != "waiting":
        raise RuntimeError("the watcher planner did not receive the request")
    probe = probe_cli()
    return {
        "state": "REVIEW_REQUEST",
        "type": "non-generative-cli-readiness",
        "task_id": actions[0]["task_id"],
        "source_comment_id": comment_id,
        "isolated_watcher_receive": "waiting",
        "probe": probe,
        "verification": verify_cli_observations(probe),
    }


def main() -> None:
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("comment_id", type=int)
    args = parser.parse_args()
    try:
        report = readiness_report(args.comment_id)
    except RuntimeError as error:
        parser.exit(1, f"{error}\n")
    print(json.dumps(report), flush=True)


if __name__ == "__main__":
    main()
