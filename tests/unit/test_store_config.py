from pathlib import Path

import pytest

from opsatlas.config import ConfigError, StoreConfig, load_store_config

from .conftest import THRESHOLDS

TEMPLATE = """
store:
  embedding_dim: {{value: {dim}, rationale: r, evidence: null, provisional: true}}
  statement_timeout_ms: {{value: {to}, rationale: r, evidence: null, provisional: true}}
  hnsw_m: {{value: {m}, rationale: r, evidence: null, provisional: true}}
  hnsw_ef_construction: {{value: {efc}, rationale: r, evidence: null, provisional: true}}
  hnsw_ef_search: {{value: {efs}, rationale: r, evidence: null, provisional: true}}
"""


def _write(tmp_path: Path, **kw: object) -> Path:
    values = {"dim": 384, "to": 5000, "m": 16, "efc": 64, "efs": 100, **kw}
    p = tmp_path / "t.yaml"
    p.write_text(TEMPLATE.format(**values))
    return p


def test_repo_store_config_is_provisional_with_rationale() -> None:
    assert load_store_config(THRESHOLDS) == StoreConfig(384, 5000, 16, 64, 100)
    import yaml

    raw = yaml.safe_load(THRESHOLDS.read_text())
    for section in ("store", "docker", "embed"):
        for key, entry in raw[section].items():
            assert entry["provisional"] is True, key
            assert len(entry["rationale"]) > 40, key
            if entry["evidence"] is not None:
                assert (THRESHOLDS.parents[1] / entry["evidence"]).is_file(), key


def test_hnsw_evidence_points_at_bench_report() -> None:
    """T-016 review F1: every store.hnsw_* value cites the 3-seed HNSW bench."""
    import yaml

    raw = yaml.safe_load(THRESHOLDS.read_text())
    for key in ("hnsw_m", "hnsw_ef_construction", "hnsw_ef_search"):
        assert raw["store"][key]["evidence"] == "eval/reports/step2-hnsw-bench.md", key
    assert "WEAK" in raw["store"]["hnsw_ef_construction"]["rationale"]


def test_valid(tmp_path: Path) -> None:
    assert load_store_config(_write(tmp_path, dim=768)).embedding_dim == 768


@pytest.mark.parametrize(
    "kw",
    [
        {"dim": 0},
        {"dim": 2001},
        {"to": 0},
        {"to": -5},
        {"m": 1},
        {"m": 101},
        {"efc": 31},  # < 2 * m
        {"efc": 1001},
        {"efs": 0},
        {"efs": 1001},
    ],
)
def test_out_of_range(tmp_path: Path, kw: dict[str, int]) -> None:
    with pytest.raises(ConfigError):
        load_store_config(_write(tmp_path, **kw))


def test_boundaries_ok(tmp_path: Path) -> None:
    cfg = load_store_config(_write(tmp_path, dim=2000, m=2, efc=4, efs=1, to=1))
    assert cfg.embedding_dim == 2000


def test_non_integer(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="integer"):
        load_store_config(_write(tmp_path, dim="'384'"))


def test_missing_section(tmp_path: Path) -> None:
    p = tmp_path / "t.yaml"
    p.write_text("chunking: {}\n")
    with pytest.raises(ConfigError, match="no 'store' section"):
        load_store_config(p)


def test_missing_key(tmp_path: Path) -> None:
    p = tmp_path / "t.yaml"
    p.write_text(TEMPLATE.format(dim=384, to=1, m=16, efc=64, efs=100).replace("  hnsw_m:", "  other:"))
    with pytest.raises(ConfigError, match=r"store\.hnsw_m"):
        load_store_config(p)


def test_missing_file(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="not found"):
        load_store_config(tmp_path / "nope.yaml")
