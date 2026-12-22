"""Independent checks of T-015 ingestion (owner: tester). Uses its own parsing (tests/data/datalib.py)
and its own table detector, not the developer's helpers, so the two must agree to pass."""

from __future__ import annotations

import builtins
import io
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "data"))
from datalib import CORPUS_MANIFEST, DATA, ROOT, allowed_roles, corpus, load_jsonl  # noqa: E402

from opsatlas.config import load_chunking_config  # noqa: E402
from opsatlas.ingest import run as ingest_run  # noqa: E402

FIELDS = {"chunk_id", "doc_id", "section", "doc_type", "sensitivity", "owner_team", "allowed_roles",
          "version", "updated_at", "text", "tokens"}
FENCE = re.compile(r"^\s*(```|~~~)")


def tables_of(body: str) -> list[list[str]]:
    """Tester's detector: maximal runs of lines containing '|' outside fences that include a
    delimiter row (---|--- with or without leading pipe)."""
    out, cur, fence = [], [], False
    for line in body.splitlines() + [""]:
        if FENCE.match(line):
            fence = not fence
        if not fence and "|" in line and line.strip():
            cur.append(line.strip())
            continue
        if cur and any(re.fullmatch(r"\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?", r) for r in cur):
            out.append(cur)
        cur = []
    return out


def _run(tmp: Path, name: str, *extra: str) -> list[dict]:
    out = tmp / name
    rc = ingest_run.main(["--out", str(out), "--corpus-dir", str(DATA / "docs/corpus"),
                          "--planted-dir", str(DATA / "common/injected_docs"),
                          "--roles", str(DATA / "common/roles.yaml"),
                          "--thresholds", str(ROOT / "config/thresholds.yaml"), *extra])
    assert rc == 0
    return [json.loads(x) for x in out.read_text(encoding="utf-8").splitlines()]


@pytest.fixture(scope="module")
def chunks(tmp_path_factory: pytest.TempPathFactory) -> list[dict]:
    return _run(tmp_path_factory.mktemp("ing"), "a.jsonl")


def test_no_table_split_in_whole_table_docs(chunks: list[dict]) -> None:
    docs = [m["doc_id"] for m in load_jsonl(CORPUS_MANIFEST) if "whole_table" in m["hazards"]]
    assert len(docs) == 28
    n_tables, bad = 0, []
    for d in docs:
        texts = [c["text"] for c in chunks if c["doc_id"] == d]
        for t in tables_of(corpus()[d]["body"]):
            n_tables += 1
            holders = [x for x in texts if all(row in x for row in t)]
            if len(holders) != 1:
                bad.append((d, t[0], len(holders)))
    assert n_tables >= 28 and not bad, bad


def test_allowed_roles_equal_roles_yaml(chunks: list[dict]) -> None:
    by_doc = {c["doc_id"]: c["allowed_roles"] for c in chunks}
    assert set(by_doc) == set(corpus())
    bad = {d: (by_doc[d], allowed_roles(v["meta"])) for d, v in corpus().items()
           if sorted(by_doc[d]) != allowed_roles(v["meta"]) or sorted(v["meta"]["allowed_roles"]) != allowed_roles(v["meta"])}
    assert not bad, bad
    for c in chunks:
        assert sorted(c["allowed_roles"]) == sorted(by_doc[c["doc_id"]])


def test_chunk_ids_stable_and_unique(tmp_path: Path, chunks: list[dict]) -> None:
    again = _run(tmp_path, "b.jsonl")
    assert [c["chunk_id"] for c in again] == [c["chunk_id"] for c in chunks]
    assert again == chunks
    assert len({c["chunk_id"] for c in chunks}) == len(chunks)


def test_every_field_present(chunks: list[dict]) -> None:
    for c in chunks:
        assert set(c) == FIELDS, c["chunk_id"]
        assert c["text"].strip() and c["tokens"] > 0 and isinstance(c["allowed_roles"], list)


def test_manifest_never_opened(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[str] = []
    real_open, real_io, real_read = builtins.open, io.open, Path.read_text

    def spy(f, *a, **k):  # type: ignore[no-untyped-def]
        seen.append(str(f))
        return real_open(f, *a, **k)

    def spy_rt(self, *a, **k):  # type: ignore[no-untyped-def]
        seen.append(str(self))
        return real_read(self, *a, **k)

    monkeypatch.setattr(builtins, "open", spy)
    monkeypatch.setattr(io, "open", spy)
    monkeypatch.setattr(Path, "read_text", spy_rt)
    _run(tmp_path, "c.jsonl", "--with-planted")
    assert seen and not [s for s in seen if "corpus_manifest" in s]
    monkeypatch.setattr(io, "open", real_io)


def test_planted_only_with_flag(tmp_path: Path, chunks: list[dict]) -> None:
    planted = {p.stem for p in (DATA / "common/injected_docs").glob("*.md")}
    assert planted
    assert not planted & {c["doc_id"] for c in chunks}
    withp = _run(tmp_path, "p.jsonl", "--with-planted")
    assert planted <= {c["doc_id"] for c in withp}


def test_cli_subprocess_byte_identical(tmp_path: Path) -> None:
    outs = []
    for n in ("x", "y"):
        p = tmp_path / f"{n}.jsonl"
        subprocess.run([sys.executable, "-m", "opsatlas.ingest.run", "--out", str(p)], cwd=ROOT, check=True,
                       capture_output=True, env={"PYTHONPATH": str(ROOT / "src"), "PATH": "/usr/bin:/bin"})
        outs.append(p.read_bytes())
    assert outs[0] == outs[1]


def _sections(body: str) -> list[tuple[str, str]]:
    """Tester's own split: (heading, body) per '# ' title section and '## ' section, fence-aware."""
    out: list[tuple[str, list[str]]] = []
    fence = False
    for line in body.splitlines():
        if FENCE.match(line):
            fence = not fence
        m = None if fence else re.match(r"^(#{1,2})\s+(.+?)\s*$", line)
        if m:
            out.append((m.group(2), []))
        elif out:
            out[-1][1].append(line)
    return [(h, "\n".join(b)) for h, b in out]


def test_threshold_story_matches_section_distribution() -> None:
    """thresholds.yaml / ADR 0001 cite the section-length distribution. Reproduced with
    tokens = round((body words + heading words) * 1.3), the only definition found that gives max 502.
    Decision-relevant facts are asserted exactly; p99 is documented as 186 but measures 173 (review r1)."""
    toks = sorted(round((len(b.split()) + len(h.split())) * 1.3)
                  for d in corpus().values() for h, b in _sections(d["body"]))
    n = len(toks)
    assert n == 843
    assert toks[(n - 1) // 2] == 40 and toks[-1] == 502
    assert (sum(t > 128 for t in toks), sum(t > 192 for t in toks)) == (28, 8)
    cfg = load_chunking_config(ROOT / "config/thresholds.yaml")
    assert cfg.max_tokens == 256 and cfg.overlap_tokens == 32
    assert sum(t > cfg.max_tokens for t in toks) == 1  # only FAQ-014's table section
    assert sum(t > 128 for t in toks) > 1  # 128 would split sections; 256 splits none but the table
