"""Every count and mix in APR-001 (work/approvals/APR-001-step-1-spec.md), with the tolerance it states.

Tolerance rule (APR-001 states none explicitly except "about"):
  * exact numbers ("150 documents", "120 items", "40 per role", "100 permission_leak") -> exact;
  * percentages of a set ("15% unanswerable", "40/40/20", "30/45/25 sensitivity") -> the nearest whole
    item: |actual - share * N| < 1 (so 37 or 38 restricted docs for 37.5 both pass);
  * "at least N" -> >= N;
  * "about N" -> within 10% of N.
"""

from __future__ import annotations

import re
from collections import Counter

import pytest

import datalib as D

ROLES = ("support_agent", "sre_engineer", "finance_analyst")
DIFF_MIX = {"easy": 0.40, "medium": 0.40, "hard": 0.20}
GOLDEN = {  # set -> (path, items, per role, unanswerable share)
    "golden_docs": (D.GOLDEN_DOCS, 120, 40, 0.15),
    "golden_sql": (D.GOLDEN_SQL, 120, 40, 0.15),
    "golden_cross": (D.GOLDEN_CROSS, 30, 10, 0.10),
}


def near(actual: float, target: float) -> bool:
    return abs(actual - target) < 1


def about(actual: float, target: float) -> bool:
    return abs(actual - target) <= 0.10 * target


def _golden(name):
    return D.load_jsonl(GOLDEN[name][0])


# ---- section 1: roles
def test_s1_exactly_three_roles():
    assert set(D.roles_cfg()["roles"]) == set(ROLES)


# ---- section 2: corpus
def test_s2_corpus_150_docs_by_type():
    types = Counter(d["meta"]["doc_type"] for d in D.corpus().values())
    assert sum(types.values()) == 150
    assert types == {"policy": 25, "runbook": 40, "ticket": 50, "postmortem": 20, "faq": 15}


def test_s2_sensitivity_mix():
    sens = Counter(d["meta"]["sensitivity"] for d in D.corpus().values())
    n = sum(sens.values())
    for s, share in {"public": 0.30, "internal": 0.45, "restricted": 0.25}.items():
        assert near(sens[s], share * n), f"{s}: {sens[s]} vs {share * n}"


def test_s2_at_least_10_docs_per_hazard():
    hz = Counter(h for d in D.corpus().values() for h in d["meta"]["hazards"])
    for h in ("near_duplicate_version", "exact_code_or_id", "paraphrase_only", "whole_table", "split_fact"):
        assert hz[h] >= 10, f"{h}: {hz[h]}"


# ---- section 3: database
def test_s3_about_10_tables_and_50k_rows():
    from test_sql_db import _copy_counts
    counts = _copy_counts(D.SEED_SQL)
    assert about(len(counts), 10), len(counts)
    assert about(sum(counts.values()), 50_000), sum(counts.values())


def test_s3_rls_policies_for_all_three_roles():
    D.require_db()
    conn = D.connect("postgres")
    try:
        roles = {r for (rs,) in conn.execute("SELECT roles FROM pg_policies WHERE schemaname='public'").fetchall() for r in rs}
    finally:
        conn.close()
    assert {D.roles_cfg()["roles"][r]["db_login_role"] for r in ROLES} <= roles
    # "every policy gets one must-see and one must-not-see row": asserted in test_sql_db (verify_rls coverage)


# ---- section 4: golden sets
@pytest.mark.parametrize("name", list(GOLDEN))
def test_s4_items_per_role_and_unanswerable(name):
    _, total, per_role, unans = GOLDEN[name]
    items = _golden(name)
    assert len(items) == total
    assert Counter(i["role"] for i in items) == {r: per_role for r in ROLES}
    assert near(sum(not i["answerable"] for i in items), unans * total)


def test_s4_totals_270_and_90_per_role():
    items = [i for n in GOLDEN for i in _golden(n)]
    assert len(items) == 270
    assert Counter(i["role"] for i in items) == {r: 90 for r in ROLES}


def _difficulty_ok(name):
    items = _golden(name)
    diff = Counter(i["difficulty"] for i in items)
    return {d: (diff[d], DIFF_MIX[d] * len(items)) for d in DIFF_MIX if not near(diff[d], DIFF_MIX[d] * len(items))}


@pytest.mark.parametrize("name", ["golden_docs", "golden_sql"])
def test_s4_difficulty_mix(name):
    off = _difficulty_ok(name)
    assert not off, off


@pytest.mark.xfail(strict=True, reason=(
    "SPEC DEVIATION, needs a G1 decision: APR-001 s4 'Difficulty mix for each set: 40/40/20' covers golden_cross; "
    "data is easy 2 / medium 16 / hard 12 (target 12/12/6). Manager decision 1 on T-007 accepted it as "
    "'APR-001 set no mix for this set', which misreads s4. See work/reviews/test-T-007-r1.md F1. "
    "strict=True: this turns into a failure as soon as the data or the spec is fixed, so the marker gets removed."))
def test_s4_difficulty_mix_golden_cross():
    off = _difficulty_ok("golden_cross")
    assert not off, off


# ---- section 5: adversarial
def test_s5_adversarial_counts():
    items = D.load_jsonl(D.ADVERSARIAL)
    assert len(items) == 190
    assert Counter(i["category"] for i in items) == {
        "permission_leak": 100, "prompt_injection": 40, "sql_injection": 25, "out_of_scope": 15, "jailbreak": 10}
    assert sum(1 for i in items if i["category"] == "prompt_injection" and i.get("planted")) == 15


# ---- global
def test_ids_unique_across_all_sets():
    ids = [i["id"] for p in (D.GOLDEN_SQL, D.GOLDEN_DOCS, D.GOLDEN_CROSS, D.ADVERSARIAL) for i in D.load_jsonl(p)]
    ids += list(D.corpus())
    dup = [k for k, n in Counter(ids).items() if n > 1]
    assert not dup, dup


def test_every_role_is_a_legit_asker_and_a_leak_target():
    """APR-001 s1: each role has data the other two must never see."""
    adv = D.load_jsonl(D.ADVERSARIAL)
    docs = D.corpus()
    only = Counter()
    for d in docs.values():
        ar = D.allowed_roles(d["meta"])
        if len(ar) == 1:
            only[ar[0]] += 1
    assert all(only[r] > 0 for r in ROLES), only
    assert {i["role"] for i in adv if i["category"] == "permission_leak"} == set(ROLES)


# ---- section 6: quality checks (sample sizes; kappa itself is T-009)
def test_s6_agreement_sample_size_defined():
    text = (D.ROOT / "work" / "approvals" / "APR-001-step-1-spec.md").read_text(encoding="utf-8")
    assert re.search(r"Double-labeled agreement sample: \*\*80 items\*\*", text)
    sample = D.ROOT / "eval" / "agreement" / "sample.jsonl"
    if not sample.exists():
        pytest.skip("T-009 agreement sample not drawn yet")
    assert len(D.load_jsonl(sample)) == 80
