"""data/FROZEN.json (APR-003): every frozen hash must match the data on disk (T-014).

A mismatch means frozen data changed without a G5 approval.
"""

from __future__ import annotations

import hashlib
import json

import pytest

from datalib import DATA, ROOT, sha256

FROZEN = json.loads((DATA / "FROZEN.json").read_text(encoding="utf-8"))
ENTRIES = sorted(FROZEN["sha256"].items())


def _combined_hash(key: str) -> str:
    """The method recorded in FROZEN.json["combined_hash_method"]: for each 'dir/*' part in key order,
    files from Path.glob sorted by full path (corpus restricted to *.md); per file
    update(basename.encode()) then update(file bytes)."""
    h = hashlib.sha256()
    for part in (x.strip() for x in key.split("+")):
        d = ROOT / part.rstrip("*").rstrip("/")
        pattern = "*.md" if d == ROOT / "data" / "docs" / "corpus" else "*"
        for p in sorted(d.glob(pattern)):
            if p.is_file():
                h.update(p.name.encode())
                h.update(p.read_bytes())
    return h.hexdigest()


def test_combined_hash_method_documented() -> None:
    method = FROZEN.get("combined_hash_method", "")
    for needle in ("data/docs/corpus/*.md", "data/common/injected_docs/*", "name.encode()", "file bytes"):
        assert needle in method, f"combined_hash_method no longer documents {needle!r}"


def test_frozen_metadata() -> None:
    assert FROZEN["approval"] == "APR-003"
    assert ENTRIES, "FROZEN.json lists no hashes"


@pytest.mark.parametrize("key,want", ENTRIES, ids=[k for k, _ in ENTRIES])
def test_frozen_hash_matches(key: str, want: str) -> None:
    path = ROOT / key
    if path.is_file():
        assert sha256(path) == want, f"{key} changed since freeze (needs G5 approval)"
        return
    assert "*" in key, f"{key}: not a file and not a glob entry"
    got = _combined_hash(key)
    assert got == want, f"{key}: combined hash {got} != frozen {want} (changed since freeze; needs G5 approval)"
