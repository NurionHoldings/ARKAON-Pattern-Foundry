# ETERNION Vision transfer V1

Base: 95c28cd829b8195b278ebe7c4619694288664bd8.
Source: src/apf/eternion_vision_core.py. Tests: tests/test_eternion_vision_core.py.
PRODUCT_IMPLEMENT_HOLD; additional paid cost zero.

## Construction and rationale
1. Enumerate visible top-level Windows windows using EnumWindows.
2. Query limited process information, filter executable basename Cursor.exe, read creation FILETIME and recheck window PID. Close process handles.
3. Return only window/process identity, foreground flag and UNKNOWN state. No pixel capture, titles, paths, or UI text are returned.
4. Separate pure advisory logic from OS observation. Changed identity or lost focus yields a blocked advisory. All outputs prohibit execution and input.
5. Existing cursor_control_bridge.py, remote_control.py and supervisor_activation.py remain the authority boundary. No new approval ledger.

## Gaps and Cursor handoff
This is a candidate, not a live monitor or trusted identity attestation. Basename is spoofable; verify installed executable pin, session, project binding and handle lifetime locally. Enumeration can omit inaccessible windows. No UIA state extraction, screenshot, input or actual Cursor call exists. Add bounded UIA observation and synthetic window tests first; treat UI text as untrusted. Do not infer approval or completion from labels alone. Reconcile with Git diff and independent tests. No actual Cursor input or Agent call without separate approval and cost/protection evidence. No new installation or download. Do not bypass security, change watcher, merge main, deploy or send automatically.

## Learning acceptance
Record source commit, file hashes, design rationale, actual Windows observations, failures and corrections as ASSET DNA candidates only. Demonstrate reuse on a separate benign mock window; do not count documentation as learned capability. Run the four candidate tests and existing regression suite; report actual versus synthetic and full CI verdict. No claim of Windows validation until local evidence exists.
