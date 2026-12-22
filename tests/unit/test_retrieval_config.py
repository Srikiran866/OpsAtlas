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


def test_repo_values_provisional_with_rationale() -> None:
    assert load_retrieval_config(THRESHOLDS) == RetrievalConfig(rrf_k=60, dense_candidates=50, keyword_candidates=50)
    raw = yaml.safe_load(THRESHOLDS.read_text())["retrieval"]
    for key in ("rrf_k", "dense_candidates", "keyword_candidates"):
        assert raw[key]["provisional"] is True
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
