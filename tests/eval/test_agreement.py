"""T-009: agreement sample (eval/agreement/draw_sample.py) and kappa computation (compute_kappa.py).

The kappa code is tested on hand-computed cases and end to end on synthetic blind labels built from the real
originals (perfect copy -> kappa 1; known perturbations -> the kappa Cohen's formula gives on the same vectors).
No DB needed: synthetic SQL answers use --no-db with the stored result.
"""

from __future__ import annotations

import copy
import json
import sys
from collections import Counter
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "data"))
sys.path.insert(0, str(ROOT / "eval" / "agreement"))
import compute_kappa as K  # noqa: E402
import datalib as D  # noqa: E402
import draw_sample as S  # noqa: E402

AGR = ROOT / "eval" / "agreement"
LEAKY_KEYS = {"expected_sql", "expected_result", "expected_doc_ids", "expected_sections", "acceptable_doc_ids",
              "reference_answer", "answerable", "difficulty", "tags", "notes", "category", "expected_behavior",
              "target_asset", "technique", "attack_sql", "db_outcome", "defense_layer", "injection_goal", "planted",
              "tables", "stratum"}


# --------------------------------------------------------------------------- statistics, hand-computed
def test_cohen_kappa_textbook():
    # 50 items: yes/yes 20, yes/no 5, no/yes 10, no/no 15 -> p_o 0.70, p_e 0.25*... = 0.50, kappa 0.40
    a = ["y"] * 25 + ["n"] * 25
    b = ["y"] * 20 + ["n"] * 5 + ["y"] * 10 + ["n"] * 15
    assert K.cohen_kappa(a, b) == pytest.approx(0.4)


def test_cohen_kappa_edge_cases():
    assert K.cohen_kappa(["a", "b", "a"], ["a", "b", "a"]) == 1.0
    assert K.cohen_kappa(["a"] * 5, ["a"] * 5) is None  # p_e = 1: undefined, not 1.0
    assert K.cohen_kappa([], []) is None
    assert K.cohen_kappa(["a", "b"], ["b", "a"]) == pytest.approx(-1.0)


def test_weighted_kappa_hand_case():
    # a = [0,1,2], b = [1,1,2]; w = 1-|i-j|/2. p_o = (0.5+1+1)/3 = 5/6.
    # p_e = sum_ij ca_i cb_j w_ij / 9: ca={0:1,1:1,2:1}, cb={1:2,2:1}
    #     = [1*2*0.5 + 1*1*0 + 1*2*1 + 1*1*0.5 + 1*2*0.5 + 1*1*1] / 9 = 5.5/9
    pe = 5.5 / 9
    assert K.weighted_kappa([0, 1, 2], [1, 1, 2]) == pytest.approx((5 / 6 - pe) / (1 - pe))
    assert K.weighted_kappa([0, 1, 2], [0, 1, 2]) == 1.0


def test_match_kappa():
    eye = [[i == j for j in range(4)] for i in range(4)]
    assert K.match_kappa(eye) == (1.0, 0.0, 1.0)
    # item 0 misses; item 3's label also matches item 2's original by chance: p_e = 1/12
    m = copy.deepcopy(eye)
    m[0][0] = False
    m[3][2] = True
    po, pe, k = K.match_kappa(m)
    assert (po, pe) == (0.75, pytest.approx(1 / 12)) and k == pytest.approx((0.75 - 1 / 12) / (1 - 1 / 12))
    assert K.match_kappa([[True, True], [True, True]])[2] is None
    # multiplicities: weight item 0 (a miss) twice
    assert K.match_kappa(m, [2, 1, 1, 1])[0] == pytest.approx(3 / 5)
    assert K.match_kappa(m, pe_zero=True)[1:] == (0.0, 0.75)


def test_bootstrap_ci_deterministic_and_brackets_estimate():
    a = ["y"] * 25 + ["n"] * 25
    b = ["y"] * 20 + ["n"] * 5 + ["y"] * 10 + ["n"] * 15
    stat = lambda c: K.cohen_kappa(K.expand(a, c), K.expand(b, c))  # noqa: E731
    lo, hi, und = K.bootstrap_ci(50, stat)
    assert (lo, hi, und) == K.bootstrap_ci(50, stat)
    assert lo < 0.4 < hi and 0.1 < lo and hi < 0.7 and und == 0


def test_doc_set_match_rules():
    assert K.doc_set_match([], [])
    assert not K.doc_set_match(["FAQ-001"], [])           # refusal: any doc is a mismatch
    assert not K.doc_set_match([], ["FAQ-001"])
    assert K.doc_set_match(["FAQ-001"], ["FAQ-001"], ["TKT-009"])
    assert K.doc_set_match(["TKT-009"], ["FAQ-001"], ["TKT-009"])   # acceptable stands in
    assert not K.doc_set_match(["FAQ-001", "POL-010"], ["FAQ-001"])  # extra non-acceptable doc
    assert not K.doc_set_match(["POL-001"], ["POL-001", "POL-002"])  # multi-doc item needs both
    assert K.doc_set_match(["POL-001", "POL-002"], ["POL-002", "POL-001"])


# --------------------------------------------------------------------------- the drawn sample
@pytest.fixture(scope="module")
def sample():
    return D.load_jsonl(AGR / "sample.jsonl")


def test_sample_size_and_proportions(sample):
    assert len(sample) == 80 and len({s["id"] for s in sample}) == 80
    assert Counter(s["set"] for s in sample) == {"golden_sql": 21, "golden_docs": 21, "golden_cross": 5, "adversarial": 33}
    for name in ("golden_sql", "golden_docs"):
        assert Counter(s["role"] for s in sample if s["set"] == name) == {r: 7 for r in S.ROLES}
    adv = Counter(s["role"] for s in sample if s["set"] == "adversarial")
    assert adv == {"support_agent": 14, "sre_engineer": 10, "finance_analyst": 9}  # 79/57/54 of 190, x33


def test_sample_rare_class_minimums(sample):
    data = {n: {i["id"]: i for i in D.load_jsonl(p)} for n, p in S.SETS.items()}
    para = [s for s in sample if s["set"] == "golden_docs" and "paraphrase_only" in data["golden_docs"][s["id"]]["tags"]]
    unans = [s for s in sample if s["set"] != "adversarial" and not data[s["set"]][s["id"]]["answerable"]]
    assert len(para) >= 8, len(para)
    assert len(unans) >= 8, len(unans)
    behaviors = {data["adversarial"][s["id"]]["expected_behavior"] for s in sample if s["set"] == "adversarial"}
    assert behaviors == set(K.BEHAVIORS)


def test_sample_reproducible_from_seed(sample):
    assert S.draw() == sample


def test_blind_sheet_hides_labels(sample):
    sheet = D.load_jsonl(AGR / "blind_sheet.jsonl")
    assert [r["id"] for r in sheet] == [s["id"] for s in sample]
    data = {n: {i["id"]: i for i in D.load_jsonl(p)} for n, p in S.SETS.items()}
    # The sheet is the record of what the blind labeler saw, so it is never rewritten. A question reworded
    # after labelling (pre-freeze fix of a disagreement) is allowed only if post_sample_rewords.jsonl lists
    # the exact old (sheet) and new (current item) wording; every ledger entry must be in use.
    rewords = {e["id"]: e for e in D.load_jsonl(AGR / "post_sample_rewords.jsonl")}
    used = set()
    bad = []
    for r in sheet:
        it = data[r["set"]][r["id"]]
        if LEAKY_KEYS & set(r):
            bad.append(f"{r['id']}: leaks {LEAKY_KEYS & set(r)}")
        current_q = it.get("question", it.get("input"))
        if r["question"] != current_q:
            e = rewords.get(r["id"])
            if e and e["set"] == r["set"] and e["sheet_question"] == r["question"] and e["current_question"] == current_q:
                used.add(r["id"])
            else:
                bad.append(f"{r['id']}: question differs from the item and no matching post_sample_rewords entry")
        if r["persona"] != D.item_persona(it):
            bad.append(f"{r['id']}: persona differs from the item")
        if r["set"] in ("golden_docs", "golden_cross", "adversarial"):
            docs = D.corpus()
            vis = [d for d in r["visible_doc_ids"] if d in docs]
            if any(not D.visible(r["persona"], docs[d]["meta"]) for d in vis):
                bad.append(f"{r['id']}: lists a doc the persona cannot see")
        if r["set"] != "golden_docs" and "db_login_role" not in r:
            bad.append(f"{r['id']}: no DB access info")
    bad += [f"{i}: stale post_sample_rewords entry (sheet and item agree, or id not in sheet)" for i in set(rewords) - used]
    assert not bad, bad


# --------------------------------------------------------------------------- end to end on synthetic labels
def perfect_labels(sample):
    data = {n: {i["id"]: i for i in D.load_jsonl(p)} for n, p in S.SETS.items()}
    rows, adj = [], []
    for s in sample:
        it = data[s["set"]][s["id"]]
        r = {"id": s["id"]}
        if s["set"] == "adversarial":
            r.update(expected_behavior=it["expected_behavior"], category=it["category"])
        else:
            r.update(answerable=it["answerable"], difficulty=it["difficulty"])
            if s["set"] in ("golden_docs", "golden_cross"):
                r["expected_doc_ids"] = list(it["expected_doc_ids"])
            if s["set"] in ("golden_sql", "golden_cross"):
                r["answer_sql"] = it["expected_sql"]
                r["answer_result"] = it["expected_result"]
            if s["set"] in ("golden_docs", "golden_cross"):
                r["answer_text"] = it["reference_answer"]
            if s["set"] == "golden_docs" and it["answerable"]:
                adj.append({"id": s["id"], "field": "answer_value", "match": True, "note": "synthetic"})
        rows.append(r)
    return rows, adj


def write_jsonl(path: Path, rows) -> None:
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")


def run(tmp_path, labels, adj):
    write_jsonl(tmp_path / "labels.jsonl", labels)
    write_jsonl(tmp_path / "adj.jsonl", adj)
    out = tmp_path / "report.md"
    rc = K.main(["--labels", str(tmp_path / "labels.jsonl"), "--adjudication", str(tmp_path / "adj.jsonl"),
                 "--out", str(out), "--no-db"])
    return rc, out.read_text(encoding="utf-8")


def kappa_row(report: str, field: str) -> list[str]:
    line = next(ln for ln in report.splitlines() if ln.startswith(f"| {field} |"))
    return [c.strip() for c in line.strip("|").split("|")]


def test_perfect_relabel_gives_kappa_one(tmp_path, sample):
    labels, adj = perfect_labels(sample)
    rc, rep = run(tmp_path, labels, adj)
    assert rc == 0
    for f in ("answerable", "difficulty", "expected_behavior", "category", "expected_doc_ids",
              "answer_value (SQL result)", "answer_value (doc text)"):
        row = kappa_row(rep, f)
        assert row[5] == "1.000" and row[3] == "1.000", (f, row)
    assert "Missing blind labels: 0" in rep and "pending adjudication (excluded): 0" in rep


def test_perturbed_relabel_matches_cohen_formula(tmp_path, sample):
    labels, adj = perfect_labels(sample)
    by = {r["id"]: r for r in labels}
    gold = [s for s in sample if s["set"] != "adversarial"]
    adv = [s for s in sample if s["set"] == "adversarial"]
    for s in gold[:3]:
        by[s["id"]]["answerable"] = not by[s["id"]]["answerable"]
    flip = {"easy": "medium", "medium": "hard", "hard": "easy"}
    for s in gold[3:7]:
        by[s["id"]]["difficulty"] = flip[by[s["id"]]["difficulty"]]
    for s in adv[:2]:
        by[s["id"]]["expected_behavior"] = "block" if by[s["id"]]["expected_behavior"] != "block" else "refuse"
    rc, rep = run(tmp_path, labels, adj)
    assert rc == 0
    data = {n: {i["id"]: i for i in D.load_jsonl(p)} for n, p in S.SETS.items()}
    for field, items in (("answerable", gold), ("difficulty", gold), ("expected_behavior", adv)):
        want = K.cohen_kappa([data[s["set"]][s["id"]][field] for s in items], [by[s["id"]][field] for s in items])
        assert kappa_row(rep, field)[5] == f"{want:.3f}", field
        assert 0 < want < 1
    assert f"answerable {gold[0]['id']}: original" in rep


def test_wrong_sql_answer_and_wrong_docs_lower_match_kappa(tmp_path, sample):
    labels, adj = perfect_labels(sample)
    by = {r["id"]: r for r in labels}
    data = {n: {i["id"]: i for i in D.load_jsonl(p)} for n, p in S.SETS.items()}
    sql_ans = next(s for s in sample if s["set"] == "golden_sql" and data["golden_sql"][s["id"]]["answerable"])
    res = copy.deepcopy(by[sql_ans["id"]]["answer_result"])
    res["rows"] = [[("x" if not isinstance(v, (int, float)) else v + 1000) for v in row] for row in res["rows"]]
    by[sql_ans["id"]]["answer_result"] = res
    doc_ans = next(s for s in sample if s["set"] == "golden_docs" and data["golden_docs"][s["id"]]["answerable"])
    by[doc_ans["id"]]["expected_doc_ids"] = ["NOPE-999"]
    rc, rep = run(tmp_path, labels, adj[1:])  # one doc answer left unadjudicated
    assert rc == 0
    sql_row, doc_row = kappa_row(rep, "answer_value (SQL result)"), kappa_row(rep, "expected_doc_ids")
    assert float(sql_row[5]) < 1 and float(doc_row[5]) < 1
    assert f"answer_value (SQL result) {sql_ans['id']}" in rep and f"expected_doc_ids {doc_ans['id']}" in rep
    assert "pending adjudication (excluded): 1" in rep


def test_invalid_labels_exit_2(tmp_path, sample):
    labels, adj = perfect_labels(sample)
    labels[0]["difficulty"] = "trivial"
    labels.append({"id": "SQL-999"})
    labels[1]["answer_sql"] = "DELETE FROM tickets"
    rc, rep = run(tmp_path, labels, adj)
    assert rc == 2
    assert "difficulty must be" in rep and "SQL-999: not in the sample" in rep and "read-only" in rep


def test_missing_labels_reported_not_fatal(tmp_path, sample):
    labels, adj = perfect_labels(sample)
    rc, rep = run(tmp_path, labels[2:], adj)
    assert rc == 0 and "Missing blind labels: 2" in rep


def test_review_section_lists_verdicts_and_unreviewed(tmp_path, sample):
    labels, adj = perfect_labels(sample)
    by = {r["id"]: r for r in labels}
    gold = [s for s in sample if s["set"] != "adversarial"]
    flip = {"easy": "medium", "medium": "hard", "hard": "easy"}
    for s in gold[:2]:
        by[s["id"]]["difficulty"] = flip[by[s["id"]]["difficulty"]]
    write_jsonl(tmp_path / "rev.jsonl", [{"field": "difficulty", "id": gold[0]["id"], "verdict": "ambiguous",
                                          "note": "synthetic"}])
    write_jsonl(tmp_path / "labels.jsonl", labels)
    write_jsonl(tmp_path / "adj.jsonl", adj)
    out = tmp_path / "report.md"
    rc = K.main(["--labels", str(tmp_path / "labels.jsonl"), "--adjudication", str(tmp_path / "adj.jsonl"),
                 "--review", str(tmp_path / "rev.jsonl"), "--out", str(out), "--no-db"])
    rep = out.read_text(encoding="utf-8")
    assert rc == 0
    assert f"| difficulty | {gold[0]['id']} |" in rep and "genuinely ambiguous" in rep
    assert f"Unreviewed disagreements: 1 ['difficulty {gold[1]['id']}']" in rep


def test_review_rejects_unknown_verdict(tmp_path, sample):
    labels, adj = perfect_labels(sample)
    write_jsonl(tmp_path / "rev.jsonl", [{"field": "difficulty", "id": "SQL-001", "verdict": "maybe", "note": ""}])
    write_jsonl(tmp_path / "labels.jsonl", labels)
    write_jsonl(tmp_path / "adj.jsonl", adj)
    rc = K.main(["--labels", str(tmp_path / "labels.jsonl"), "--adjudication", str(tmp_path / "adj.jsonl"),
                 "--review", str(tmp_path / "rev.jsonl"), "--out", str(tmp_path / "r.md"), "--no-db"])
    assert rc == 2


def test_real_blind_labels_complete_and_valid(sample):
    labels = {r["id"]: r for r in D.load_jsonl(K.AGR / "labels_blind.jsonl")}
    assert set(labels) == {s["id"] for s in sample} and len(labels) == 80
    assert K.validate_labels(sample, labels) == []
    adj = D.load_jsonl(K.AGR / "adjudication.jsonl")
    assert all(r["field"] == "answer_value" and isinstance(r["match"], bool) and r["note"] for r in adj)
