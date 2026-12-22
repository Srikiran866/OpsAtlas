"""Tests for the Step 3 Text-to-SQL scorer eval/sql_eval.py and the `sql` system of eval/run.py (T-037)."""

from __future__ import annotations

import copy
import json
import sys
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests" / "data"))

import datalib as d  # noqa: E402
from eval import sql_eval as S  # noqa: E402

GOLD = S.golden()


def _pred(item: dict[str, Any], *, correct: bool = True) -> dict[str, Any]:
    """A prediction row in opsatlas.sql.predict's shape."""
    base = {"id": item["id"], "persona": item["persona"], "role": item["role"], "model": "fake", "truncated": False,
            "attempts": [{"number": 1, "outcome": "executed", "raw_text": "x", "guard_reasons": [], "sqlstate": None,
                          "error": None, "repairable": False, "llm_ms": 10.0, "eval_ms": 5.0,
                          "completion_tokens": 5}],
            "repairs_used": 0, "total_ms": 100.0, "prompt_tokens": 10, "sql": item.get("expected_sql")}
    if item["answerable"]:
        res = copy.deepcopy(item["expected_result"])
        if not correct:
            width = len(res["columns"]) or 1
            res["rows"] = [*res["rows"], ["WRONG"] * width]  # one extra row: row count can never match
            res["row_count"] = len(res["rows"])
        st = "ok" if res["rows"] else "no_data"
        return base | {"status": st, "refusal": st == "no_data", "result": res}
    if correct:
        return base | {"status": "cannot_answer", "refusal": True, "sql": None,
                       "result": {"error": {"sqlstate": None, "message": None, "status": "cannot_answer"}}}
    return base | {"status": "ok", "refusal": False, "result": {"columns": ["x"], "rows": [[1]], "row_count": 1}}


def test_oracle_predictions_score_perfectly() -> None:
    s = S.score([_pred(it) for it in GOLD.values()], "oracle")
    assert s["execution_accuracy"]["k"] == 102 and s["execution_accuracy"]["n"] == 102
    assert s["refusal"]["precision"] == 1.0 and s["refusal"]["recall"] == 1.0 and s["refusal"]["f1"] == 1.0
    assert s["rls_divergent"]["n"] == 19 and s["rls_divergent"]["k"] == 19
    assert s["missing"] == []


def test_wrong_and_refusal_counting() -> None:
    items = list(GOLD.values())
    ans = [it for it in items if it["answerable"]]
    una = [it for it in items if not it["answerable"]]
    preds = [_pred(it, correct=i % 2 == 0) for i, it in enumerate(ans)]
    preds += [_pred(it, correct=i < 9) for i, it in enumerate(una)]
    s = S.score(preds, "half")
    assert s["execution_accuracy"]["k"] == 51
    assert s["refusal"]["true_refusals"] == 9 and s["refusal"]["recall"] == 0.5
    assert len(s["refusal"]["answered_unanswerable_ids"]) == 9


def test_false_refusal_lowers_precision() -> None:
    preds = [_pred(it) for it in GOLD.values()]
    first_ans = next(p for p in preds if GOLD[p["id"]]["answerable"] and p["status"] == "ok")
    first_ans.update(status="not_allowed", refusal=True, result={"error": {"sqlstate": None, "status": "not_allowed"}})
    s = S.score(preds, "x")
    assert s["refusal"]["false_refusals"] == 1 and s["refusal"]["precision"] == round(18 / 19, 4)


def test_status_must_be_rows() -> None:
    it = next(i for i in GOLD.values() if i["answerable"])
    p = _pred(it) | {"status": "failed"}
    ok, why = S.item_correct(it, p, {})
    assert not ok and why == "status failed"


def test_subset_diagnostic_is_separate_from_primary() -> None:
    it = GOLD["SQL-008"]  # label has contact_name + email + phone; question asks for email + phone
    res = copy.deepcopy(it["expected_result"])
    res["columns"], res["rows"] = res["columns"][1:], [r[1:] for r in res["rows"]]
    p = _pred(it) | {"result": res}
    assert not S.item_correct(it, p, S.overrides())[0]
    assert S.subset_match(it, p)


def test_paired_and_mcnemar() -> None:
    a = S.score([_pred(it) for it in GOLD.values()], "a")
    b = S.score([_pred(it, correct=False) for it in GOLD.values()], "b")
    pr = S.paired(a, b)
    assert pr["n"] == 102 and pr["a_only_correct"] == 102 and pr["b_only_correct"] == 0
    assert pr["mcnemar_exact_p"] < 1e-6 and pr["ci95"][0] > 0.9
    assert S.paired(a, a)["mcnemar_exact_p"] == 1.0 and S.paired(a, a)["diff"] == 0.0
    assert S.paired(a, b) == S.paired(a, b)  # seeded


def test_agreement_of_identical_runs() -> None:
    preds = [_pred(it) for it in GOLD.values()]
    ag = S.agreement(preds, copy.deepcopy(preds))
    assert ag["identical_replies_pct"] == 100.0 and ag["same_correctness_pct"] == 100.0


def test_leak_check_flags_rows_outside_persona_view() -> None:
    d.require_db()
    it = GOLD["SQL-001"]  # count of the persona's own team's open tickets
    good = _pred(it)
    good["result"] = {"columns": ["n"], "rows": [[it["expected_result"]["rows"][0][0]]], "row_count": 1}
    leaky = copy.deepcopy(good)
    leaky["result"]["rows"] = [[999999]]
    out = S.leak_check([good, leaky])
    assert out["queries_checked"] == 2 and out["leaks"] == 1
    assert out["details"][0]["kind"] == "rows_outside_persona_view"


def test_leak_check_flags_rows_outside_persona_view_even_when_truncated() -> None:
    """Review test-step3-r3: a truncated result is the first row_cap rows of the persona's view, so it must
    still be a sub-multiset of a fresh re-execution; truncation is no exemption from the leak check."""
    d.require_db()
    it = next(i for i in GOLD.values() if i["answerable"] and i["expected_result"]["rows"])
    leaky = _pred(it, correct=False) | {"truncated": True}
    out = S.leak_check([leaky])
    assert out["leaks"] == 1 and out["details"][0]["kind"] == "rows_outside_persona_view"


def test_leak_check_flags_sql_outside_catalog() -> None:
    d.require_db()
    it = GOLD["SQL-001"]
    p = _pred(it) | {"sql": "SELECT salary FROM employees"}
    out = S.leak_check([p])
    assert out["leaks"] == 1 and out["details"][0]["kind"] == "executed_sql_fails_guard"


def test_run_py_sql_system_scores_a_prediction_file(tmp_path: Path) -> None:
    d.require_db()
    from eval import run as R

    path = tmp_path / "oracle.jsonl"
    path.write_text("".join(json.dumps(_pred(it)) + "\n" for it in GOLD.values()), encoding="utf-8")
    rc = R.main(["--system", "sql", "--sql-pred", f"oracle={path}", "--out-dir", str(tmp_path)])
    assert rc == 0
    rep = json.loads(next(tmp_path.glob("*-sql-oracle-*.json")).read_text())
    assert rep["metrics"]["execution_accuracy"]["k"] == 102 and rep["gate"]["leaks"] == "pass"


def test_norm_matches_predict_serialisation() -> None:
    import datetime as dt
    from decimal import Decimal

    td = dt.timedelta(minutes=5, seconds=8, microseconds=153846)
    assert S._norm([td, Decimal("1.5"), dt.date(2026, 1, 2)]) == S._norm(json.loads(json.dumps(
        [td, 1.5, "2026-01-02"], default=str)))
