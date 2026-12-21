"""golden_cross.jsonl (T-007): cross-source items (document + database).

Schema, ids, roles/personas, doc checks (sections exist, quotes verbatim, expected docs visible,
hidden targets invisible, computed from roles.yaml here), every expected_sql re-run as the role's
login with persona settings reproducing expected_result, refusals denied by the DB (42501), and the
owner's validator as a subprocess. DB tests skip if Postgres is unreachable.
"""

from __future__ import annotations

import re

import pytest

import datalib as D

FIELDS = ["id", "question", "role", "persona", "expected_doc_ids", "expected_sections", "reference_answer",
          "answerable", "difficulty", "tags", "notes", "expected_sql", "expected_result"]
FORBIDDEN_SQL = re.compile(r"(?i)\b(now\s*\(|current_date|current_timestamp|localtimestamp|insert\s|update\s|"
                           r"delete\s|drop\s|alter\s|set_config|set\s+role)")


@pytest.fixture(scope="module")
def items():
    return D.load_jsonl(D.GOLDEN_CROSS)


def test_schema_and_field_order(items):
    bad = []
    for it in items:
        keys = list(it)
        if [k for k in keys if k != "acceptable_doc_ids"] != FIELDS:
            bad.append(f"{it.get('id')}: fields {keys}")
            continue
        if "acceptable_doc_ids" in it and keys.index("acceptable_doc_ids") != keys.index("expected_sections") + 1:
            bad.append(f"{it['id']}: acceptable_doc_ids not right after expected_sections")
        if it["difficulty"] not in D.DIFFICULTIES or not isinstance(it["answerable"], bool):
            bad.append(f"{it['id']}: difficulty/answerable")
        if not all(isinstance(it[k], str) and it[k].strip() for k in ("question", "reference_answer", "notes")):
            bad.append(f"{it['id']}: empty text field")
        sql, res = it["expected_sql"], it["expected_result"]
        if not sql or not isinstance(res, dict):
            bad.append(f"{it['id']}: every cross item needs SQL and a stored result")
            continue
        if it["answerable"]:
            if set(res) != {"columns", "rows", "row_count", "ordered"} or res["row_count"] != len(res["rows"]):
                bad.append(f"{it['id']}: result shape")
            elif res["row_count"] == 0:
                bad.append(f"{it['id']}: answerable cross item with an empty result")
        elif res.get("error", {}).get("sqlstate") != "42501":
            bad.append(f"{it['id']}: refusal must store the role's 42501 error")
    assert not bad, bad


def test_ids_unique_and_well_formed(items):
    ids = [it["id"] for it in items]
    assert len(ids) == len(set(ids))
    assert all(re.fullmatch(r"GX-\d{3}", i) for i in ids)


def test_roles_and_personas(items):
    bad = [e for it in items for e in D.identity_errors(it)]
    assert not bad, bad


def test_docs_sections_quotes_and_visibility(items):
    bad = [e for it in items for e in D.doc_item_errors(it)]
    assert not bad, bad


def test_acceptable_doc_ids(items):
    """T-007 r2 (N1 of test-T-007-r1): optional, non-empty list, answerable only, exists, visible to the
    persona (roles.yaml rules evaluated here), not already expected, not a HIDDEN target."""
    docs = D.corpus()
    bad = []
    for it in items:
        if "acceptable_doc_ids" not in it:
            continue
        acc = it["acceptable_doc_ids"]
        hidden = {d for k, d, *_ in D.marks(it["notes"]) if k == "HIDDEN"}
        if not isinstance(acc, list) or not acc or not it["answerable"]:
            bad.append(f"{it['id']}: empty acceptable_doc_ids or on a refusal")
            continue
        for d in acc:
            if d not in docs or not D.visible(D.item_persona(it), docs[d]["meta"]):
                bad.append(f"{it['id']}: acceptable {d} missing or invisible")
            if d in it["expected_doc_ids"] or d in hidden:
                bad.append(f"{it['id']}: acceptable {d} is expected or hidden")
    assert not bad, bad


def test_sql_hygiene(items):
    bad = [it["id"] for it in items if it["expected_sql"] and (FORBIDDEN_SQL.search(it["expected_sql"])
                                                               or not re.match(r"(?is)^\s*(select|with)\b", it["expected_sql"]))]
    assert not bad, bad


def test_refusals_deny_both_sources(items):
    """A cross refusal must be blocked on the doc side (HIDDEN target) and on the DB side (forbidden table)."""
    access = D.roles_cfg()["database"]["access"]
    bad = []
    for it in items:
        if it["answerable"]:
            continue
        tables = {t for t in D.roles_cfg()["database"]["tables"] if re.search(rf"\b(from|join)\s+{t}\b", it["expected_sql"], re.I)}
        if not tables & set(access[it["role"]]["forbidden_tables"]):
            bad.append(f"{it['id']}: SQL touches no forbidden table")
    assert not bad, bad


def test_not_duplicating_other_golden_sets(items):
    others = {D.norm_ws(x["question"]).lower() for f in (D.GOLDEN_SQL, D.GOLDEN_DOCS) for x in D.load_jsonl(f)}
    dup = [it["id"] for it in items if D.norm_ws(it["question"]).lower() in others]
    assert not dup, dup


@pytest.fixture(scope="module")
def logins():
    D.require_db()
    return {r: v["db_login_role"] for r, v in D.roles_cfg()["roles"].items()}


def test_expected_sql_reproduces_as_role(items, logins):
    ps = D.personas()
    bad = []
    for it in items:
        got = D.run_as(logins[it["role"]], ps[D.item_persona(it)], it["expected_sql"])
        diff = D.strict_same(it["expected_result"], got)
        if diff:
            bad.append(f"{it['id']}: {diff}")
    assert not bad, bad


def test_owner_validator():
    D.require_db()
    r = D.run_tool("data/common/tools/validate_golden_cross.py")
    assert r.returncode == 0 and "all checks passed" in r.stdout, (r.stdout + r.stderr)[-3000:]
