"""config.load_sql_config (T-031..T-033)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

from opsatlas.config import ConfigError, SqlConfig, load_sql_config

from .conftest import THRESHOLDS


def _write(tmp_path: Path, section: dict[str, Any]) -> Path:
    p = tmp_path / "t.yaml"
    p.write_text(yaml.safe_dump({"sql": section}), encoding="utf-8")
    return p


def _entry(value: object, **extra: object) -> dict[str, object]:
    return {"value": value, "rationale": "r", "evidence": None, "provisional": True, **extra}


def _section(**over: object) -> dict[str, Any]:
    base: dict[str, Any] = {
        "linker_top_k": _entry(3),
        "linker_keyword_weight": _entry(0.5),
        "statement_timeout_ms": _entry(2000),
        "row_cap": _entry(100),
        "allowed_functions": _entry(["count", "sum"]),
    }
    base.update(over)
    return base


def test_repo_config_loads_and_is_provisional() -> None:
    cfg = load_sql_config(THRESHOLDS)
    assert cfg.linker_top_k >= 1 and cfg.row_cap >= 17  # 17 = largest golden result
    assert {"count", "sum", "date_trunc"} <= cfg.allowed_functions
    raw = yaml.safe_load(THRESHOLDS.read_text(encoding="utf-8"))["sql"]
    for key, entry in raw.items():
        assert entry["provisional"] is True, key
        assert entry["rationale"].strip(), key


def test_repo_allow_list_excludes_state_functions() -> None:
    cfg = load_sql_config(THRESHOLDS)
    for bad in ("set_config", "current_setting", "pg_sleep", "pg_read_file", "current_user", "support_team"):
        assert bad not in cfg.allowed_functions


def test_loads_valid_section(tmp_path: Path) -> None:
    cfg = load_sql_config(_write(tmp_path, _section()))
    assert cfg == SqlConfig(3, 0.5, 2000, 100, frozenset({"count", "sum"}))


def test_integer_weight_is_accepted_as_float(tmp_path: Path) -> None:
    assert load_sql_config(_write(tmp_path, _section(linker_keyword_weight=_entry(1)))).linker_keyword_weight == 1.0


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("linker_top_k", 0),
        ("linker_top_k", 101),
        ("linker_top_k", "3"),
        ("linker_keyword_weight", -0.1),
        ("linker_keyword_weight", True),
        ("linker_keyword_weight", "x"),
        ("statement_timeout_ms", 0),
        ("statement_timeout_ms", 60_001),
        ("row_cap", 0),
        ("row_cap", 100_001),
        ("allowed_functions", []),
        ("allowed_functions", "count"),
        ("allowed_functions", ["Count"]),
        ("allowed_functions", ["pg-sleep"]),
        ("allowed_functions", [""]),
    ],
)
def test_rejects_bad_values(tmp_path: Path, key: str, value: object) -> None:
    with pytest.raises(ConfigError):
        load_sql_config(_write(tmp_path, _section(**{key: _entry(value)})))


def test_rejects_missing_entry(tmp_path: Path) -> None:
    sec = _section()
    del sec["row_cap"]
    with pytest.raises(ConfigError, match="row_cap"):
        load_sql_config(_write(tmp_path, sec))


def test_rejects_unprovisional_entry_without_evidence(tmp_path: Path) -> None:
    sec = _section(row_cap={"value": 100, "rationale": "r", "evidence": None})
    with pytest.raises(ConfigError, match="provisional"):
        load_sql_config(_write(tmp_path, sec))


def test_rejects_entry_without_rationale(tmp_path: Path) -> None:
    sec = _section(allowed_functions={"value": ["count"], "evidence": None, "provisional": True})
    with pytest.raises(ConfigError, match="rationale"):
        load_sql_config(_write(tmp_path, sec))


def test_rejects_missing_section(tmp_path: Path) -> None:
    p = tmp_path / "t.yaml"
    p.write_text("other: {}\n", encoding="utf-8")
    with pytest.raises(ConfigError, match="'sql'"):
        load_sql_config(p)
