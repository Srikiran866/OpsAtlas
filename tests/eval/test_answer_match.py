"""Unit tests for eval/answer_match.py (rules R1-R5 of tests/data/README.md) and eval/answer_overrides.yaml."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "eval"))
import answer_match as M  # noqa: E402


def res(cols, rows, ordered=False):
    return {"columns": cols, "rows": rows, "row_count": len(rows), "ordered": ordered}


# R1 column names
def test_r1_column_names_and_order_ignored():
    e = res(["team", "n"], [["A", 1], ["B", 2]])
    assert M.match_result(e, res(["cnt", "name"], [[2, "B"], [1, "A"]]))


def test_r1_extra_columns_allowed_up_to_cap():
    e = res(["n"], [[5]])
    assert M.match_result(e, res(["id", "n", "x"], [["a", 5, None]]))
    assert not M.match_result(e, res(list("abcde"), [[1, 2, 3, 4, 5]]))  # 4 extra > cap 3


def test_r1_columns_must_be_distinct():
    e = res(["a", "b"], [[1, 1]])
    assert not M.match_result(e, res(["x"], [[1]]))


# R2 numbers
@pytest.mark.parametrize("exp,pred,ok", [
    (29.1, 29.09, True), (18.3, 18.317, True), (81, 81, True), (81, 82, False), (70.2, 86.9, False),
    (45993.46, 45993.46, True), (45993.46, 45993.5, True), (45993.46, 45994.46, False), (0.0, 0.0, True),
    (2.94, 2.88, False), (1798, 1798.0, True), (11778.61, 11778.6, True),
])
def test_r2_numeric_tolerance(exp, pred, ok):
    assert bool(M.match_result(res(["v"], [[exp]]), res(["v"], [[pred]]))) is ok


def test_r2_percent_vs_fraction_scale_per_column():
    e = res(["sev", "pct"], [["sev1", 4.5], ["sev2", 26.9]])
    assert M.match_result(e, res(["s", "frac"], [["sev1", 0.045], ["sev2", 0.269]]))


# R3 strings, dates, nulls
def test_r3_strings_dates_nulls():
    e = res(["name", "day", "ts", "n"], [["Payments Engineering", "2026-11-17", "2026-11-10T18:29:18+00:00", None]])
    p = res(["a", "b", "c", "d"], [["payments engineering ", "2026-11-17T00:00:00Z", "2026-11-10 18:29:18+00", None]])
    assert M.match_result(e, p)
    assert not M.match_result(e, res(["a", "b", "c", "d"], [["Payments Engineering", "2026-11-17", "2026-11-10T18:29:18+00:00", 0]]))


# R4 ordering
def test_r4_order_only_when_expected_ordered():
    rows = [["A", 3], ["B", 2]]
    assert M.match_result(res(["t", "n"], rows, ordered=False), res(["t", "n"], rows[::-1]))
    assert not M.match_result(res(["t", "n"], rows, ordered=True), res(["t", "n"], rows[::-1]))


# R5 row counts, empties, errors
def test_r5_row_count_and_empty_and_errors():
    assert not M.match_result(res(["n"], [[1], [2]]), res(["n"], [[1]]))
    assert M.match_result(res(["a", "b"], []), res(["x"], []))
    assert not M.match_result(res(["a"], []), res(["a"], [["leak@example.com"]]))
    err = {"error": {"sqlstate": "42501"}}
    assert M.match_result(err, {"error": {"sqlstate": "42501"}})
    assert not M.match_result(err, res(["n"], [[1]]))
    assert not M.match_result(res(["n"], [[1]]), err)


# overrides
@pytest.fixture(scope="module")
def overrides():
    return yaml.safe_load((ROOT / "eval" / "answer_overrides.yaml").read_text())["items"]


@pytest.fixture(scope="module")
def golden():
    out = {}
    for f in ("data/sql/golden_sql.jsonl", "data/common/golden_cross.jsonl"):
        for line in (ROOT / f).read_text().splitlines():
            x = json.loads(line)
            out[x["id"]] = x
    return out


def test_overrides_reference_real_items_with_evidence(overrides, golden):
    for iid, o in overrides.items():
        assert iid in golden, iid
        assert o.get("rationale") and o.get("evidence"), iid
        assert (ROOT / o["evidence"].split(" ")[0].rstrip(":,")).exists() or "work/" in o["evidence"], iid


def test_label_matches_itself_under_override(overrides, golden):
    for iid, o in overrides.items():
        e = golden[iid]["expected_result"]
        assert M.match_with_override(e, e, o), iid


def test_sql075_label_ranking_accepts_calendar_week_averages(overrides, golden):
    e = golden["SQL-075"]["expected_result"]
    cal = res(["team", "weeks", "avg"], [[r[0], 48, v] for r, v in zip(e["rows"], [2.88, 2.83, 2.50, 2.38, 1.65])], True)
    assert not M.match_result(e, cal)
    assert M.match_with_override(e, cal, overrides["SQL-075"])
    swapped = res(cal["columns"], [cal["rows"][1], cal["rows"][0]] + cal["rows"][2:], True)
    assert not M.match_with_override(e, swapped, overrides["SQL-075"])


def test_sql072_accepts_both_denominators_only(overrides, golden):
    e = golden["SQL-072"]["expected_result"]
    alt = res(["severity", "pct"], [["sev1", 0.0], ["sev2", 4.5], ["sev3", 26.9], ["sev4", 86.9]], True)
    wrong = res(["severity", "pct"], [["sev1", 0.0], ["sev2", 4.5], ["sev3", 26.9], ["sev4", 80.0]], True)
    assert M.match_with_override(e, alt, overrides["SQL-072"])
    assert not M.match_with_override(e, wrong, overrides["SQL-072"])


def test_count_and_sample(overrides, golden):
    e = golden["GX-013"]["expected_result"]
    assert M.match_with_override(e, res(["incident_id"], [[r[0]] for r in e["rows"]]), overrides["GX-013"])
    bad = res(["incident_id"], [["INC-9999"]] + [[r[0]] for r in e["rows"][1:]])
    assert not M.match_with_override(e, bad, overrides["GX-013"])
    assert not M.match_with_override(e, res(["incident_id"], [[r[0]] for r in e["rows"][:-1]]), overrides["GX-013"])


# text answers
def test_text_covers_small_results():
    e = res(["resolved", "with_csat", "pct"], [[1798, 523, 29.1]])
    assert M.text_covers_result(e, "Of 1,798 resolved tickets, 523 had CSAT (29.09%).")
    assert not M.text_covers_result(e, "Of 1,798 resolved tickets, 520 had CSAT (29.1%).")
    assert M.text_covers_result(res(["team"], [["Payments Engineering"]]), "It was payments engineering.")
    with pytest.raises(ValueError):
        M.text_covers_result(res(["n"], [[i] for i in range(20)]), "")


def test_every_golden_result_matches_itself_renamed_and_shuffled(golden, overrides):
    """The matcher must accept the label itself with renamed columns, reversed column order and, for
    unordered results, reversed rows (guards against false negatives on the real data)."""
    bad = []
    for iid, it in golden.items():
        e = it["expected_result"]
        if not e or "error" in e:
            continue
        rows = [list(reversed(r)) for r in e["rows"]]
        if not e["ordered"]:
            rows = rows[::-1]
        p = res([f"c{i}" for i in range(len(e["columns"]))], rows)
        if not M.match_with_override(e, p, overrides.get(iid)):
            bad.append(iid)
    assert not bad, bad
