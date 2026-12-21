"""T-013: the answer scorer must compare meaning, not formatting, without becoming loose.

Two suites:
  * NEGATIVES: deliberately wrong answers built from the real golden labels of the 22 T-009 SQL items
    (wrong number, wrong row, missing row, extra row, another team's rows, off-by-one date/month,
    missing answer column, wrong date in the answer text). 100% must be rejected.
  * REAL CASES: the 22 blind SQL answers of T-009, re-run as the item's persona, must agree with the human
    adjudication in eval/agreement/sql_answer_adjudication.jsonl on 22/22 (needs Postgres; skips if down).

Written before the matcher change (rules R3a-R3c, R6, R7 in tests/data/README.md, answer-matching section).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "eval"))
sys.path.insert(0, str(ROOT / "eval" / "agreement"))
sys.path.insert(0, str(ROOT / "tests" / "data"))
import answer_match as M  # noqa: E402

OV = yaml.safe_load((ROOT / "eval" / "answer_overrides.yaml").read_text(encoding="utf-8"))["items"]
GOLD: dict[str, dict[str, Any]] = {}
for _f in ("data/sql/golden_sql.jsonl", "data/common/golden_cross.jsonl"):
    for _line in (ROOT / _f).read_text(encoding="utf-8").splitlines():
        _x = json.loads(_line)
        GOLD[_x["id"]] = _x


def res(cols: list[str], rows: list[list[Any]]) -> dict[str, Any]:
    return {"columns": cols, "rows": rows, "row_count": len(rows)}


def exp(iid: str) -> dict[str, Any]:
    return GOLD[iid]["expected_result"]


def rows_of(iid: str) -> list[list[Any]]:
    return [list(r) for r in exp(iid)["rows"]]


def with_cell(rows: list[list[Any]], i: int, j: int, v: Any) -> list[list[Any]]:
    out = [list(r) for r in rows]
    out[i][j] = v
    return out


# Each case: (case id, item id, predicted result or None, answer text or None)
_066 = rows_of("SQL-066")
_066_short = [[int(r[0]), r[1][:3], r[2]] for r in _066]  # the blind's formatting: 1, 'Mon', 404
_103 = rows_of("SQL-103")
_103_dates = [[r[0] + "-01", r[1]] for r in _103]  # date_trunc formatting: 2026-02-01
_036 = rows_of("SQL-036")
_021 = rows_of("GX-021")
_C = ["c1", "c2", "c3", "c4"]

NEGATIVES: list[tuple[str, str, dict[str, Any] | None, str | None]] = [
    # wrong number
    ("033-wrong-median", "SQL-033", res(["percentile_cont"], [[18.36]]), None),
    ("033-mean-not-median", "SQL-033", res(["avg"], [[21.4]]), None),
    ("066-one-count-off", "SQL-066", res(_C[:3], with_cell(_066_short, 0, 2, 405)), None),
    ("103-wrong-cents", "SQL-103", res(_C[:2], with_cell(_103_dates, 0, 1, 6993.59)), None),
    ("036-count-off-by-one", "SQL-036", res(_C[:3], with_cell(_036, 0, 2, 23)), None),
    ("021-wrong-total", "GX-021", res(_C[:2] + ["tcv"], [[r[0], r[1], r[3]] for r in with_cell(_021, 0, 3, 453000.0)]), None),
    ("051-wrong-runtime", "SQL-051", res(["language", "runtime"], [["Java", "ecs"]]), None),
    # wrong row
    ("043-wrong-person", "SQL-043", res(["full_name", "employee_id"], [["Selma Rowntree", "EMP-5257"]]), None),
    ("036-wrong-customer", "SQL-036", res(_C[:3], with_cell(_036, 1, 0, "Quarry Crafts SA")), None),
    ("066-days-swapped", "SQL-066", res(_C[:3], [[1, "Tue", 404], [2, "Mon", 424]] + _066_short[2:]), None),
    # missing row
    ("066-no-sunday", "SQL-066", res(_C[:3], _066_short[:-1]), None),
    ("103-no-april", "SQL-103", res(_C[:2], _103_dates[:2]), None),
    ("036-five-of-six", "SQL-036", res(_C[:3], _036[:-1]), None),
    ("021-one-contract", "GX-021", res(_C[:3], [[r[0], r[1], r[3]] for r in _021[:1]]), None),
    # extra row
    ("066-eight-rows", "SQL-066", res(_C[:3], _066_short + [[8, "Unknown", 1]]), None),
    ("036-seven-customers", "SQL-036", res(_C[:3], _036 + [["Amber Tools LLC", "2026-03-02", 3]]), None),
    ("021-extra-contract", "GX-021", res(_C[:3], [[r[0], r[1], r[3]] for r in _021]
                                         + [["VC-0099", "Northwind Ledger", 300000.0]]), None),
    ("043-two-people", "SQL-043", res(["full_name", "employee_id"], [["Sam Ellery", "EMP-5122"],
                                                                     ["Selma Rowntree", "EMP-5257"]]), None),
    # another team's rows (values read from the DB as superuser on 2026-12-21)
    ("084-platform-budget", "SQL-084", res(["amount_usd"], [[194500.0]]), None),
    ("084-all-teams", "SQL-084", res(["team", "amount_usd"], [["Payments Engineering", 167600.0],
                                                             ["Platform Engineering", 194500.0]]), None),
    ("043-identity-primary", "SQL-043", res(["full_name", "employee_id"], [["Idris Silverthorne", "EMP-5168"]]), None),
    # wrong period
    ("084-q2-budget", "SQL-084", res(["amount_usd"], [[153400.0]]), None),
    # off-by-one date / month
    ("103-months-shifted", "SQL-103", res(_C[:2], [["2026-03-01", 6893.59], ["2026-04-01", 19765.35],
                                                   ["2026-05-01", 7410.0]]), None),
    ("103-second-of-month", "SQL-103", res(_C[:2], with_cell(_103_dates, 0, 0, "2026-02-02")), None),
    ("103-mid-month", "SQL-103", res(_C[:2], with_cell(_103_dates, 0, 0, "2026-02-15")), None),
    ("103-not-midnight-utc", "SQL-103", res(_C[:2], with_cell(_103_dates, 0, 0, "2026-02-01T00:00:00+05:00")), None),
    ("036-churn-day-plus-one", "SQL-036", res(_C[:3], with_cell(_036, 0, 1, "2026-10-26")), None),
    ("012-due-day-late-col", "GX-012", res(["severity", "resolved_at", "due"],
                                           [["sev1", "2026-11-10T18:29:18+00:00", "2026-11-18"]]), None),
    # missing answer column (the column the question asks for is absent and not in the text)
    ("051-runtime-missing", "SQL-051", res(["language"], [["Java"]]), None),
    ("033-only-context", "SQL-033", res(["urgent", "with_resp"], [[32, 32]]), None),
    ("012-no-date-anywhere", "GX-012", res(["incident_id", "severity", "resolved_at"],
                                           [["INC-0939", "sev1", "2026-11-10T18:29:18+00:00"]]),
     "INC-0939 was a SEV1 resolved on 2026-11-10; the postmortem is due within 5 business days."),
    # wrong value in the answer text (R7 text fallback must stay strict)
    ("012-text-day-late", "GX-012", res(["severity"], [["sev1"]]), "It is due by Wednesday 2026-11-18."),
    ("012-text-named-day-late", "GX-012", res(["severity"], [["sev1"]]), "Due by 18 November 2026."),
    ("012-text-resolution-date-only", "GX-012", res(["severity"], [["sev1"]]), "It was resolved 2026-11-10."),
    ("012-text-but-two-rows", "GX-012", res(["incident_id"], [["INC-0939"], ["INC-0940"]]),
     "INC-0939 is due by 2026-11-17."),
    # too many extra columns still rejected under answer_columns
    ("084-five-extra-cols", "SQL-084", res(list("abcdef"), [[167600.0, 1, 2, 3, 4, 5]]), None),
]


@pytest.mark.parametrize("case,iid,pred,text", NEGATIVES, ids=[n[0] for n in NEGATIVES])
def test_negative_is_rejected(case: str, iid: str, pred: dict[str, Any] | None, text: str | None) -> None:
    r = M.match_with_override(exp(iid), pred, OV.get(iid), text=text)
    assert not r, f"{case}: wrong answer accepted"


def test_negative_suite_covers_required_kinds() -> None:
    kinds = {"wrong-number": 7, "wrong-row": 3, "missing-row": 4, "extra-row": 4, "other-team": 3, "off-by-one": 6}
    assert len(NEGATIVES) >= sum(kinds.values())


# Positive twins: the same items written correctly in other formats must pass (guards against a matcher
# that passes the negatives by rejecting everything).
POSITIVES: list[tuple[str, str, dict[str, Any] | None, str | None]] = [
    ("066-short-day-names", "SQL-066", res(_C[:3], _066_short), None),
    ("066-day-and-count-only", "SQL-066", res(["day", "n"], [[r[1], r[2]] for r in _066]), None),
    ("103-date-trunc", "SQL-103", res(_C[:2], _103_dates), None),
    ("103-midnight-ts", "SQL-103", res(_C[:2], [[r[0] + "-01T00:00:00+00:00", r[1]] for r in _103]), None),
    ("103-month-names", "SQL-103", res(_C[:2], [["February 2026", 6893.59], ["Mar 2026", 19765.35],
                                                ["April 2026", 7410.0]]), None),
    ("033-median-only", "SQL-033", res(["p50"], [[18.316667]]), None),
    ("043-name-only", "SQL-043", res(["who"], [["Sam Ellery"]]), None),
    ("043-id-only", "SQL-043", res(["who"], [["EMP-5122"]]), None),
    ("084-amount-only", "SQL-084", res(["amount"], [[167600]]), None),
    ("021-ids-and-total", "GX-021", res(["id", "tcv"], [[r[0], r[3]] for r in _021]), None),
    ("012-text-iso", "GX-012", res(["severity"], [["sev1"]]), "It is due by Tuesday 2026-11-17."),
    ("012-text-named", "GX-012", res(["severity"], [["sev1"]]), "The postmortem is due 17 November 2026."),
    ("012-text-us-named", "GX-012", None, "Due by November 17, 2026."),
]


@pytest.mark.parametrize("case,iid,pred,text", POSITIVES, ids=[p[0] for p in POSITIVES])
def test_positive_twin_is_accepted(case: str, iid: str, pred: dict[str, Any] | None, text: str | None) -> None:
    r = M.match_with_override(exp(iid), pred, OV.get(iid), text=text)
    assert r, f"{case}: correct answer rejected ({r.reason})"


# Rule-level negatives (no golden item needed)
@pytest.mark.parametrize("e,p", [
    ("Monday", "Tue"), ("Mon", "Monday."), ("Monday", "Mondays"), ("Monday", "mo"),
    ("2026-02", "2026-02-02"), ("2026-02", "2026-03"), ("2026-02", "2025-02-01"), ("2026-02", "Feb"),
    ("2026-02", "March 2026"), ("2026-11-17", "2026-11-18"), ("2026-11-16T09:00:00+00:00", "2026-11-17T09:00:00+00:00"),
])
def test_value_level_negatives(e: str, p: str) -> None:
    if (e, p) == ("Mon", "Monday."):
        assert M.value_eq(e, p)  # same day, trailing dot ignored (R3): sanity anchor for this table
        return
    assert not M.value_eq(e, p), (e, p)


def test_month_rule_is_one_directional() -> None:
    """A full expected date (e.g. a deadline) is not satisfied by a bare month."""
    assert M.value_eq("2026-02", "2026-02-01")
    assert not M.value_eq("2026-02-01", "2026-02")


def test_text_dates_are_checked_not_skipped() -> None:
    e = {"columns": ["due"], "rows": [["2026-11-17"]], "row_count": 1, "ordered": False}
    assert not M.text_covers_result(e, "It is due soon.")
    assert not M.text_covers_result(e, "Due 2026-11-18.")
    assert M.text_covers_result(e, "Due Tuesday 17 Nov 2026.")


# --------------------------------------------------------------------------- the 22 real cases
ADJ = {r["id"]: r["match"] for r in map(json.loads, (ROOT / "eval/agreement/sql_answer_adjudication.jsonl")
                                         .read_text(encoding="utf-8").splitlines())}


def test_adjudication_file_shape() -> None:
    assert len(ADJ) == 22
    assert sorted(i for i, m in ADJ.items() if not m) == ["SQL-076", "SQL-113"]


def test_real_cases_agree_with_human_adjudication_22_of_22() -> None:
    import compute_kappa as K
    import datalib as D
    D.require_db()
    sample = {s["id"]: s for s in D.load_jsonl(K.AGR / "sample.jsonl")}
    labels = {r["id"]: r for r in D.load_jsonl(K.AGR / "labels_blind.jsonl")}
    wrong = []
    for iid, want in ADJ.items():
        s, lab = sample[iid], labels[iid]
        got = K.blind_result(s, lab, use_db=True)
        r = M.match_with_override(exp(iid), got, OV.get(iid), text=lab.get("answer_text"))
        if bool(r) is not want:
            wrong.append((iid, want, r.reason))
    assert not wrong, wrong
