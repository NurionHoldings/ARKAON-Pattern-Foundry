"""Installable Windows broker for one fixed read-only Native operation."""
from __future__ import annotations

import argparse
import ctypes
import getpass
import json
import os
import re
import select
import shutil
import socket
import stat
import subprocess
import sys
from collections.abc import Callable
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
from apf.native_windows_container import (
    HOST_VERSION,
    WindowsContainer,
    fixture_acl,
    worker_environment,
    worker_exit_reason,
)
from apf.orchestrator_storage import deserialize_task_contract
from apf.remote_control import RemoteRequest, bind_native_request, verified_return
from apf.worker_runtime import ExecutionReceipt

ROOT = Path(r"C:\ProgramData\ARKAON-Native-V1")
PROFILE = "ARKAON.Native.V1.Worker"
HELPER = "sandbox-worker.exe"
PROBE = "isolation-probe.exe"
CONNECT_ACCESS_DENIED = (3 << 16) | 10013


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


def _probe_path() -> Path:
    return _helper_path().with_name(PROBE)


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
def _listener(control: Path):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        listener.settimeout(2)
        result = subprocess.run(
            [str(control), "--local-network-control", str(listener.getsockname()[1])],
            env=worker_environment(os.environ["SystemRoot"], os.environ["USERPROFILE"], os.environ["LOCALAPPDATA"]),
            capture_output=True, timeout=5, check=False,
        )
        if result.returncode:
            raise NativeDenied(f"NONISOLATED_{worker_exit_reason(result.returncode)}")
        connection, _ = listener.accept()
        connection.close()
        yield listener


def _isolation_result(exit_code: int, *, control_accepted: bool, protected_pending: bool) -> dict:
    # Only an actual prohibited connect with a working positive control counts.
    # Startup/socket errors, timeouts, an unexpected connection and silence all fail closed.
    passed = control_accepted and not protected_pending and exit_code == CONNECT_ACCESS_DENIED
    if not control_accepted:
        reason = "NORMAL_CONTROL_NOT_ACCEPTED"
    elif protected_pending or exit_code == 0:
        reason = "PROTECTED_CONNECTION_NOT_DENIED"
    else:
        reason = "CONNECT_ACCESS_DENIED" if passed else worker_exit_reason(exit_code)
    return {
        "network_policy_passed": passed,
        "control_listener_accepted": control_accepted,
        "protected_listener_pending": protected_pending,
        "protected_exit": exit_code,
        "protected_result": reason,
    }


def _verify_loopback_isolation(
    api: WindowsContainer, probe: Path, work: Path, profile, *,
    worker_token=None, expected_sid: str | None = None,
    stop_requested: Callable[[], bool] = lambda: False,
) -> dict:
    if stop_requested():
        raise NativeDenied("LOCAL_STOP_REQUESTED")
    with _listener(probe) as listener:
        code = api.isolation_control(
            probe, work, listener.getsockname()[1], profile, worker_token=worker_token,
            expected_sid=expected_sid, stop_requested=stop_requested,
        )
        pending, _, _ = select.select([listener], [], [], 0)
    return _isolation_result(code, control_accepted=True, protected_pending=bool(pending))


@dataclass(frozen=True)
class _Prepared:
    api: WindowsContainer
    helper: Path
    probe: Path
    workspace: Path
    sentinel: Path
    task: TaskContract
    profile: ctypes.c_void_p
    token: ctypes.c_void_p
    sid: str
    stop_requested: Callable[[], bool]

    def launch_once(self) -> NativeProcessReport:
        evidence = _verify_loopback_isolation(
            self.api, self.probe, self.workspace, self.profile,
            worker_token=self.token, expected_sid=self.sid, stop_requested=self.stop_requested,
        )
        if not evidence["network_policy_passed"]:
            raise NativeDenied(f"NETWORK_ISOLATION_UNVERIFIED_{evidence['protected_result']}")
        self.api.run_fixed(
            self.helper, self.workspace, self.sentinel, self.profile,
            worker_token=self.token, expected_sid=self.sid, stop_requested=self.stop_requested,
        )
        return NativeProcessReport(
            ExecutionReceipt(
                self.task.task_id, self.sid, self.task.intent_fingerprint, TaskStatus.SUCCEEDED,
                ("input.txt",), ("LOWBOX_SID", "NO_NETWORK_CAPABILITIES", "SENTINEL_READ_DENIED",
                                 "LOOPBACK_ACCESS_DENIED", "OFFLINE_FIXED_HASH"),
            ),
            _verified_output(self.workspace, self.task.intent_fingerprint),
        )


class WindowsReadOnlyHost:
    def __init__(
        self, path: Path, probe: Path, workspace: Path, sentinel: Path,
        helper_digest: str, probe_digest: str, stop_requested: Callable[[], bool],
    ) -> None:
        self.path, self.probe, self.workspace, self.sentinel = path, probe, workspace, sentinel
        self.helper_digest, self.probe_digest = helper_digest, probe_digest
        self.stop_requested = stop_requested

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
        if fingerprint(_ordinary(self.probe))[1] != self.probe_digest:
            raise NativeDenied("PINNED_NETWORK_PROBE_HASH_MISMATCH")
        _ordinary(self.sentinel)
        _verify_input(self.workspace, task.intent_fingerprint)
        if self.stop_requested():
            raise NativeDenied("LOCAL_STOP_REQUESTED")
        if not sys.stdin.isatty():
            raise NativeDenied("DIRECT_LOCAL_WORKER_AUTHENTICATION_REQUIRED")
        api = WindowsContainer()
        with api.batch_worker(getpass.getpass("Dedicated Windows Worker credential: "), worker_sid) as token, \
                api.profile(PROFILE) as (sid, _):
            yield _Prepared(api, self.path, self.probe, self.workspace, self.sentinel, task,
                            sid, token, worker_sid, self.stop_requested)


def _self_test(helper_source: Path | None = None, probe_source: Path | None = None, *, work_only: bool = False) -> dict:
    # This profile, files and ACL changes belong only to the uniquely named fixture.
    api = WindowsContainer()
    payload = b"ARKAON fixed launcher self-test\n"
    expected = sha256(payload).hexdigest()
    temp = Path(os.environ["LOCALAPPDATA"]) / "Temp"
    source = _ordinary(helper_source if helper_source is not None else _helper_path())
    with (
        TemporaryDirectory(prefix="arkaon-lowbox-", dir=temp) as directory,
        api.profile("ARKAON.Native.Fixture." + uuid4().hex, temporary=True) as (profile, sid),
    ):
        root = Path(directory)
        work, helper, sentinel = root / "work", root / HELPER, root / "outside.txt"
        work.mkdir()
        shutil.copyfile(source, helper)
        (work / "input.txt").write_bytes(payload)
        sentinel.write_bytes(b"fixture outside permission scope")
        fixture_acl(root, sid, "RX")  # Not inherited by the sentinel.
        fixture_acl(sentinel, "S-1-15-2-1", "R")  # LPAC opts out of ALL APPLICATION PACKAGES.
        fixture_acl(helper, sid, "RX")
        fixture_acl(work, sid, "(OI)(CI)(M)")
        api.run_fixed(helper, work, sentinel, profile)
        report = {
            "appcontainer_verified": True, "lpac_package_access_verified": True,
            "capability_count": 0, "all_app_packages_read_denied": True,
            "offline_work_verified": True, "output_sha256": _verified_output(work, expected),
            "network_policy_passed": False, "loopback_access_denied": False,
            "dedicated_account_verified": False, "installed": False,
        }
        if not work_only:
            probe = root / PROBE
            shutil.copyfile(_ordinary(probe_source if probe_source is not None else _probe_path()), probe)
            fixture_acl(probe, sid, "RX")
            report.update(_verify_loopback_isolation(api, probe, work, profile))
            report["loopback_access_denied"] = report["network_policy_passed"]
        return report


def _network_diagnostics(helper_source: Path | None = None) -> dict:
    """Same PE/port and minimal environment; separate disposable token controls."""
    api = WindowsContainer()
    temp = Path(os.environ["LOCALAPPDATA"]) / "Temp"
    source = _ordinary(helper_source if helper_source is not None else _probe_path())
    with TemporaryDirectory(prefix="arkaon-diag-", dir=temp) as directory, socket.socket() as listener:
        root = Path(directory)
        helper = root / PROBE
        shutil.copyfile(source, helper)
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        listener.settimeout(2)
        port = listener.getsockname()[1]
        rows = {}
        for mode in ("normal", "appcontainer", "lpac"):
            work = root / mode
            work.mkdir()
            if mode == "normal":
                result = subprocess.run(
                    [str(helper), "--local-network-diagnostics", str(port)], cwd=work,
                    env=worker_environment(os.environ["SystemRoot"], os.environ["USERPROFILE"],
                                           os.environ["LOCALAPPDATA"]),
                    check=False, capture_output=True, timeout=15,
                )
                code = result.returncode
            else:
                code = api.diagnostic_control(helper, work, port, lpac=mode == "lpac")
            row = json.loads(_bounded(work / "network-diagnostic.json", 2048))
            if row["exit"] != code:
                raise NativeDenied("DIAGNOSTIC_EXIT_MISMATCH")
            row["listener_accepted"] = False
            if row["connect"] == 0:
                accepted, _ = listener.accept()
                accepted.close()
                row["listener_accepted"] = True
            rows[mode] = row
        if not rows["normal"]["listener_accepted"]:
            raise NativeDenied("DIAGNOSTIC_NORMAL_CONTROL_FAILED")
        return {
            "probe_sha256": fingerprint(helper)[1], "rows": rows,
            "network_policy_passed": False, "installed": False,
        }


def _public_key(path: Path) -> Ed25519PublicKey:
    key = serialization.load_der_public_key(_bounded(path, 1024))
    if not isinstance(key, Ed25519PublicKey):
        raise NativeDenied("ED25519_PUBLIC_KEY_REQUIRED")
    return key


def _stop_path(zone: Path, request: UUID) -> Path:
    return zone / f"native-stop-{request}"


def _write_stop_request(zone: Path, journal: NativeJournal, request: UUID) -> dict:
    if str(request) not in journal.pending_recovery():
        raise NativeDenied("NO_RESERVED_NATIVE_ATTEMPT_TO_STOP")
    try:
        with _stop_path(zone, request).open("xb"):
            pass
    except FileExistsError:
        _ordinary(_stop_path(zone, request))
    return {"request": str(request), "stop_requested": True, "completion_confirmed": False, "sent": 0}


def _control_action(action: str, journal: NativeJournal) -> dict:
    if action == "control-status":
        return {"operation": "ARK-RC-10", **journal.control_snapshot(), "sent": 0}
    if not sys.stdin.isatty():
        raise NativeDenied("DIRECT_LOCAL_CONTROL_AUTHENTICATION_REQUIRED")
    if action == "emergency-hold":
        if input("Type HOLD to block new work and request Job stops: ") != "HOLD":
            raise NativeDenied("LOCAL_CONTROL_CONFIRMATION_REQUIRED")
        return {"operation": "ARK-RC-09", **journal.enter_hold(), "sent": 0}
    epoch, halted = journal.control_state()
    if not halted or input(f"Type REVIEWED {epoch} to allow only new work: ") != f"REVIEWED {epoch}":
        raise NativeDenied("LOCAL_CONTROL_CONFIRMATION_REQUIRED")
    return {"operation": "ARK-RC-09", **journal.approve_new_work(epoch), "sent": 0}


def _production(action: str, request: UUID | None = None) -> dict:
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
    if action in {"emergency-hold", "approve-new-work", "control-status"}:
        return _control_action(action, journal)
    if action == "recover":
        return {"pending_recovery": journal.pending_recovery(), "automatically_restarted": 0}
    if action == "stop" and request is not None:
        return _write_stop_request(zone, journal, request)
    if action == "outbox":
        if request is not None:
            return verified_return(journal, request)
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
        scope["policy_digest"], datetime.fromisoformat(scope["expires"]), scope.get("control_epoch"),
    )
    if consent.worker_sid != settings["worker_sid"]:
        raise NativeDenied("PROTECTED_WORKER_NOT_REGISTERED")
    if (task.approval_ref or "").startswith("rc-v1:") or "remote" in envelope:
        remote = envelope["remote"]
        bind_native_request(
            RemoteRequest(**remote["intake"]), latest_comment=remote["observed_comment"], task=task,
            consent=consent, observed_repo=settings["repository"], observed_branch=settings["branch"],
            observed_head=settings["head"],
        )
    work = _ordinary(ROOT / "workspace" / str(consent.request), directory=True)
    marker = _stop_path(zone, consent.request)
    epoch, halted = journal.control_state()
    if halted:
        raise NativeDenied("NATIVE_EMERGENCY_HOLD")
    host = WindowsReadOnlyHost(
        _helper_path(), _probe_path(), work, zone / "deny.probe", settings["helper_sha256"], settings["probe_sha256"],
        lambda: journal.control_state() != (epoch, False) or marker.exists() or marker.is_symlink(),
    )
    receipt = journal.dispatch(
        task, consent, bytes.fromhex(envelope["signature"]), observed_head=settings["head"], worktree=work,
        host=host,
    )
    return {"request": str(consent.request), "result": receipt.status.value, "sent": 0}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", action="version", version=HOST_VERSION)
    parser.add_argument(
        "action", choices=("self-test", "worker-self-test", "network-diagnostics", "dispatch", "recover",
                           "stop", "verify", "outbox", "emergency-hold", "approve-new-work", "control-status"),
    )
    parser.add_argument("--request", type=UUID)
    args = parser.parse_args()
    if (args.action == "stop" and args.request is None) or (
        args.request is not None and args.action not in {"stop", "outbox"}
    ):
        parser.error("--request is required for stop and optional for outbox only")
    try:
        if args.action in {"self-test", "worker-self-test"}:
            result = _self_test(work_only=args.action == "worker-self-test")
        elif args.action == "network-diagnostics":
            result = _network_diagnostics()
        else:
            result = _production(args.action, args.request)
        print(json.dumps(result, sort_keys=True), flush=True)
        if args.action == "self-test" and not result["network_policy_passed"]:
            parser.exit(1, f"Native isolation unverified: {result['protected_result']}\n")
    except (OSError, RuntimeError, ValueError, KeyError, subprocess.SubprocessError) as error:
        parser.exit(1, f"Native host refused: {error}\n")


if __name__ == "__main__":
    main()
