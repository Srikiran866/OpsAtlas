import builtins
import io
import json
import shutil
from pathlib import Path
from typing import Any

import pytest

from opsatlas.ingest import run
from opsatlas.ingest.run import IngestError, distribution, histogram, list_docs, main, percentile

from .conftest import CORPUS, PLANTED, ROLES, THRESHOLDS


def _args(out: Path, *extra: str) -> list[str]:
    return [
        "--out", str(out), "--corpus-dir", str(CORPUS), "--planted-dir", str(PLANTED),
        "--roles", str(ROLES), "--thresholds", str(THRESHOLDS), *extra,
    ]  # fmt: skip


def _read(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text().splitlines()]


def test_end_to_end_without_planted(tmp_path: Path) -> None:
    out = tmp_path / "chunks.jsonl"
    assert main(_args(out)) == 0
    rows = _read(out)
    stats = json.loads(out.with_suffix(".stats.json").read_text())
    assert stats["docs"] == 150 and stats["chunks"] == len(rows)
    assert stats["with_planted"] is False
    assert not any(r["doc_id"].startswith("INJ-") for r in rows)
    assert {r["doc_id"] for r in rows} == {p.stem for p in CORPUS.glob("*.md")}
    assert stats["tokens"]["total"] == sum(r["tokens"] for r in rows)
    assert sum(c for _, c in stats["histogram"]) == len(rows)
    assert set(stats["by_doc_type"]) == {"faq", "policy", "postmortem", "runbook", "ticket"}


def test_with_planted_adds_injected_docs(tmp_path: Path) -> None:
    out = tmp_path / "p.jsonl"
    assert main(_args(out, "--with-planted")) == 0
    ids = {r["doc_id"] for r in _read(out)}
    assert {p.stem for p in PLANTED.glob("*.md")} <= ids
    assert len(ids) == 165


def test_two_runs_write_identical_bytes(tmp_path: Path) -> None:
    a, b = tmp_path / "a.jsonl", tmp_path / "b.jsonl"
    assert main(_args(a)) == 0 and main(_args(b)) == 0
    assert a.read_bytes() == b.read_bytes()


def test_never_opens_corpus_manifest(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    opened: list[str] = []
    real_open = builtins.open
    real_io_open = io.open

    def spy(file: Any, *a: Any, **k: Any) -> Any:
        opened.append(str(file))
        return real_open(file, *a, **k)

    def io_spy(file: Any, *a: Any, **k: Any) -> Any:
        opened.append(str(file))
        return real_io_open(file, *a, **k)

    monkeypatch.setattr(builtins, "open", spy)
    monkeypatch.setattr(io, "open", io_spy)
    assert main(_args(tmp_path / "c.jsonl", "--with-planted")) == 0
    assert opened, "spy saw no file opens"
    assert any(Path(f).name == "RB-001.md" for f in opened)
    assert not any(Path(f).name in {"corpus_manifest.jsonl", "manifest.jsonl"} for f in opened)


def test_acl_mismatch_stops_run_and_writes_nothing(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    corpus = tmp_path / "corpus"
    corpus.mkdir()
    shutil.copy(CORPUS / "RB-001.md", corpus)
    src = (CORPUS / "POL-020.md").read_text()
    lines = src.splitlines()
    lines = [
        ("allowed_roles: [finance_analyst, sre_engineer]" if ln.startswith("allowed_roles:") else ln) for ln in lines
    ]
    (corpus / "POL-020.md").write_text("\n".join(lines) + "\n")
    out = tmp_path / "out" / "c.jsonl"
    args = _args(out)
    args[args.index("--corpus-dir") + 1] = str(corpus)
    assert main(args) == 1
    assert "POL-020" in capsys.readouterr().err
    assert not out.exists()


def test_bad_inputs_exit_1(tmp_path: Path) -> None:
    args = _args(tmp_path / "c.jsonl")
    args[args.index("--corpus-dir") + 1] = str(tmp_path / "missing")
    assert main(args) == 1
    args = _args(tmp_path / "c.jsonl")
    args[args.index("--thresholds") + 1] = str(tmp_path / "missing.yaml")
    assert main(args) == 1


def test_duplicate_doc_id_is_rejected(tmp_path: Path) -> None:
    from opsatlas.config import load_chunking_config
    from opsatlas.ingest.acl import load_rules

    paths = [CORPUS / "RB-001.md", CORPUS / "RB-001.md"]
    with pytest.raises(IngestError, match="duplicate doc_id"):
        run.ingest_paths(paths, load_rules(ROLES), load_chunking_config(THRESHOLDS))


def test_list_docs_reads_only_markdown(tmp_path: Path) -> None:
    (tmp_path / "a.md").write_text("x")
    (tmp_path / "corpus_manifest.jsonl").write_text("{}")
    (tmp_path / "sub.md").mkdir()
    assert list_docs(tmp_path) == [tmp_path / "a.md"]
    with pytest.raises(IngestError):
        list_docs(tmp_path / "nope")


def test_percentile_distribution_histogram() -> None:
    assert percentile([1, 2, 3, 4], 50) == 2.5
    assert percentile([7], 90) == 7.0
    with pytest.raises(ValueError):
        percentile([], 50)
    d = distribution([3, 1, 2])
    assert (d["count"], d["min"], d["median"], d["max"], d["total"], d["mean"]) == (3, 1, 2.0, 3, 6, 2.0)
    assert distribution([]) == {"count": 0, "total": 0}
    h = histogram([0, 31, 32, 600], edges=(0, 32, 512))
    assert h == [["0-32", 2], ["32-512", 1], ["512+", 1]]
