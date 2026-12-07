"""Fixed Windows process-tree teardown fixture, never a production Worker launcher."""
from __future__ import annotations

import ctypes
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from ctypes import wintypes
from threading import Event
from time import monotonic


class _BasicLimits(ctypes.Structure):
    _fields_ = [
        ("process_time", ctypes.c_longlong), ("job_time", ctypes.c_longlong),
        ("flags", wintypes.DWORD), ("min_ws", ctypes.c_size_t), ("max_ws", ctypes.c_size_t),
        ("active", wintypes.DWORD), ("affinity", ctypes.c_size_t),
        ("priority", wintypes.DWORD), ("scheduling", wintypes.DWORD),
    ]


class _ExtendedLimits(ctypes.Structure):
    _fields_ = [
        ("basic", _BasicLimits), ("io", ctypes.c_ulonglong * 6), ("memory", ctypes.c_size_t * 4),
    ]


def _wait_for_fixture_stop(wait, cancel: Event, timeout_ms: int) -> str:
    deadline = monotonic() + timeout_ms / 1000
    while True:
        if cancel.is_set():
            return "cancelled"
        remaining = deadline - monotonic()
        if remaining <= 0:
            return "timeout"
        result = wait(max(1, min(50, round(remaining * 1000))))
        if result == 0:
            return "exited"
        if result != 258:
            raise OSError("FIXTURE_WAIT_FAILED")


def verify_job_teardown() -> dict:
    """Prove process lifetime control only; the caller and children have the same token."""
    evidence = exercise_job_control("cancelled")
    return {key: evidence[key] for key in ("job_tree_terminated", "token_isolation_verified")}


def exercise_job_control(mode: str) -> dict:
    """Run only a fixed benign Python fixture; this has no external-command interface."""
    if sys.platform != "win32":
        raise OSError("WINDOWS_REQUIRED")
    if mode not in {"cancelled", "timeout", "exited"}:
        raise ValueError("UNSUPPORTED_JOB_FIXTURE_MODE")
    handle, dword, boolean, pointer = wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL, wintypes.LPVOID
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    for name, args, restype in (
        ("CreateJobObjectW", [pointer, wintypes.LPCWSTR], handle),
        ("SetInformationJobObject", [handle, ctypes.c_int, pointer, dword], boolean),
        ("OpenProcess", [dword, boolean, dword], handle),
        ("AssignProcessToJobObject", [handle, handle], boolean),
        ("IsProcessInJob", [handle, handle, ctypes.POINTER(boolean)], boolean),
        ("WaitForSingleObject", [handle, dword], dword),
        ("GetProcessTimes", [handle, *([ctypes.POINTER(wintypes.FILETIME)] * 4)], boolean),
        ("GetExitCodeProcess", [handle, ctypes.POINTER(dword)], boolean),
        ("CloseHandle", [handle], boolean),
    ):
        function = getattr(kernel, name)
        function.argtypes, function.restype = args, restype

    def checked(value):
        if not value:
            raise ctypes.WinError(ctypes.get_last_error())
        return value

    def member(process, job):
        result = boolean()
        checked(kernel.IsProcessInJob(process, job, ctypes.byref(result)))
        return bool(result.value)

    def creation_time(process):
        created, exited, kernel_time, user_time = (wintypes.FILETIME() for _ in range(4))
        checked(kernel.GetProcessTimes(process, ctypes.byref(created), ctypes.byref(exited),
                                       ctypes.byref(kernel_time), ctypes.byref(user_time)))
        return (created.dwHighDateTime << 32) | created.dwLowDateTime

    def exit_code(process):
        status = dword()
        checked(kernel.GetExitCodeProcess(process, ctypes.byref(status)))
        return status.value

    fixture = (
        "import subprocess,sys,time;"
        "input();"
        "child=subprocess.Popen([sys.executable,'-I','-S','-c','import time; time.sleep(10)'],"
        "stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL);"
        "print(child.pid,flush=True);input()"
    )
    job = checked(kernel.CreateJobObjectW(None, None))
    parent = parent_handle = child_handle = None
    try:
        limits = _ExtendedLimits()
        limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        checked(kernel.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)))
        with subprocess.Popen(
            [sys.executable, "-I", "-S", "-c", fixture], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
        ) as process:
            parent = process
            parent_handle = checked(kernel.OpenProcess(0x101101, False, parent.pid))
            checked(kernel.AssignProcessToJobObject(job, parent_handle))
            parent.stdin.write(b"start fixture\n")
            parent.stdin.flush()
            with ThreadPoolExecutor(max_workers=1) as pool:
                try:
                    child_pid = int(pool.submit(parent.stdout.readline).result(timeout=8))
                except Exception:
                    checked(kernel.CloseHandle(job))
                    job = None
                    raise
            child_handle = checked(kernel.OpenProcess(0x101000, False, child_pid))
            processes = (parent_handle, child_handle)
            if not all(member(item, job) and kernel.WaitForSingleObject(item, 0) == 258 for item in processes):
                raise OSError("FIXTURE_PROCESSES_NOT_ACTIVE_IN_JOB")
            identities = [
                {"pid": pid, "created_filetime": creation_time(item)}
                for pid, item in zip((parent.pid, child_pid), processes)
            ]
            started = monotonic()
            cancel = Event()
            if mode == "exited":
                parent.stdin.write(b"finish parent\n")
                parent.stdin.flush()
            elif mode == "cancelled":
                cancel.set()
            status = _wait_for_fixture_stop(lambda ms: kernel.WaitForSingleObject(parent_handle, ms),
                                            cancel, 200 if mode == "timeout" else 5000)
            if status != mode or (status == "exited" and exit_code(parent_handle) != 0):
                raise OSError("FIXTURE_STOP_REASON_MISMATCH")
            elapsed = round((monotonic() - started) * 1000)
            if kernel.WaitForSingleObject(child_handle, 0) != 258:
                raise OSError("FIXTURE_CHILD_NOT_ACTIVE_BEFORE_CLEANUP")
            checked(kernel.CloseHandle(job))
            job = None
            if not all(kernel.WaitForSingleObject(item, 5000) == 0 for item in processes):
                raise OSError("JOB_TEARDOWN_NOT_CONFIRMED")
            exit_codes = [exit_code(item) for item in processes]
        return {
            "status": status, "elapsed_ms": elapsed, "processes": identities, "exit_codes": exit_codes,
            "job_tree_terminated": True, "token_isolation_verified": False, "agent_called": False,
        }
    finally:
        if job:
            kernel.CloseHandle(job)
        for item in (parent_handle, child_handle):
            if item:
                kernel.CloseHandle(item)
