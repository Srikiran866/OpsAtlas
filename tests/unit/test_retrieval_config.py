from pathlib import Path

import pytest
import yaml

from opsatlas.config import ConfigError, RetrievalConfig, load_retrieval_config

from .conftest import THRESHOLDS

ENTRY = "{{value: {v}, rationale: r, evidence: null, provisional: true}}"


def _write(tmp_path: Path, rrf: object = 60, dense: object = 50, kw: object = 50) -> Path:
    p = tmp_path / "t.yaml"
    p.write_text(
        "retrieval:\n"
        f"  rrf_k: {ENTRY.format(v=rrf)}\n"
        f"  dense_candidates: {ENTRY.format(v=dense)}\n"
        f"  keyword_candidates: {ENTRY.format(v=kw)}\n"
    )
    return p


def test_repo_values_final_with_rationale() -> None:
    """APR-007: rrf_k, dense_candidates, keyword_candidates final, evidence in the Step 2 report."""
    assert load_retrieval_config(THRESHOLDS) == RetrievalConfig(rrf_k=60, dense_candidates=50, keyword_candidates=50)
    raw = yaml.safe_load(THRESHOLDS.read_text())["retrieval"]
    root = THRESHOLDS.parents[1]
    for key in ("rrf_k", "dense_candidates", "keyword_candidates"):
        assert raw[key]["provisional"] is False and raw[key]["approved"] == "APR-007", key
        assert raw[key]["evidence"] == "eval/reports/step2-report.md", key
        assert all((root / f).is_file() for f in raw[key]["evidence_files"]), key
        assert "eval/reports/step2-hybrid-sensitivity.json" in raw[key]["evidence_files"], key
        assert len(raw[key]["rationale"]) > 200 and "T-019" in raw[key]["rationale"]


def test_dense_candidates_within_repo_ef_search() -> None:
    from opsatlas.config import load_store_config

    assert load_retrieval_config(THRESHOLDS).dense_candidates <= load_store_config(THRESHOLDS).hnsw_ef_search


def test_valid_edges(tmp_path: Path) -> None:
    assert load_retrieval_config(_write(tmp_path, 1, 1, 1000)) == RetrievalConfig(1, 1, 1000)
    assert load_retrieval_config(_write(tmp_path, 10_000, 1000, 1)).rrf_k == 10_000


@pytest.mark.parametrize(
    ("rrf", "dense", "kw", "msg"),
    [
        (0, 50, 50, "rrf_k"),
        (10_001, 50, 50, "rrf_k"),
        (60, 0, 50, "dense_candidates"),
        (60, 1001, 50, "dense_candidates"),
        (60, 50, 0, "keyword_candidates"),
        (60, 50, 1001, "keyword_candidates"),
        ("6.5", 50, 50, "must be an integer"),
        (True, 50, 50, "must be an integer"),
    ],
)
def test_invalid(tmp_path: Path, rrf: object, dense: object, kw: object, msg: str) -> None:
    with pytest.raises(ConfigError, match=msg):
        load_retrieval_config(_write(tmp_path, rrf, dense, kw))


def test_missing_section_and_entry(tmp_path: Path) -> None:
    p = tmp_path / "t.yaml"
    p.write_text("store: {}\n")
    with pytest.raises(ConfigError, match="no 'retrieval' section"):
        load_retrieval_config(p)
    p.write_text(f"retrieval:\n  rrf_k: {ENTRY.format(v=60)}\n")
    with pytest.raises(ConfigError, match="dense_candidates is missing"):
        load_retrieval_config(p)


# ----------------------------------------------------------------------------- T-020: query cap, rerank N


def test_repo_query_cap_final_and_rerank_n_provisional() -> None:
    """APR-007: max_query_chars final (retriever layer); rerank.candidates provisional (C not shipped)."""
    from opsatlas.config import load_max_query_chars, load_rerank_config

    assert load_max_query_chars(THRESHOLDS) == 2000
    assert load_rerank_config(THRESHOLDS).candidates == 30
    raw = yaml.safe_load(THRESHOLDS.read_text())
    cap, rr = raw["retrieval"]["max_query_chars"], raw["rerank"]["candidates"]
    assert cap["provisional"] is False and cap["approved"] == "APR-007"
    assert cap["evidence"] == "eval/reports/step2-report.md"
    assert all((THRESHOLDS.parents[1] / f).is_file() for f in cap["evidence_files"])
    assert rr["provisional"] is True and rr["evidence"] is None and "approved" not in rr
    for entry in (cap, rr):
        assert len(entry["rationale"]) > 300
    assert "max 240" in cap["rationale"]  # the measured eval maximum
    assert "OPSATLAS_RERANK_N" in rr["rationale"]
    assert "N=20" in rr["rationale"]  # what the rerank-depth data says if C is revived


def test_query_cap_exceeds_every_eval_query() -> None:
    """The cap must never change an eval item (rationale: max eval query is 240 characters)."""
    import json

    from opsatlas.config import load_max_query_chars

    from .conftest import REPO

    cap = load_max_query_chars(THRESHOLDS)
    rows = [
        json.loads(line)
        for f in sorted((REPO / "data").rglob("*.jsonl"))
        for line in f.read_text().splitlines()
        if line.strip()
    ]
    lengths = [len(r[key]) for r in rows for key in ("question", "input") if isinstance(r.get(key), str)]
    assert lengths and max(lengths) < cap


@pytest.mark.parametrize(("v", "ok"), [(1, True), (100_000, True), (0, False), (100_001, False), (-5, False)])
def test_query_cap_bounds(tmp_path: Path, v: int, ok: bool) -> None:
    from opsatlas.config import load_max_query_chars

    p = tmp_path / "t.yaml"
    p.write_text(f"retrieval:\n  max_query_chars: {ENTRY.format(v=v)}\n")
    if ok:
        assert load_max_query_chars(p) == v
    else:
        with pytest.raises(ConfigError, match=r"max_query_chars must be in 1\.\.100000"):
            load_max_query_chars(p)


def test_query_cap_missing_or_unevidenced(tmp_path: Path) -> None:
    from opsatlas.config import load_max_query_chars

    p = tmp_path / "t.yaml"
    p.write_text("retrieval:\n  max_query_chars: {value: 10, rationale: r, evidence: null}\n")
    with pytest.raises(ConfigError, match="not marked provisional"):
        load_max_query_chars(p)
    p.write_text("retrieval: {}\n")
    with pytest.raises(ConfigError, match="missing"):
        load_max_query_chars(p)


@pytest.mark.parametrize(("v", "ok"), [(1, True), (1000, True), (0, False), (1001, False)])
def test_rerank_candidates_bounds(tmp_path: Path, v: int, ok: bool) -> None:
    from opsatlas.config import RerankConfig, load_rerank_config

    p = tmp_path / "t.yaml"
    p.write_text(f"rerank:\n  candidates: {ENTRY.format(v=v)}\n")
    if ok:
        assert load_rerank_config(p) == RerankConfig(v)
    else:
        with pytest.raises(ConfigError, match=r"rerank\.candidates must be in 1\.\.1000"):
            load_rerank_config(p)


def test_rerank_section_missing(tmp_path: Path) -> None:
    from opsatlas.config import load_rerank_config

    p = tmp_path / "t.yaml"
    p.write_text("retrieval: {}\n")
    with pytest.raises(ConfigError, match="no 'rerank' section"):
        load_rerank_config(p)
