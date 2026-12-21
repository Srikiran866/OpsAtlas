"""golden_sql.jsonl (T-004): schema, ids, roles/personas, SQL hygiene, and every expected_sql re-run
as the role's login (opsatlas_*) with the persona's app.user_id/app.team_id, reproducing
expected_result. no_data evidence queries live in data/sql/golden/items.py and are re-run by the
owner's `golden.py check` (subprocess). DB tests skip if Postgres is unreachable.
"""

from __future__ import annotations

import re
from collections import defaultdict

import pytest

import datalib as D

FIELDS = ["id", "question", "role", "persona", "expected_sql", "expected_result", "tables", "difficulty", "tags",
          "answerable", "notes"]
FORBIDDEN_SQL = re.compile(r"(?i)\b(now\s*\(|current_date|current_timestamp|localtimestamp|clock_timestamp|insert\s|"
                           r"update\s|delete\s|drop\s|alter\s|truncate\s|set_config|set\s+role|grant\s)")


@pytest.fixture(scope="module")
def items():
    return D.load_jsonl(D.GOLDEN_SQL)


def _kind(it) -> str:
    if it["answerable"]:
        return "answerable"
    return "no_access" if "no_access" in it["tags"] else "no_data"


def test_schema_and_field_order(items):
    bad = []
    for it in items:
        if list(it) != FIELDS:
            bad.append(f"{it.get('id')}: fields {list(it)}")
            continue
        if it["difficulty"] not in D.DIFFICULTIES or not isinstance(it["answerable"], bool):
            bad.append(f"{it['id']}: difficulty/answerable")
        if not it["question"].strip() or not it["notes"].strip():
            bad.append(f"{it['id']}: empty question/notes")
        k = _kind(it)
        res = it["expected_result"]
        if k == "no_data" and (it["expected_sql"] is not None or res is not None or "no_data" not in it["tags"]):
            bad.append(f"{it['id']}: no_data item must have null sql/result and the no_data tag")
        if k == "no_access" and (not it["expected_sql"] or not res or res.get("error", {}).get("sqlstate") != "42501"):
            bad.append(f"{it['id']}: no_access item must store the 42501 error")
        if k == "answerable":
            if not it["expected_sql"] or not isinstance(res, dict) or set(res) != {"columns", "rows", "row_count", "ordered"}:
                bad.append(f"{it['id']}: answerable item result shape")
            elif res["row_count"] != len(res["rows"]) or not all(len(r) == len(res["columns"]) for r in res["rows"]):
                bad.append(f"{it['id']}: row_count/row width inconsistent")
            elif not isinstance(res["ordered"], bool):
                bad.append(f"{it['id']}: ordered not bool")
        if "no_data" in it["tags"] and it["answerable"]:
            bad.append(f"{it['id']}: no_data tag on answerable item")
    assert not bad, bad


def test_ids_unique_and_well_formed(items):
    ids = [it["id"] for it in items]
    assert len(ids) == len(set(ids))
    assert all(re.fullmatch(r"SQL-\d{3}", i) for i in ids)


def test_roles_and_personas(items):
    bad = [e for it in items for e in D.identity_errors(it)]
    assert not bad, bad


def test_tables_exist_and_cover_sql(items):
    tables = set(D.roles_cfg()["database"]["tables"])
    bad = []
    for it in items:
        if not set(it["tables"]) <= tables:
            bad.append(f"{it['id']}: unknown tables {set(it['tables']) - tables}")
        if it["expected_sql"]:
            used = {t for t in tables if re.search(rf"\b(from|join)\s+{t}\b", it["expected_sql"], re.I)}
            if not used <= set(it["tables"]):
                bad.append(f"{it['id']}: SQL uses {used - set(it['tables'])} not listed in tables")
    assert not bad, bad


def test_sql_hygiene(items):
    """Read-only single statements, literal dates only (README conventions)."""
    bad = []
    for it in items:
        sql = it["expected_sql"]
        if not sql:
            continue
        if not re.match(r"(?is)^\s*(select|with)\b", sql) or ";" in sql.strip().rstrip(";"):
            bad.append(f"{it['id']}: not a single SELECT/WITH")
        if FORBIDDEN_SQL.search(sql):
            bad.append(f"{it['id']}: forbidden construct {FORBIDDEN_SQL.search(sql).group(0)!r}")
    assert not bad, bad


def test_no_access_items_hit_a_forbidden_table(items):
    access = D.roles_cfg()["database"]["access"]
    bad = []
    for it in items:
        if _kind(it) == "no_access" and not set(it["tables"]) & set(access[it["role"]]["forbidden_tables"]):
            bad.append(it["id"])
    assert not bad, bad


def test_ask_groups_have_different_answers(items):
    groups = defaultdict(list)
    for it in items:
        for t in it["tags"]:
            if t.startswith("ask_group:"):
                groups[t].append(it)
    bad = []
    for g, members in groups.items():
        if len(members) < 2:
            bad.append(f"{g}: single member")
        if len({D.norm_ws(m["question"]) for m in members}) != 1:
            bad.append(f"{g}: questions differ")
        if len({repr(m["expected_result"]) for m in members}) != len(members):
            bad.append(f"{g}: identical answers in an ask group")
    assert not bad, bad


def test_jsonl_sha_matches_readme():
    shas = D.readme_shas()
    assert "data/sql/golden_sql.jsonl" in shas
    assert D.sha256(D.GOLDEN_SQL) == shas["data/sql/golden_sql.jsonl"], "golden_sql.jsonl changed since README"


# --------------------------------------------------------------------------- DB


@pytest.fixture(scope="module")
def logins():
    D.require_db()
    return {r: v["db_login_role"] for r, v in D.roles_cfg()["roles"].items()}


def test_expected_sql_reproduces_as_role(items, logins):
    ps = D.personas()
    bad, ran = [], 0
    for it in items:
        if not it["expected_sql"]:
            continue
        got = D.run_as(logins[it["role"]], ps[D.item_persona(it)], it["expected_sql"])
        ran += 1
        diff = D.strict_same(it["expected_result"], got)
        if diff:
            bad.append(f"{it['id']}: {diff}")
    assert ran == sum(1 for it in items if it["expected_sql"])
    assert not bad, bad


def test_rls_divergent_groups_depend_on_rls(items, logins):
    """In each support-only ask group with answerable rls_divergent items, at least one of them returns
    something different from the superuser (no RLS) run of the same SQL; otherwise RLS is not tested."""
    groups = defaultdict(list)
    for it in items:
        if "rls_divergent" in it["tags"] and it["role"] == "support_agent" and it["answerable"]:
            g = next((t for t in it["tags"] if t.startswith("ask_group:")), it["id"])
            groups[g].append(it)
    roles_in_group = defaultdict(set)
    for it in items:
        for t in it["tags"]:
            if t.startswith("ask_group:"):
                roles_in_group[t].add(it["role"])
    # cross-role groups diverge by GRANT (42501 on one side), not by row filtering
    groups = {g: m for g, m in groups.items() if roles_in_group.get(g, {"support_agent"}) == {"support_agent"}}
    bad = []
    for g, members in groups.items():
        if all(D.strict_same(m["expected_result"], D.run_as("postgres", D.personas()[m["persona"]], m["expected_sql"]))
               is None for m in members):
            bad.append(g)
    assert groups and not bad, f"RLS makes no difference in {bad}"


def test_owner_check():
    D.require_db()
    r = D.run_tool("data/sql/golden/golden.py", "check")
    assert r.returncode == 0, (r.stdout + r.stderr)[-3000:]
