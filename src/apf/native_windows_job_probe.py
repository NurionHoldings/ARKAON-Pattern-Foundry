"""Fixed Windows process-tree teardown fixture, never a production Worker launcher."""
from __future__ import annotations

import ctypes
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from ctypes import wintypes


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


def verify_job_teardown() -> dict:
    """Prove process lifetime control only; the caller and children have the same token."""
    if sys.platform != "win32":
        raise OSError("WINDOWS_REQUIRED")
    handle, dword, boolean, pointer = wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL, wintypes.LPVOID
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    for name, args, restype in (
        ("CreateJobObjectW", [pointer, wintypes.LPCWSTR], handle),
        ("SetInformationJobObject", [handle, ctypes.c_int, pointer, dword], boolean),
        ("OpenProcess", [dword, boolean, dword], handle),
        ("AssignProcessToJobObject", [handle, handle], boolean),
        ("IsProcessInJob", [handle, handle, ctypes.POINTER(boolean)], boolean),
        ("WaitForSingleObject", [handle, dword], dword),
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

    fixture = (
        "import subprocess,sys,time;"
        "input();"
        "child=subprocess.Popen([sys.executable,'-I','-S','-c','import time; time.sleep(10)'],"
        "stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL);"
        "print(child.pid,flush=True);time.sleep(10)"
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
                child_pid = int(pool.submit(parent.stdout.readline).result(timeout=8))
            child_handle = checked(kernel.OpenProcess(0x101000, False, child_pid))
            processes = (parent_handle, child_handle)
            if not all(member(item, job) and kernel.WaitForSingleObject(item, 0) == 258 for item in processes):
                raise OSError("FIXTURE_PROCESSES_NOT_ACTIVE_IN_JOB")
            checked(kernel.CloseHandle(job))
            job = None
            if not all(kernel.WaitForSingleObject(item, 5000) == 0 for item in processes):
                raise OSError("JOB_TEARDOWN_NOT_CONFIRMED")
        return {"job_tree_terminated": True, "token_isolation_verified": False}
    finally:
        if job:
            kernel.CloseHandle(job)
        for item in (parent_handle, child_handle):
            if item:
                kernel.CloseHandle(item)
