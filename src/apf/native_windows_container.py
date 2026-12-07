"""Windows lowbox process boundary for the fixed, hash-pinned Native worker."""
from __future__ import annotations

import ctypes as c
import os
import subprocess
from collections.abc import Callable
from contextlib import contextmanager
from ctypes import wintypes as w
from pathlib import Path
from uuid import uuid4

from .native_supervisor_gate import NativeDenied
from .native_windows_job_probe import _ExtendedLimits

HOST_VERSION = "1.9.0-rc.1"


class _SIDAndAttributes(c.Structure):
    _fields_ = [("sid", c.c_void_p), ("attributes", w.DWORD)]


class _Groups(c.Structure):
    _fields_ = [("count", w.DWORD), ("first", _SIDAndAttributes)]


class _Caps(c.Structure):
    _fields_ = [("sid", c.c_void_p), ("caps", c.c_void_p), ("count", w.DWORD), ("reserved", w.DWORD)]


class _Startup(c.Structure):
    _fields_ = [
        ("cb", w.DWORD), ("reserved", w.LPWSTR), ("desktop", w.LPWSTR), ("title", w.LPWSTR),
        *((name, w.DWORD) for name in (
            "x", "y", "width", "height", "x_chars", "y_chars", "fill", "flags",
        )),
        ("show", w.WORD), ("reserved_bytes", w.WORD), ("reserved_data", c.c_void_p),
        ("stdin", w.HANDLE), ("stdout", w.HANDLE), ("stderr", w.HANDLE),
    ]


class _StartupEx(c.Structure):
    _fields_ = [("base", _Startup), ("attributes", c.c_void_p)]


class _Process(c.Structure):
    _fields_ = [("process", w.HANDLE), ("thread", w.HANDLE), ("pid", w.DWORD), ("tid", w.DWORD)]


def _function(dll, name, args, restype=w.BOOL):
    fn = getattr(dll, name)
    fn.argtypes, fn.restype = args, restype
    return fn


def _require(value):
    if not value:
        raise c.WinError(c.get_last_error())
    return value


def worker_exit_reason(code: int) -> str:
    stage = {
        1: "WSASTARTUP_RETURN", 2: "SOCKET_WSALASTERROR",
        3: "CONNECT_WSALASTERROR", 4: "PROBE_WAIT_WSALASTERROR",
    }.get(code >> 16)
    if stage is not None:
        return f"{stage}_{code & 0xFFFF}"
    return f"WORKER_UNVERIFIED_{code}"


def worker_environment(system_root: str, user_profile: str, local_app_data: str) -> dict[str, str]:
    return {"LOCALAPPDATA": local_app_data, "SystemRoot": system_root, "USERPROFILE": user_profile}


def fixture_acl(path: Path, sid: str, permissions: str) -> None:
    icacls = Path(os.environ["SystemRoot"]) / "System32" / "icacls.exe"
    subprocess.run([str(icacls), str(path), "/grant", f"*{sid}:{permissions}"],
                   check=True, capture_output=True, timeout=15)


def wait_for_worker(wait: Callable[[int], int], stop_requested: Callable[[], bool]) -> None:
    for _ in range(60):
        if stop_requested():
            raise NativeDenied("LOCAL_STOP_REQUESTED")
        status = wait(250)
        if status == 0:
            return
        if status != 258:  # WAIT_TIMEOUT
            raise NativeDenied(f"WORKER_WAIT_FAILED_{status}")
    raise NativeDenied("WORKER_TIMEOUT")


class WindowsContainer:
    def __init__(self) -> None:
        self.k = c.WinDLL("kernel32", use_last_error=True)
        self.a = c.WinDLL("advapi32", use_last_error=True)
        self.u = c.WinDLL("userenv", use_last_error=True)
        self.close = _function(self.k, "CloseHandle", [w.HANDLE])
        self.free_sid = _function(self.a, "FreeSid", [c.c_void_p], c.c_void_p)
        self.local_free = _function(self.k, "LocalFree", [c.c_void_p], c.c_void_p)
        self.get_info = _function(
            self.a, "GetTokenInformation", [w.HANDLE, c.c_int, c.c_void_p, w.DWORD, c.POINTER(w.DWORD)],
        )

    def _sid_string(self, sid) -> str:
        text = w.LPWSTR()
        convert = _function(self.a, "ConvertSidToStringSidW", [c.c_void_p, c.POINTER(w.LPWSTR)])
        _require(convert(sid, c.byref(text)))
        try:
            return text.value
        finally:
            self.local_free(c.cast(text, c.c_void_p))

    def _info(self, token, info):
        size = w.DWORD()
        self.get_info(token, info, None, 0, c.byref(size))
        if not size.value:
            raise c.WinError(c.get_last_error())
        data = c.create_string_buffer(size.value)
        _require(self.get_info(token, info, data, size, c.byref(size)))
        return data

    def token_sid(self, token) -> str:
        raw = self._info(token, 1)
        return self._sid_string(_SIDAndAttributes.from_buffer(raw).sid)

    def _package_access(self, token) -> int:
        # Use the actual suspended child's token against an in-memory descriptor,
        # not TokenIsLessPrivilegedAppContainer, which Win32 rejects on some builds.
        # AppContainer must grant bit 1 only; LPAC must grant bit 2 only.
        convert = _function(
            self.a, "ConvertStringSecurityDescriptorToSecurityDescriptorW",
            [w.LPCWSTR, w.DWORD, c.POINTER(c.c_void_p), c.c_void_p],
        )
        duplicate = _function(self.a, "DuplicateToken", [w.HANDLE, c.c_int, c.POINTER(w.HANDLE)])
        access_check = _function(
            self.a, "AccessCheck",
            [c.c_void_p, w.HANDLE, w.DWORD, c.c_void_p, c.c_void_p,
             c.POINTER(w.DWORD), c.POINTER(w.DWORD), c.POINTER(w.BOOL)],
        )
        descriptor, impersonation = c.c_void_p(), w.HANDLE()
        try:
            _require(convert(
                "O:SYG:SYD:(A;;0x3;;;WD)(A;;0x1;;;S-1-15-2-1)(A;;0x2;;;S-1-15-2-2)",
                1, c.byref(descriptor), None,
            ))
            _require(duplicate(token, 2, c.byref(impersonation)))  # SecurityImpersonation
            mapping = (w.DWORD * 4)()
            privileges = c.create_string_buffer(256)
            length = w.DWORD(c.sizeof(privileges))
            granted, allowed = w.DWORD(), w.BOOL()
            _require(access_check(
                descriptor, impersonation, 0x02000000, mapping, privileges,
                c.byref(length), c.byref(granted), c.byref(allowed),  # MAXIMUM_ALLOWED
            ))
            return granted.value if allowed.value else 0
        finally:
            if impersonation.value:
                self.close(impersonation)
            if descriptor.value:
                self.local_free(descriptor)

    def reject_loopback_exemption(self, profile) -> None:
        firewall = c.WinDLL("firewallapi", use_last_error=True, winmode=0x800)
        query = _function(
            firewall, "NetworkIsolationGetAppContainerConfig",
            [c.POINTER(w.DWORD), c.POINTER(c.POINTER(_SIDAndAttributes))], w.DWORD,
        )
        count, entries = w.DWORD(), c.POINTER(_SIDAndAttributes)()
        status = query(c.byref(count), c.byref(entries))
        if status:
            raise NativeDenied(f"APPCONTAINER_NETWORK_POLICY_UNAVAILABLE_{status}")
        heap = _function(self.k, "GetProcessHeap", [], w.HANDLE)()
        free = _function(self.k, "HeapFree", [w.HANDLE, w.DWORD, c.c_void_p])
        equal = _function(self.a, "EqualSid", [c.c_void_p, c.c_void_p])
        try:
            if any(equal(entries[index].sid, profile) for index in range(count.value)):
                raise NativeDenied("APPCONTAINER_LOOPBACK_EXEMPTION_FORBIDDEN")
        finally:
            for index in range(count.value):
                free(heap, 0, entries[index].sid)
            if entries:
                free(heap, 0, entries)

    def _reject_admin(self, token) -> None:
        raw = self._info(token, 2)
        head = _Groups.from_buffer(raw)
        groups = (_SIDAndAttributes * head.count).from_buffer(raw, _Groups.first.offset)
        if any(self._sid_string(group.sid) == "S-1-5-32-544" for group in groups):
            raise NativeDenied("WORKER_ADMIN_GROUP_FORBIDDEN")

    @contextmanager
    def batch_worker(self, password: str, expected_sid: str):
        """Only the fixed local account; no credential storage or fallback to caller identity."""
        token, restricted = w.HANDLE(), w.HANDLE()
        logon = _function(
            self.a, "LogonUserW",
            [w.LPCWSTR, w.LPCWSTR, w.LPCWSTR, w.DWORD, w.DWORD, c.POINTER(w.HANDLE)],
        )
        restrict = _function(
            self.a, "CreateRestrictedToken",
            [w.HANDLE, w.DWORD, w.DWORD, c.c_void_p, w.DWORD, c.c_void_p, w.DWORD, c.c_void_p,
             c.POINTER(w.HANDLE)],
        )
        try:
            _require(logon("ARKAONNativeWorkerV1", ".", password, 4, 0, c.byref(token)))
            if self.token_sid(token) != expected_sid:
                raise NativeDenied("WORKER_SID_MISMATCH")
            self._reject_admin(token)
            _require(restrict(token, 1, 0, None, 0, None, 0, None, c.byref(restricted)))
            yield restricted
        finally:
            for item in (restricted, token):
                if item.value:
                    self.close(item)

    @contextmanager
    def profile(self, name: str, *, temporary: bool = False):
        sid = c.c_void_p()
        if temporary:
            create = _function(
                self.u, "CreateAppContainerProfile",
                [w.LPCWSTR, w.LPCWSTR, w.LPCWSTR, c.c_void_p, w.DWORD, c.POINTER(c.c_void_p)], c.c_long,
            )
            status = create(name, name, "ARKAON fixed verification fixture", None, 0, c.byref(sid))
        else:
            derive = _function(
                self.u, "DeriveAppContainerSidFromAppContainerName",
                [w.LPCWSTR, c.POINTER(c.c_void_p)], c.c_long,
            )
            status = derive(name, c.byref(sid))
        if status != 0:
            raise NativeDenied(f"APPCONTAINER_PROFILE_{status & 0xFFFFFFFF:08X}")
        try:
            yield sid, self._sid_string(sid)
        finally:
            self.free_sid(sid)
            if temporary:
                delete = _function(self.u, "DeleteAppContainerProfile", [w.LPCWSTR], c.c_long)
                status = delete(name)
                if status != 0:
                    raise NativeDenied(f"TEMP_PROFILE_CLEANUP_{status & 0xFFFFFFFF:08X}")

    @contextmanager
    def _attributes(self, profile, *, lpac: bool):
        init = _function(
            self.k, "InitializeProcThreadAttributeList",
            [c.c_void_p, w.DWORD, w.DWORD, c.POINTER(c.c_size_t)],
        )
        update = _function(
            self.k, "UpdateProcThreadAttribute",
            [c.c_void_p, w.DWORD, c.c_size_t, c.c_void_p, c.c_size_t, c.c_void_p, c.c_void_p],
        )
        delete = _function(self.k, "DeleteProcThreadAttributeList", [c.c_void_p], None)
        size = c.c_size_t()
        count = 2 if lpac else 1
        init(None, count, 0, c.byref(size))
        data = c.create_string_buffer(size.value)
        _require(init(data, count, 0, c.byref(size)))
        try:
            caps = _Caps(profile, None, 0, 0)
            opt_out = w.DWORD(1)
            _require(update(data, 0, 0x20009, c.byref(caps), c.sizeof(caps), None, None))
            if lpac:
                _require(update(data, 0, 0x2000F, c.byref(opt_out), c.sizeof(opt_out), None, None))
            startup = _StartupEx()
            startup.base.cb = c.sizeof(startup)
            startup.attributes = c.cast(data, c.c_void_p)
            yield startup
        finally:
            delete(data)

    def run_fixed(
        self, helper: Path, worktree: Path, sentinel: Path, profile, *,
        worker_token=None, expected_sid: str | None = None,
        stop_requested: Callable[[], bool] = lambda: False,
    ) -> None:
        code = self._run(
            helper, worktree, "--local-work", str(sentinel), profile, lpac=True, worker_token=worker_token,
            expected_sid=expected_sid, stop_requested=stop_requested,
        )
        if code:
            raise NativeDenied(worker_exit_reason(code))

    def isolation_control(
        self, probe: Path, worktree: Path, port: int, profile, *,
        worker_token=None, expected_sid: str | None = None,
        stop_requested: Callable[[], bool] = lambda: False,
    ) -> int:
        return self._run(
            probe, worktree, "--local-network-isolation", str(port), profile, lpac=True,
            worker_token=worker_token, expected_sid=expected_sid, stop_requested=stop_requested,
        )

    def diagnostic_control(self, helper: Path, worktree: Path, port: int, *, lpac: bool) -> int:
        """One synthetic process under a fresh temporary profile, never a production task."""
        with self.profile("ARKAON.Native.Diagnostic." + uuid4().hex, temporary=True) as (sid, sid_text):
            fixture_acl(helper, sid_text, "RX")
            fixture_acl(worktree, sid_text, "(OI)(CI)(M)")
            fixture_acl(helper.parent, sid_text, "RX")
            return self._run(helper, worktree, "--local-network-diagnostics", str(port), sid, lpac=lpac)

    def _run(
        self, helper: Path, worktree: Path, argument: str, parameter: str, profile, *, lpac: bool,
        worker_token=None, expected_sid: str | None = None, stop_requested: Callable[[], bool] = lambda: False,
    ) -> int:
        if (worker_token is None) != (expected_sid is None):
            raise NativeDenied("WORKER_TOKEN_BINDING_INCOMPLETE")
        if not lpac and (worker_token is not None or argument != "--local-network-diagnostics"):
            raise NativeDenied("DIAGNOSTIC_CONTROL_ONLY")
        self.reject_loopback_exemption(profile)
        create_job = _function(self.k, "CreateJobObjectW", [c.c_void_p, w.LPCWSTR], w.HANDLE)
        set_job = _function(
            self.k, "SetInformationJobObject", [w.HANDLE, c.c_int, c.c_void_p, w.DWORD],
        )
        assign = _function(self.k, "AssignProcessToJobObject", [w.HANDLE, w.HANDLE])
        resume = _function(self.k, "ResumeThread", [w.HANDLE], w.DWORD)
        wait = _function(self.k, "WaitForSingleObject", [w.HANDLE, w.DWORD], w.DWORD)
        exit_code = _function(self.k, "GetExitCodeProcess", [w.HANDLE, c.POINTER(w.DWORD)])
        open_token = _function(self.a, "OpenProcessToken", [w.HANDLE, w.DWORD, c.POINTER(w.HANDLE)])
        args = [
            w.LPCWSTR, w.LPWSTR, c.c_void_p, c.c_void_p, w.BOOL, w.DWORD,
            c.c_void_p, w.LPCWSTR, c.POINTER(_StartupEx), c.POINTER(_Process),
        ]
        job = _require(create_job(None, None))
        info, child = _Process(), w.HANDLE()
        assigned = False
        try:
            limits = _ExtendedLimits()
            limits.basic.flags = 0x2000 | 0x8  # Kill-on-close; limit active processes to one.
            limits.basic.active = 1
            _require(set_job(job, 9, c.byref(limits), c.sizeof(limits)))
            with self._attributes(profile, lpac=lpac) as startup:
                cmd = c.create_unicode_buffer(subprocess.list2cmdline([str(helper), argument, parameter]))
                # Only this fixed PE receives arguments. No shell or inherited handles/environment.
                system = c.create_unicode_buffer(32768)
                windows_dir = _function(self.k, "GetWindowsDirectoryW", [w.LPWSTR, w.DWORD], w.DWORD)
                length = _require(windows_dir(system, len(system)))
                if length >= len(system):
                    raise NativeDenied("WINDOWS_DIRECTORY_UNAVAILABLE")
                if worker_token is None:
                    local = os.environ["LOCALAPPDATA"]
                    user = os.environ["USERPROFILE"]
                else:
                    user_path = c.create_unicode_buffer(32768)
                    size = w.DWORD(len(user_path))
                    profile_path = _function(
                        self.u, "GetUserProfileDirectoryW", [w.HANDLE, w.LPWSTR, c.POINTER(w.DWORD)],
                    )
                    _require(profile_path(worker_token, user_path, c.byref(size)))
                    user = user_path.value
                    local = str(Path(user) / "AppData" / "Local")
                variables = worker_environment(system.value, user, local)
                env = c.create_unicode_buffer("\0".join(f"{key}={value}" for key, value in variables.items()) + "\0\0")
                parameters = (
                    str(helper), cmd, None, None, False, 0x08080404, env, str(worktree),
                    c.byref(startup), c.byref(info),
                )
                if worker_token is None:
                    start = _function(self.k, "CreateProcessW", args)
                    _require(start(*parameters))
                else:
                    start = _function(self.a, "CreateProcessAsUserW", [w.HANDLE, *args])
                    _require(start(worker_token, *parameters))
            _require(assign(job, info.process))
            assigned = True
            _require(open_token(info.process, 8 | 2, c.byref(child)))  # TOKEN_QUERY | TOKEN_DUPLICATE
            raw_sid = self._info(child, 31)
            app_sid = c.c_void_p.from_buffer(raw_sid).value
            if (
                not w.DWORD.from_buffer(self._info(child, 29)).value
                or not app_sid or self._sid_string(app_sid) != self._sid_string(profile)
                or w.DWORD.from_buffer(self._info(child, 30)).value
                or self._package_access(child) != (2 if lpac else 1)
                or (expected_sid is not None and self.token_sid(child) != expected_sid)
            ):
                raise NativeDenied("CHILD_NOT_EXPECTED_CAPABILITYLESS_CONTAINER")
            if expected_sid is not None:
                self._reject_admin(child)
            if stop_requested():
                raise NativeDenied("LOCAL_STOP_REQUESTED")
            if resume(info.thread) == 0xFFFFFFFF:
                raise c.WinError(c.get_last_error())
            wait_for_worker(lambda duration: wait(info.process, duration), stop_requested)
            code = w.DWORD()
            _require(exit_code(info.process, c.byref(code)))
            return code.value
        finally:
            try:
                if info.process and not assigned:
                    terminate = _function(self.k, "TerminateProcess", [w.HANDLE, w.DWORD])
                    _require(terminate(info.process, 1))
            finally:
                self.close(job)
                if info.process:
                    wait(info.process, 5000)
                for item in (child.value, info.thread, info.process):
                    if item:
                        self.close(item)
