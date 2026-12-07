"""ETERNION Vision V1: read-only Windows window inventory and inert decision core.

No capture of pixels, input injection, agent launch, or execution authority.
Window titles are inspected locally and never returned. Identity is observational,
not an authenticated project binding. UIA adapter must be independently verified.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import sys


class State(str, Enum):
    UNKNOWN = "unknown"
    BUSY = "busy"
    COMPLETE = "complete"
    ERROR = "error"
    APPROVAL = "approval-required"


@dataclass(frozen=True)
class Observation:
    hwnd: int
    pid: int
    created: int
    foreground: bool
    state: State = State.UNKNOWN


def advise(previous: Observation | None, current: Observation) -> dict:
    """Pure advisory transition; even matching observations confer no authority."""
    identity = (current.hwnd, current.pid, current.created)
    valid = all(type(x) is int and x > 0 for x in identity)
    stable = previous is not None and identity == (
        previous.hwnd, previous.pid, previous.created)
    if not valid or not stable or current.foreground is not True:
        reason = "IDENTITY_OR_FOCUS_UNCONFIRMED"
    elif current.state is State.APPROVAL:
        reason = "OPERATOR_APPROVAL_REQUIRED"
    elif current.state is State.BUSY:
        reason = "OBSERVE_ONLY"
    elif current.state is State.COMPLETE:
        reason = "REQUEST_INDEPENDENT_VERIFICATION"
    elif current.state is State.ERROR:
        reason = "REQUEST_ERROR_REVIEW"
    else:
        reason = "STATE_UNCONFIRMED"
    return {"reason": reason, "execution_allowed": False, "input_allowed": False}


def observe_windows() -> tuple[Observation, ...]:
    """Enumerate visible Cursor.exe windows; no screenshots or UI text returned."""
    if sys.platform != "win32":
        raise OSError("WINDOWS_REQUIRED")
    import ctypes as c
    from ctypes import wintypes as w
    from pathlib import PureWindowsPath

    u = c.WinDLL("user32", use_last_error=True)
    k = c.WinDLL("kernel32", use_last_error=True)
    callback_type = c.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    u.EnumWindows.argtypes = [callback_type, w.LPARAM]
    u.EnumWindows.restype = w.BOOL
    u.IsWindowVisible.argtypes = [w.HWND]
    u.IsWindowVisible.restype = w.BOOL
    u.GetForegroundWindow.restype = w.HWND
    u.GetWindowThreadProcessId.argtypes = [w.HWND, c.POINTER(w.DWORD)]
    u.GetWindowThreadProcessId.restype = w.DWORD
    k.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
    k.OpenProcess.restype = w.HANDLE
    k.CloseHandle.argtypes = [w.HANDLE]
    k.CloseHandle.restype = w.BOOL
    k.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR, c.POINTER(w.DWORD)]
    k.QueryFullProcessImageNameW.restype = w.BOOL
    k.GetProcessTimes.argtypes = [w.HANDLE] + [c.POINTER(w.FILETIME)] * 4
    k.GetProcessTimes.restype = w.BOOL
    rows = []
    failures = []

    @callback_type
    def visit(hwnd, _):
        try:
            if not u.IsWindowVisible(hwnd):
                return True
            pid = w.DWORD()
            if not u.GetWindowThreadProcessId(hwnd, c.byref(pid)):
                return True
            handle = k.OpenProcess(0x1000, False, pid.value)
            if not handle:
                return True
            try:
                path = c.create_unicode_buffer(32768)
                size = w.DWORD(len(path))
                if not k.QueryFullProcessImageNameW(handle, 0, path, c.byref(size)):
                    return True
                if PureWindowsPath(path.value).name.casefold() != "cursor.exe":
                    return True
                times = [w.FILETIME() for _ in range(4)]
                if not k.GetProcessTimes(handle, *(c.byref(t) for t in times)):
                    return True
                created = (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
                again = w.DWORD()
                if u.GetWindowThreadProcessId(hwnd, c.byref(again)) and again.value == pid.value:
                    rows.append(Observation(int(hwnd), pid.value, created,
                                            hwnd == u.GetForegroundWindow()))
            finally:
                k.CloseHandle(handle)
            return True
        except Exception:
            failures.append(True)
            return False

    if not u.EnumWindows(visit, 0) or failures:
        raise OSError("WINDOW_OBSERVATION_INCOMPLETE")
    return tuple(rows)
