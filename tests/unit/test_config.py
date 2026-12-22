from pathlib import Path

import pytest

from opsatlas.config import ChunkingConfig, ConfigError, load_chunking_config

from .conftest import THRESHOLDS

GOOD = """
chunking:
  max_tokens: {{value: {max}, rationale: r, evidence: {ev}, provisional: {prov}}}
  overlap_tokens: {{value: {ov}, rationale: r, evidence: null, provisional: true}}
"""


def _write(tmp_path: Path, text: str) -> Path:
    p = tmp_path / "t.yaml"
    p.write_text(text)
    return p


def test_repo_thresholds_load_and_are_provisional() -> None:
    cfg = load_chunking_config(THRESHOLDS)
    assert cfg == ChunkingConfig(max_tokens=256, overlap_tokens=32)
    import yaml

    raw = yaml.safe_load(THRESHOLDS.read_text())
    for key in ("max_tokens", "overlap_tokens"):
        entry = raw["chunking"][key]
        assert entry["provisional"] is True
        assert entry["evidence"] is None
        assert entry["rationale"].startswith("starting point; tuned from T-017/T-020 measurements")


def test_valid_file(tmp_path: Path) -> None:
    p = _write(tmp_path, GOOD.format(max=100, ov=10, ev="null", prov="true"))
    assert load_chunking_config(p) == ChunkingConfig(100, 10)


def test_evidence_without_provisional_is_ok(tmp_path: Path) -> None:
    p = _write(tmp_path, GOOD.format(max=100, ov=10, ev="eval/reports/x.md", prov="false"))
    assert load_chunking_config(p).max_tokens == 100


def test_no_evidence_and_not_provisional_fails(tmp_path: Path) -> None:
    p = _write(tmp_path, GOOD.format(max=100, ov=10, ev="null", prov="false"))
    with pytest.raises(ConfigError, match="not marked provisional"):
        load_chunking_config(p)


@pytest.mark.parametrize(("mx", "ov"), [(0, 0), (10, -1), (10, 10), (10, 20)])
def test_invalid_values(tmp_path: Path, mx: int, ov: int) -> None:
    p = _write(tmp_path, GOOD.format(max=mx, ov=ov, ev="null", prov="true"))
    with pytest.raises(ConfigError):
        load_chunking_config(p)


@pytest.mark.parametrize("value", ["true", "1.5", "'256'"])
def test_non_integer_value(tmp_path: Path, value: str) -> None:
    p = _write(tmp_path, GOOD.format(max=value, ov=10, ev="null", prov="true"))
    with pytest.raises(ConfigError, match="integer"):
        load_chunking_config(p)


def test_missing_fields(tmp_path: Path) -> None:
    p = _write(tmp_path, "chunking:\n  max_tokens: {value: 5, evidence: null}\n  overlap_tokens: 3\n")
    with pytest.raises(ConfigError, match="rationale"):
        load_chunking_config(p)
    p = _write(tmp_path, "chunking:\n  max_tokens: {value: 5, rationale: r, evidence: null, provisional: true}\n")
    with pytest.raises(ConfigError, match="overlap_tokens"):
        load_chunking_config(p)


def test_missing_section_and_file(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="no 'chunking'"):
        load_chunking_config(_write(tmp_path, "other: 1\n"))
    with pytest.raises(ConfigError, match="not found"):
        load_chunking_config(tmp_path / "absent.yaml")
