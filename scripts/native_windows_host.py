"""Installable Windows broker for one fixed read-only Native operation."""
from __future__ import annotations

import argparse
import ctypes
import getpass
import json
import os
import re
import shutil
import socket
import stat
import subprocess
import sys
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID, uuid4

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from apf.asset_dna import fingerprint, reparse_or_symlink
from apf.development_orchestrator import TaskContract, TaskKind, TaskStatus
from apf.execution_sandbox import ExecutionSandboxPolicy
from apf.native_supervisor_gate import (
    NativeConsent,
    NativeDenied,
    NativeJournal,
    NativeProcessReport,
)
from apf.native_windows_container import WindowsContainer
from apf.orchestrator_storage import deserialize_task_contract
from apf.worker_runtime import ExecutionReceipt

ROOT = Path(r"C:\ProgramData\ARKAON-Native-V1")
PROFILE = "ARKAON.Native.V1.Worker"
HELPER = "sandbox-worker.exe"


def _ordinary(path: Path, *, directory: bool = False) -> Path:
    if ".." in path.parts or any(reparse_or_symlink(item.lstat()) for item in (path, *path.parents)):
        raise NativeDenied("REPARSE_PATH_REJECTED")
    mode = path.stat().st_mode
    if not (stat.S_ISDIR(mode) if directory else stat.S_ISREG(mode)):
        raise NativeDenied("UNEXPECTED_PATH_TYPE")
    return path


def _bounded(path: Path, limit: int) -> bytes:
    with _ordinary(path).open("rb") as stream:
        body = stream.read(limit + 1)
    if len(body) > limit:
        raise NativeDenied("INPUT_TOO_LARGE")
    return body


def _helper_path() -> Path:
    binary = Path(sys.executable) if getattr(sys, "frozen", False) else Path(__file__)
    return binary.with_name(HELPER)


def _windows_bin(name: str) -> Path:
    return Path(os.environ["SystemRoot"]) / "System32" / name


def _verify_input(worktree: Path, expected: str) -> None:
    actual = sha256(_bounded(worktree / "input.txt", 1024 * 1024)).hexdigest()
    if actual != expected:
        raise NativeDenied("INPUT_DOES_NOT_MATCH_SIGNED_CONTRACT")
    if {entry.name for entry in worktree.iterdir()} != {"input.txt"}:
        raise NativeDenied("WORKSPACE_IS_NOT_FRESH_SINGLE_INPUT")


def _verified_output(worktree: Path, expected: str) -> str:
    result = _bounded(worktree / "result.txt", 64)
    if result != expected.encode("ascii"):
        raise NativeDenied("WORKER_OUTPUT_MISMATCH")
    return sha256(result).hexdigest()


@contextmanager
def _listener():
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        listener.settimeout(2)
        with socket.create_connection(listener.getsockname(), timeout=2):
            connection, _ = listener.accept()
            connection.close()
        yield listener.getsockname()[1]


@dataclass(frozen=True)
class _Prepared:
    api: WindowsContainer
    helper: Path
    workspace: Path
    sentinel: Path
    port: int
    task: TaskContract
    profile: ctypes.c_void_p
    token: ctypes.c_void_p
    sid: str

    def launch_once(self) -> NativeProcessReport:
        self.api.run_fixed(
            self.helper, self.workspace, self.sentinel, self.port, self.profile,
            worker_token=self.token, expected_sid=self.sid,
        )
        return NativeProcessReport(
            ExecutionReceipt(
                self.task.task_id, self.sid, self.task.intent_fingerprint, TaskStatus.SUCCEEDED,
                ("input.txt",), ("LOWBOX_SID", "NO_NETWORK_CAPABILITIES", "SENTINEL_READ_DENIED",
                                 "LOOPBACK_ACCESS_DENIED", "FIXED_HASH"),
            ),
            _verified_output(self.workspace, self.task.intent_fingerprint),
        )


class WindowsReadOnlyHost:
    def __init__(self, path: Path, workspace: Path, sentinel: Path, helper_digest: str) -> None:
        self.path, self.workspace, self.sentinel, self.helper_digest = path, workspace, sentinel, helper_digest

    @contextmanager
    def prepare(self, task: TaskContract, policy: ExecutionSandboxPolicy, *, worker_sid: str, head: str):
        if (
            task.kind != TaskKind.ANALYZE or policy.allowed_paths != ("input.txt",)
            or policy.allowed_operations != ("READ_WORKTREE",) or policy.network_enabled
            or Path(policy.worktree_root) != self.workspace
            or not re.fullmatch(r"[a-f0-9]{64}", task.intent_fingerprint)
        ):
            raise NativeDenied("ONLY_FIXED_READ_ONLY_ANALYSIS_ALLOWED")
        if fingerprint(_ordinary(self.path))[1] != self.helper_digest:
            raise NativeDenied("PINNED_WORKER_HASH_MISMATCH")
        _ordinary(self.sentinel)
        _verify_input(self.workspace, task.intent_fingerprint)
        if not sys.stdin.isatty():
            raise NativeDenied("DIRECT_LOCAL_WORKER_AUTHENTICATION_REQUIRED")
        api = WindowsContainer()
        with api.batch_worker(getpass.getpass("Dedicated Windows Worker credential: "), worker_sid) as token, \
                api.profile(PROFILE) as (sid, _), _listener() as port:
            yield _Prepared(api, self.path, self.workspace, self.sentinel, port, task, sid, token, worker_sid)


def _fixture_acl(path: Path, sid: str, permissions: str) -> None:
    subprocess.run(
        [str(_windows_bin("icacls.exe")), str(path), "/grant", f"*{sid}:{permissions}"],
        check=True, capture_output=True, timeout=15,
    )


def _self_test(helper_source: Path | None = None) -> dict:
    # This profile, files and ACL changes belong only to the uniquely named fixture.
    api = WindowsContainer()
    payload = b"ARKAON fixed launcher self-test\n"
    expected = sha256(payload).hexdigest()
    temp = Path(os.environ["LOCALAPPDATA"]) / "Temp"
    with (
        TemporaryDirectory(prefix="arkaon-lowbox-", dir=temp) as directory,
        api.profile("ARKAON.Native.Fixture." + uuid4().hex, temporary=True) as (profile, sid),
        _listener() as port,
    ):
        root = Path(directory)
        work, helper, sentinel = root / "work", root / HELPER, root / "outside.txt"
        work.mkdir()
        shutil.copyfile(helper_source if helper_source is not None else _helper_path(), helper)
        (work / "input.txt").write_bytes(payload)
        sentinel.write_bytes(b"fixture outside permission scope")
        _fixture_acl(root, sid, "RX")  # Not inherited by the sentinel.
        _fixture_acl(sentinel, "S-1-15-2-1", "R")  # LPAC opts out of ALL APPLICATION PACKAGES.
        _fixture_acl(helper, sid, "RX")
        _fixture_acl(work, sid, "(OI)(CI)(M)")
        api.run_fixed(helper, work, sentinel, port, profile)
        return {
            "appcontainer_verified": True, "capability_count": 0, "all_app_packages_read_denied": True,
            "loopback_access_denied": True, "output_sha256": _verified_output(work, expected),
            "dedicated_account_verified": False, "installed": False,
        }


def _public_key(path: Path) -> Ed25519PublicKey:
    key = serialization.load_der_public_key(_bounded(path, 1024))
    if not isinstance(key, Ed25519PublicKey):
        raise NativeDenied("ED25519_PUBLIC_KEY_REQUIRED")
    return key


def _production(action: str) -> dict:
    if not getattr(sys, "frozen", False) or _helper_path() != ROOT / "program" / "host" / HELPER:
        raise NativeDenied("PROTECTED_INSTALLATION_REQUIRED")
    shell = ctypes.WinDLL("shell32", winmode=0x800)
    if not shell.IsUserAnAdmin():
        raise NativeDenied("PROTECTED_BROKER_TOKEN_REQUIRED")
    zone = _ordinary(ROOT / "protected", directory=True)
    settings = json.loads(_bounded(zone / "native-settings.json", 4096))
    database = zone / "native-attempts.sqlite"
    if database.exists() or database.is_symlink():
        _ordinary(database)
    journal = NativeJournal(
        database, owner=_public_key(zone / "owner.der"), verifier=_public_key(zone / "verifier.der"),
    )
    if action == "recover":
        return {"pending_recovery": journal.pending_recovery(), "automatically_restarted": 0}
    if action == "outbox":
        return {"verified": journal.outbox(), "sent": 0}
    if action == "verify":
        record = json.loads(_bounded(zone / "native-verification.json", 4096))
        journal.verify_result(UUID(record["request"]), record["test_log_sha256"], bytes.fromhex(record["signature"]))
        return {"verified": True, "sent": 0}

    envelope = json.loads(_bounded(zone / "native-request.json", 128 * 1024))
    task = deserialize_task_contract(envelope["contract"])
    scope = envelope["scope"]
    consent = NativeConsent(
        UUID(scope["request"]), scope["head"], scope["task_digest"], scope["worker_sid"],
        scope["policy_digest"], datetime.fromisoformat(scope["expires"]),
    )
    if consent.worker_sid != settings["worker_sid"]:
        raise NativeDenied("PROTECTED_WORKER_NOT_REGISTERED")
    work = _ordinary(ROOT / "workspace" / str(consent.request), directory=True)
    host = WindowsReadOnlyHost(_helper_path(), work, zone / "deny.probe", settings["helper_sha256"])
    receipt = journal.dispatch(
        task, consent, bytes.fromhex(envelope["signature"]), observed_head=settings["head"], worktree=work,
        host=host,
    )
    return {"request": str(consent.request), "result": receipt.status.value, "sent": 0}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("self-test", "dispatch", "recover", "verify", "outbox"))
    args = parser.parse_args()
    try:
        result = _self_test() if args.action == "self-test" else _production(args.action)
        print(json.dumps(result, sort_keys=True))
    except (OSError, RuntimeError, ValueError, KeyError, subprocess.SubprocessError) as error:
        parser.exit(1, f"Native host refused: {error}\n")


if __name__ == "__main__":
    main()
