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


def _dir_list_hash(*dirs: str) -> str:
    """Step 1 dataset-card method (`ls | sort | xargs sha256sum | sha256sum`), dirs concatenated."""
    lines = ""
    for d in dirs:
        for p in sorted((ROOT / d).iterdir(), key=lambda p: p.name):
            if p.is_file():
                lines += f"{sha256(p)}  {p.name}\n"
    return hashlib.sha256(lines.encode()).hexdigest()


def _glob_entry_candidates(key: str) -> dict[str, str]:
    """Hashes for a 'dirA/* + dirB/*' entry under every method we know of. FROZEN.json does not say
    which method produced the value, so the test tries each and reports them all on failure."""
    dirs = [part.strip().rstrip("*").rstrip("/") for part in key.split("+")]
    files = [p for d in dirs for p in sorted((ROOT / d).iterdir(), key=lambda p: p.name) if p.is_file()]
    rel = "".join(f"{sha256(p)}  {p.relative_to(ROOT)}\n" for p in files)
    return {
        "card method, dirs concatenated": _dir_list_hash(*dirs),
        "sha256sum <repo-relative paths> | sha256sum": hashlib.sha256(rel.encode()).hexdigest(),
        "sha256(dirA list-hash + '\\n' + dirB list-hash + '\\n')": hashlib.sha256(
            "".join(_dir_list_hash(d) + "\n" for d in dirs).encode()).hexdigest(),
        "cat all files | sha256sum": hashlib.sha256(b"".join(p.read_bytes() for p in files)).hexdigest(),
    }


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
    cands = _glob_entry_candidates(key)
    assert want in cands.values(), (
        f"{key}: frozen value {want} not reproduced by any known method; FROZEN.json must document the method. "
        f"Tried: {json.dumps(cands, indent=1)}")
