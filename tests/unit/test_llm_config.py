"""config.load_llm_config and config.load_repair_max_retries (T-034, T-036)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from opsatlas.config import ConfigError, LlmConfig, load_llm_config, load_repair_max_retries

from .conftest import THRESHOLDS


def _entry(value: object, **extra: object) -> dict[str, object]:
    return {"value": value, "rationale": "r", "evidence": None, "provisional": True, **extra}


def _llm(**over: object) -> dict[str, Any]:
    base: dict[str, Any] = {
        "temperature": _entry(0),
        "seed": _entry(7),
        "num_ctx": _entry(4096),
        "num_predict": _entry(256),
        "timeout_s": _entry(60),
        "retries": _entry(1),
    }
    base.update(over)
    return base


def _write(tmp_path: Path, raw: dict[str, Any]) -> Path:
    p = tmp_path / "t.yaml"
    p.write_text(yaml.safe_dump(raw), encoding="utf-8")
    return p


def test_repo_values() -> None:
    cfg = load_llm_config(THRESHOLDS)
    assert cfg.temperature == 0.0  # fixed by APR-009
    assert cfg.num_predict < cfg.num_ctx
    raw = yaml.safe_load(THRESHOLDS.read_text(encoding="utf-8"))
    root = THRESHOLDS.parents[1]
    for key in ("temperature", "seed"):  # APR-010: final; primary evidence stays the spec that fixes them
        entry = raw["llm"][key]
        assert entry["provisional"] is False and entry["approved"] == "APR-010", key
        assert entry["evidence"] == "work/approvals/APR-009-step-3-spec.md", key
        assert "eval/reports/step3-text2sql.md" in entry["evidence_files"], key
        assert all((root / f).is_file() for f in entry["evidence_files"]), key
    for key in ("num_ctx", "num_predict", "timeout_s", "retries"):  # APR-010: pending the laptop check
        assert raw["llm"][key]["provisional"] is True and "approved" not in raw["llm"][key], key
        assert raw["llm"][key]["rationale"].lstrip().startswith("PROVISIONAL (APR-010)"), key
    assert 0 <= load_repair_max_retries(THRESHOLDS) <= 5
    assert raw["sql"]["repair_max_retries"]["provisional"] is False
    assert raw["sql"]["repair_max_retries"]["approved"] == "APR-010"


def test_loads_valid_section(tmp_path: Path) -> None:
    assert load_llm_config(_write(tmp_path, {"llm": _llm()})) == LlmConfig(0.0, 7, 4096, 256, 60, 1)


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("temperature", -0.1),
        ("temperature", 2.5),
        ("temperature", "hot"),
        ("seed", -1),
        ("num_ctx", 256),
        ("num_ctx", 200_000),
        ("num_predict", 0),
        ("num_predict", 4096),
        ("timeout_s", 0),
        ("retries", 11),
        ("retries", 1.5),
    ],
)
def test_rejects_out_of_range(tmp_path: Path, key: str, value: object) -> None:
    with pytest.raises(ConfigError):
        load_llm_config(_write(tmp_path, {"llm": _llm(**{key: _entry(value)})}))


def test_requires_evidence_or_provisional(tmp_path: Path) -> None:
    bad = _llm(seed={"value": 1, "rationale": "r", "evidence": None})
    with pytest.raises(ConfigError, match="provisional"):
        load_llm_config(_write(tmp_path, {"llm": bad}))


def test_missing_section(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="no 'llm' section"):
        load_llm_config(_write(tmp_path, {"sql": {}}))


@pytest.mark.parametrize("value", [-1, 6])
def test_repair_max_retries_range(tmp_path: Path, value: int) -> None:
    with pytest.raises(ConfigError, match="repair_max_retries"):
        load_repair_max_retries(_write(tmp_path, {"sql": {"repair_max_retries": _entry(value)}}))


@pytest.mark.parametrize("value", [0, 2, 5])
def test_repair_max_retries_ok(tmp_path: Path, value: int) -> None:
    assert load_repair_max_retries(_write(tmp_path, {"sql": {"repair_max_retries": _entry(value)}})) == value
