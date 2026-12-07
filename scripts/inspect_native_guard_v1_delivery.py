"""Verify the exact ETERNION delivery against #191/7468117557 without opening its code."""

from __future__ import annotations

import argparse
import json
from hashlib import file_digest, sha256
from io import BytesIO
from pathlib import Path, PurePosixPath
from zipfile import BadZipFile, ZipFile

ARCHIVE_SHA256 = "a3a305e4009ab58ffebcf348f5bcbae9468ef1fd4ce7bb212864ac26cf38b6ce"
MEMBER_SHA256 = {
    "native_guard.py": "860817a78ab4c2fcc9f724d9800671f0f4588b1d0043359fad8a36f9c1f73bf0",
    "test_native_guard.py": "48ab219cfd5bc5dcebc1de8e1457d95bc77786f46736c33da606e5d7f2bfd1be",
}
BASE_REF = "e5a85a875f7d57235cc85c30a25cb812235ad40c"
MAX_BYTES = 16 * 1024 * 1024


def inspect_delivery(path: Path) -> dict:
    # Hash and inspect the same bounded snapshot; never extract to the filesystem.
    with path.open("rb") as source:
        contents = source.read(MAX_BYTES + 1)
    if len(contents) > MAX_BYTES or sha256(contents).hexdigest() != ARCHIVE_SHA256:
        raise ValueError("archive does not match the announced ZIP")
    matched = {}
    with ZipFile(BytesIO(contents)) as archive:
        for name, expected in MEMBER_SHA256.items():
            entries = [
                entry for entry in archive.infolist()
                if not entry.is_dir() and PurePosixPath(entry.filename).name == name
            ]
            if len(entries) != 1 or entries[0].file_size > MAX_BYTES:
                raise ValueError(f"missing, ambiguous or oversized member: {name}")
            with archive.open(entries[0]) as member:
                digest = file_digest(member, "sha256").hexdigest()
            if digest != expected:
                raise ValueError(f"announced member hash does not match: {name}")
            matched[name] = digest
    return {
        "delivery_sha256": ARCHIVE_SHA256,
        "members": matched,
        "announced_base_ref": BASE_REF,
        "fixed_guard_revision_verified": False,
        "execution_allowed": False,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("zip", type=Path)
    args = parser.parse_args()
    try:
        print(json.dumps(inspect_delivery(args.zip), indent=2))
    except (OSError, ValueError, BadZipFile) as error:
        parser.exit(1, f"Native Guard handoff blocked: {error}\n")


if __name__ == "__main__":
    main()
