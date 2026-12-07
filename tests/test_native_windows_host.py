from hashlib import sha256

import pytest

from apf.native_supervisor_gate import NativeDenied
from scripts.native_windows_host import _production, _verified_output, _verify_input


def test_source_entry_point_cannot_dispatch():
    with pytest.raises(NativeDenied, match="PROTECTED_INSTALLATION_REQUIRED"):
        _production("dispatch")


def test_fixed_input_is_bound_to_signature_and_workspace_is_fresh(tmp_path):
    digest = sha256(b"approved fixture").hexdigest()
    payload = tmp_path / "input.txt"
    payload.write_bytes(b"approved fixture")
    _verify_input(tmp_path, digest)
    (tmp_path / "result.txt").write_text(digest)
    with pytest.raises(NativeDenied, match="NOT_FRESH"):
        _verify_input(tmp_path, digest)
    payload.write_bytes(b"replacement")
    with pytest.raises(NativeDenied, match="SIGNED_CONTRACT"):
        _verify_input(tmp_path, digest)
    assert _verified_output(tmp_path, digest) == sha256(digest.encode()).hexdigest()


def test_incorrect_worker_output_is_never_certified(tmp_path):
    (tmp_path / "result.txt").write_text("0" * 64)
    with pytest.raises(NativeDenied, match="WORKER_OUTPUT_MISMATCH"):
        _verified_output(tmp_path, sha256(b"approved fixture").hexdigest())
