"""docker-compose.yml and docker-init.sh stay in sync with config/thresholds.yaml."""

import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

from opsatlas.config import load_store_config

from .conftest import REPO, THRESHOLDS

COMPOSE = REPO / "docker-compose.yml"
INIT = REPO / "src" / "opsatlas" / "store" / "docker-init.sh"


def _service() -> dict[str, Any]:
    svc: dict[str, Any] = yaml.safe_load(COMPOSE.read_text())["services"]["postgres"]
    return svc


def _docker_cfg() -> dict[str, int]:
    raw = yaml.safe_load(THRESHOLDS.read_text())["docker"]
    return {k: int(v["value"]) for k, v in raw.items()}


def test_image_is_pgvector_pg16() -> None:
    assert _service()["image"] == "pgvector/pgvector:pg16"


def test_memory_settings_match_thresholds() -> None:
    svc, cfg = _service(), _docker_cfg()
    assert svc["mem_limit"] == f"{cfg['postgres_mem_limit_mb']}m"
    assert svc["memswap_limit"] == svc["mem_limit"]
    settings = dict(s.split("=", 1) for s in svc["command"] if "=" in s)
    assert settings == {
        "shared_buffers": f"{cfg['postgres_shared_buffers_mb']}MB",
        "work_mem": f"{cfg['postgres_work_mem_mb']}MB",
        "maintenance_work_mem": f"{cfg['postgres_maintenance_work_mem_mb']}MB",
        "max_connections": str(cfg["postgres_max_connections"]),
        "effective_cache_size": f"{cfg['postgres_effective_cache_size_mb']}MB",
    }


def test_memory_fits_laptop_budget() -> None:
    cfg = _docker_cfg()
    # CLAUDE.md: never assume more than ~5 GB free for the whole app stack; Postgres takes <= 25%.
    assert cfg["postgres_mem_limit_mb"] <= 1280
    worst = cfg["postgres_shared_buffers_mb"] + cfg["postgres_maintenance_work_mem_mb"]
    worst += cfg["postgres_max_connections"] * cfg["postgres_work_mem_mb"]
    assert worst < cfg["postgres_mem_limit_mb"]


def test_init_mounts_and_no_secret_in_file() -> None:
    svc = _service()
    vols = svc["volumes"]
    assert "./src/opsatlas/store/docker-init.sh:/docker-entrypoint-initdb.d/10-opsatlas.sh:ro" in vols
    assert "./data/sql:/opsatlas/data/sql:ro" in vols
    assert svc["environment"]["POSTGRES_PASSWORD"].startswith("${OPSATLAS_PG_PASSWORD:?")
    assert all(p.startswith("127.0.0.1:") for p in svc["ports"])


needs_bash = pytest.mark.skipif(shutil.which("bash") is None or shutil.which("awk") is None, reason="needs bash+awk")


def _print_vars(cfg: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(INIT), "--print-store-vars", str(cfg)], capture_output=True, text=True, check=False
    )


@needs_bash
def test_init_script_reads_same_values_as_python() -> None:
    out = _print_vars(THRESHOLDS)
    assert out.returncode == 0, out.stderr
    cfg = load_store_config(THRESHOLDS)
    assert out.stdout.split() == [
        "-v", f"embedding_dim={cfg.embedding_dim}",
        "-v", f"hnsw_m={cfg.hnsw_m}",
        "-v", f"hnsw_ef_construction={cfg.hnsw_ef_construction}",
    ]  # fmt: skip


@needs_bash
def test_init_script_rejects_missing_value(tmp_path: Path) -> None:
    p = tmp_path / "t.yaml"
    p.write_text(THRESHOLDS.read_text().replace("  hnsw_m:\n", "  hnsw_mx:\n"))
    out = _print_vars(p)
    assert out.returncode != 0
    assert "store.hnsw_m" in out.stderr


@needs_bash
def test_init_script_ignores_same_key_in_other_section(tmp_path: Path) -> None:
    p = tmp_path / "t.yaml"
    p.write_text(
        "other:\n  embedding_dim:\n    value: 1\nstore:\n"
        "  embedding_dim:\n    value: 768  # note\n  hnsw_m:\n    value: 8\n  hnsw_ef_construction:\n    value: 32\n"
    )
    out = _print_vars(p)
    assert out.stdout.split()[1] == "embedding_dim=768", out.stderr
