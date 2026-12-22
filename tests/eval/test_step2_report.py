"""Consistency of the Step 2 exit report artefacts (T-024): the threshold table covers every value in
config/thresholds.yaml with the current value and existing evidence files, and step2-summary.json
matches the eval reports it was computed from."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from eval import step2_summary as S  # noqa: E402

TABLE = ROOT / "eval/reports/step2-thresholds.json"
SUMMARY = ROOT / "eval/reports/step2-summary.json"


# The Step 2 exit table (G3, APR-008; thresholds APR-007) covers exactly these sections. Later steps add their own sections
# (Step 3: sql, llm, fewshot) and are checked by their own report tests, not by this frozen table.
STEP2_SECTIONS = ("chunking", "store", "embed", "docker", "retrieval", "rerank")


def _leaves() -> dict[str, Any]:
    cfg = yaml.safe_load((ROOT / "config/thresholds.yaml").read_text(encoding="utf-8"))
    return {f"{g}.{k}": v["value"] for g, vals in cfg.items() if g in STEP2_SECTIONS for k, v in vals.items()}


def test_step2_sections_still_present() -> None:
    cfg = yaml.safe_load((ROOT / "config/thresholds.yaml").read_text(encoding="utf-8"))
    assert set(STEP2_SECTIONS) <= set(cfg)


@pytest.fixture(scope="module")
def table() -> dict[str, dict[str, Any]]:
    return {r["key"]: r for r in json.loads(TABLE.read_text(encoding="utf-8"))["rows"]}


def test_table_covers_every_threshold_with_current_value(table: dict[str, dict[str, Any]]) -> None:
    leaves = _leaves()
    assert set(table) == set(leaves)
    for k, v in leaves.items():
        assert table[k]["value"] == v, k


def test_table_rows_complete(table: dict[str, dict[str, Any]]) -> None:
    for k, r in table.items():
        assert r["proposed_status"] in {"final", "provisional"}, k
        assert r["evidence"] and all((ROOT / e).is_file() for e in r["evidence"]), k
        assert r["number"], k
        if r["proposed_status"] == "provisional":
            assert r["measured_later_in"], k


def test_docker_and_rerank_stay_provisional(table: dict[str, dict[str, Any]]) -> None:
    for k, r in table.items():
        if k.startswith("docker.") or k == "rerank.candidates":
            assert r["proposed_status"] == "provisional", k


def test_summary_matches_source_reports() -> None:
    summ = json.loads(SUMMARY.read_text(encoding="utf-8"))
    assert summ["reports"] == S.REPORTS
    for key in S.REPORTS:
        assert summ["rows"][key] == json.loads(json.dumps(S.row(S.load(key)))), key


def test_summary_paired_reproducible() -> None:
    summ = json.loads(SUMMARY.read_text(encoding="utf-8"))
    a, b = S.load("A"), S.load("B")
    assert summ["paired"]["A->B"] == json.loads(json.dumps(S.pair(a, b, "A->B")))


def test_summary_leaks_zero() -> None:
    summ = json.loads(SUMMARY.read_text(encoding="utf-8"))
    assert all(r["leak_chunks"] == 0 and r["leak_items"] == 0 for r in summ["rows"].values())
