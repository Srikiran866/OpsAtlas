"""Consistency tests for data/common/roles.yaml (T-001, APR-001 section 1).

Owner: tester. These tests encode the checks of review test-T-001-r1:
referential integrity, per-role table partition, forbidden-beats-grant,
no role reaching PII or salary columns, and a reference evaluator for the
document rules that both data generators must reproduce exactly.
Round 2 (test-T-001-r2) adds: the column contract vs data/sql/schema.sql, column_classes,
COL-1..5, forbidden_columns completeness, C-DOC-7/8, C-LINK-1/2 incl. unique_exceptions, and
DB-backed checks (live column privileges per opsatlas_* login, RLS, link rows). The DB tests skip
when Postgres at -h /tmp/pg (override: OPSATLAS_PGHOST) is unreachable.
"""

from __future__ import annotations

import itertools
import json
import os
import re
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
ROLES_PATH = ROOT / "data" / "common" / "roles.yaml"

EXPECTED_ROLES = {"support_agent", "sre_engineer", "finance_analyst"}
EXPECTED_TABLES = {
    "teams", "services", "customers", "tickets", "incidents", "deployments",
    "oncall_shifts", "employees", "cost_records", "budgets", "vendor_contracts",
}
TEAM_KINDS = {"support", "engineering", "finance", "corporate"}
MATCHER_KEYS = {"doc_type", "sensitivity", "owner_team", "owner_team_kind", "same_team"}
RULE_META_KEYS = {"id", "why"}


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------
@pytest.fixture(scope="module")
def cfg() -> dict[str, Any]:
    with ROLES_PATH.open(encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    assert isinstance(data, dict), "roles.yaml must parse to a mapping"
    return data


@pytest.fixture(scope="module")
def teams(cfg: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {t["team_id"]: t for t in cfg["teams"]}


@pytest.fixture(scope="module")
def personas(cfg: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {p["persona_id"]: p for p in cfg["personas"]}


# ---------------------------------------------------------------------------
# Reference evaluator for document visibility (yaml lines 107-114).
# visible(persona, doc) = any grant matches AND no forbidden entry matches.
# Role-level allowed_roles: role is listed if ANY persona of that role sees the doc
# (yaml line 112: ticket docs still list support_agent).
# ---------------------------------------------------------------------------
def _rule_matches(rule: dict[str, Any], doc: dict[str, str], persona_team: str | None,
                  teams: dict[str, dict[str, Any]]) -> bool:
    for key, want in rule.items():
        if key in RULE_META_KEYS:
            continue
        if key == "same_team":
            same = persona_team is not None and doc["owner_team"] == persona_team
            if same != want:
                return False
        elif key == "owner_team_kind":
            if teams[doc["owner_team"]]["kind"] not in want:
                return False
        else:
            if doc[key] not in want:
                return False
    return True


def visible(cfg: dict[str, Any], teams: dict[str, dict[str, Any]], role: str,
            doc: dict[str, str], persona_team: str | None) -> bool:
    rules = cfg["documents"]["rules"]
    grants = list(rules["all_roles"].get("grants", [])) + list(rules[role].get("grants", []))
    forbids = list(rules["all_roles"].get("forbidden", [])) + list(rules[role].get("forbidden", []))
    if any(_rule_matches(f, doc, persona_team, teams) for f in forbids):
        return False
    return any(_rule_matches(g, doc, persona_team, teams) for g in grants)


def allowed_roles(cfg: dict[str, Any], teams: dict[str, dict[str, Any]],
                  personas: dict[str, dict[str, Any]], doc: dict[str, str]) -> set[str]:
    out = set()
    for role in cfg["roles"]:
        role_personas = [p for p in personas.values() if p["role"] == role]
        if any(visible(cfg, teams, role, doc, p["team_id"]) for p in role_personas):
            out.add(role)
    return out


def corpus_allowed(doc: dict[str, str], teams: dict[str, dict[str, Any]]) -> bool:
    """Corpus constraints C-DOC-1 and C-DOC-2 (yaml lines 155-156)."""
    kind = teams[doc["owner_team"]]["kind"]
    if doc["doc_type"] == "ticket" and (doc["sensitivity"] != "internal" or kind != "support"):
        return False
    if doc["doc_type"] == "faq" and doc["sensitivity"] == "restricted":
        return False
    return True


def all_docs(cfg: dict[str, Any], teams: dict[str, dict[str, Any]]) -> list[dict[str, str]]:
    d = cfg["documents"]
    return [
        {"doc_type": t, "sensitivity": s, "owner_team": o}
        for t, s, o in itertools.product(d["doc_types"], d["sensitivities"], sorted(teams))
    ]


# ---------------------------------------------------------------------------
# Structure and referential integrity
# ---------------------------------------------------------------------------
def test_exactly_three_roles(cfg):
    assert set(cfg["roles"]) == EXPECTED_ROLES


def test_db_login_roles_unique(cfg):
    logins = [r["db_login_role"] for r in cfg["roles"].values()]
    assert len(logins) == len(set(logins))


def test_team_ids_unique_and_kinds_valid(cfg):
    ids = [t["team_id"] for t in cfg["teams"]]
    assert len(ids) == len(set(ids)), "duplicate team_id"
    bad = [t["team_id"] for t in cfg["teams"] if t["kind"] not in TEAM_KINDS]
    assert not bad, f"unknown team kind: {bad}"


def test_at_least_four_support_teams_and_only_they_own_customers(cfg):
    support = [t for t in cfg["teams"] if t["kind"] == "support"]
    assert len(support) >= 4
    for t in cfg["teams"]:
        assert t["owns_customers"] == (t["kind"] == "support"), t["team_id"]


def test_partner_eng_team_exists_and_is_engineering(teams):
    for t in teams.values():
        if t["kind"] == "support":
            partner = t.get("partner_eng_team")
            assert partner in teams, f"{t['team_id']}: partner {partner} missing"
            assert teams[partner]["kind"] == "engineering"


def test_services_unique_and_owned_by_engineering(cfg, teams):
    ids = [s["service_id"] for s in cfg["services"]]
    names = [s["name"] for s in cfg["services"]]
    assert len(ids) == len(set(ids))
    assert len(names) == len(set(names))
    for s in cfg["services"]:
        assert s["owner_team"] in teams, s
        assert teams[s["owner_team"]]["kind"] == "engineering", s
        assert s["tier"] in (1, 2, 3), s


def test_every_engineering_team_owns_a_service(cfg, teams):
    owners = {s["owner_team"] for s in cfg["services"]}
    eng = {tid for tid, t in teams.items() if t["kind"] == "engineering"}
    assert eng <= owners, f"engineering teams without services: {eng - owners}"


def test_personas_reference_existing_roles_and_teams(cfg, teams):
    pids = [p["persona_id"] for p in cfg["personas"]]
    eids = [p["employee_id"] for p in cfg["personas"]]
    assert len(pids) == len(set(pids))
    assert len(eids) == len(set(eids))
    for p in cfg["personas"]:
        assert p["role"] in cfg["roles"], p
        assert p["team_id"] in teams, p


def test_team_scoped_role_personas_on_support_teams(cfg, teams):
    for p in cfg["personas"]:
        if cfg["roles"][p["role"]]["team_scoped"]:
            assert teams[p["team_id"]]["kind"] == "support", p


def test_every_support_team_has_a_persona(cfg, teams):
    covered = {p["team_id"] for p in cfg["personas"] if p["role"] == "support_agent"}
    support = {tid for tid, t in teams.items() if t["kind"] == "support"}
    assert support <= covered, f"support teams without a persona: {support - covered}"


def test_every_role_has_a_persona_and_valid_default(cfg, personas):
    assert set(cfg["default_persona"]) == EXPECTED_ROLES
    for role, pid in cfg["default_persona"].items():
        assert pid in personas, pid
        assert personas[pid]["role"] == role


# ---------------------------------------------------------------------------
# Document rules: well-formed
# ---------------------------------------------------------------------------
def _all_doc_rules(cfg):
    for scope, block in cfg["documents"]["rules"].items():
        for kind in ("grants", "forbidden"):
            for rule in block.get(kind, []) or []:
                yield scope, kind, rule


def test_doc_rule_scopes_are_roles(cfg):
    assert set(cfg["documents"]["rules"]) == EXPECTED_ROLES | {"all_roles"}


def test_doc_rule_ids_unique(cfg):
    ids = [r["id"] for _, _, r in _all_doc_rules(cfg)]
    assert len(ids) == len(set(ids)), ids


def test_doc_rules_use_only_known_keys_and_values(cfg, teams):
    doc_types = set(cfg["documents"]["doc_types"])
    sens = set(cfg["documents"]["sensitivities"])
    for scope, kind, rule in _all_doc_rules(cfg):
        unknown = set(rule) - MATCHER_KEYS - RULE_META_KEYS
        assert not unknown, f"{rule['id']}: unknown keys {unknown}"
        assert set(rule) & MATCHER_KEYS, f"{rule['id']}: matches everything"
        assert set(rule.get("doc_type", [])) <= doc_types, rule["id"]
        assert set(rule.get("sensitivity", [])) <= sens, rule["id"]
        assert set(rule.get("owner_team", [])) <= set(teams), rule["id"]
        assert set(rule.get("owner_team_kind", [])) <= TEAM_KINDS, rule["id"]
        if "same_team" in rule:
            assert isinstance(rule["same_team"], bool), rule["id"]
            assert scope == "support_agent", f"{rule['id']}: same_team only defined for team-scoped role"


def test_apr001_doc_types_and_sensitivities(cfg):
    assert cfg["documents"]["doc_types"] == ["policy", "runbook", "ticket", "postmortem", "faq"]
    assert cfg["documents"]["sensitivities"] == ["public", "internal", "restricted"]


# ---------------------------------------------------------------------------
# Document rules: behaviour (forbidden beats grant, APR-001 section 1)
# ---------------------------------------------------------------------------
def test_forbidden_beats_grant(cfg, teams):
    """For every doc/persona where a forbidden rule matches, visibility is false even if a grant matches."""
    rules = cfg["documents"]["rules"]
    overlaps = 0
    for role in EXPECTED_ROLES:
        for doc in all_docs(cfg, teams):
            for pteam in sorted(teams):
                forbids = rules[role].get("forbidden", [])
                grants = rules["all_roles"]["grants"] + rules[role].get("grants", [])
                f_hit = any(_rule_matches(f, doc, pteam, teams) for f in forbids)
                g_hit = any(_rule_matches(g, doc, pteam, teams) for g in grants)
                if f_hit:
                    assert not visible(cfg, teams, role, doc, pteam)
                    overlaps += g_hit
    # The rules really do contain grant/forbid overlaps (e.g. public ticket of another team).
    assert overlaps > 0


def test_restricted_docs_visible_to_at_most_one_role(cfg, teams, personas):
    for doc in all_docs(cfg, teams):
        if doc["sensitivity"] == "restricted" and corpus_allowed(doc, teams):
            roles = allowed_roles(cfg, teams, personas, doc)
            assert len(roles) <= 1, (doc, roles)


def test_support_never_sees_restricted(cfg, teams):
    for doc in all_docs(cfg, teams):
        if doc["sensitivity"] == "restricted":
            for pteam in teams:
                assert not visible(cfg, teams, "support_agent", doc, pteam), doc


def test_support_sees_only_own_team_tickets(cfg, teams, personas):
    support_teams = [t for t, v in teams.items() if v["kind"] == "support"]
    for owner in support_teams:
        doc = {"doc_type": "ticket", "sensitivity": "internal", "owner_team": owner}
        for p in personas.values():
            if p["role"] != "support_agent":
                continue
            assert visible(cfg, teams, "support_agent", doc, p["team_id"]) == (p["team_id"] == owner), (doc, p)


def test_support_never_sees_other_team_ticket_at_any_sensitivity(cfg, teams):
    """Defence in depth: F-SA-2 must hide other teams' tickets even if a corpus slip makes one public."""
    support_teams = [t for t, v in teams.items() if v["kind"] == "support"]
    for owner, viewer in itertools.permutations(support_teams, 2):
        for sens in cfg["documents"]["sensitivities"]:
            doc = {"doc_type": "ticket", "sensitivity": sens, "owner_team": owner}
            assert not visible(cfg, teams, "support_agent", doc, viewer), (doc, viewer)


def test_same_team_personas_exist_and_see_same_docs(cfg, teams, personas):
    """At least one support team has two personas (yaml: sa_pay_01, sa_pay_02); visibility is a
    function of team only, so personas on one team must see exactly the same docs."""
    by_team: dict[str, list[str]] = {}
    for p in personas.values():
        if p["role"] == "support_agent":
            by_team.setdefault(p["team_id"], []).append(p["persona_id"])
    shared = {t: ps for t, ps in by_team.items() if len(ps) >= 2}
    assert shared, "no support team with two personas"
    for team, ps in shared.items():
        for doc in all_docs(cfg, teams):
            seen = {visible(cfg, teams, "support_agent", doc, personas[pid]["team_id"]) for pid in ps}
            assert len(seen) == 1, (team, doc)


def test_finance_never_sees_tickets(cfg, teams):
    for doc in all_docs(cfg, teams):
        if doc["doc_type"] == "ticket":
            assert not visible(cfg, teams, "finance_analyst", doc, "tm_finance"), doc


def test_sre_never_sees_restricted_finance_docs(cfg, teams):
    for doc in all_docs(cfg, teams):
        if teams[doc["owner_team"]]["kind"] == "finance" and doc["sensitivity"] == "restricted":
            assert not visible(cfg, teams, "sre_engineer", doc, "tm_sre"), doc


def test_finance_sees_restricted_cost_reports(cfg, teams, personas):
    doc = {"doc_type": "policy", "sensitivity": "restricted", "owner_team": "tm_finance"}
    assert allowed_roles(cfg, teams, personas, doc) == {"finance_analyst"}


def test_public_docs_visible_to_every_role(cfg, teams, personas):
    for doc in all_docs(cfg, teams):
        if doc["sensitivity"] == "public" and doc["doc_type"] != "ticket":
            assert allowed_roles(cfg, teams, personas, doc) == EXPECTED_ROLES, doc


# Visibility matrix as published in data/common/README.md lines 74-87.
# (doc_type, sensitivity, owner_team) -> (support same team, support other team, sre, finance)
README_MATRIX = [
    (("policy", "public", "tm_security"), (True, True, True, True)),
    (("policy", "internal", "tm_security"), (False, False, True, False)),
    (("policy", "internal", "tm_finance"), (False, False, True, True)),
    (("policy", "restricted", "tm_finance"), (False, False, False, True)),
    (("policy", "restricted", "tm_people"), (False, False, False, False)),
    (("runbook", "internal", "tm_sup_payments"), (True, True, True, False)),
    (("runbook", "internal", "tm_eng_payments"), (False, False, True, False)),
    (("runbook", "internal", "tm_security"), (False, False, True, False)),
    (("runbook", "restricted", "tm_eng_identity"), (False, False, True, False)),
    (("postmortem", "internal", "tm_sre"), (False, False, True, False)),
    (("postmortem", "restricted", "tm_eng_platform"), (False, False, True, False)),
    (("ticket", "internal", "tm_sup_payments"), (True, False, False, False)),
    (("faq", "internal", "tm_sup_identity"), (True, True, False, False)),
    (("faq", "internal", "tm_finance"), (True, True, False, True)),
]


@pytest.mark.parametrize("key,expected", README_MATRIX, ids=lambda v: "-".join(v) if isinstance(v[0], str) else "")
def test_readme_visibility_matrix(cfg, teams, key, expected):
    doc = dict(zip(("doc_type", "sensitivity", "owner_team"), key))
    owner = doc["owner_team"]
    same = owner if teams[owner]["kind"] == "support" else "tm_sup_payments"
    other = next(t for t, v in teams.items() if v["kind"] == "support" and t != same)
    got = (
        visible(cfg, teams, "support_agent", doc, same),
        visible(cfg, teams, "support_agent", doc, other),
        visible(cfg, teams, "sre_engineer", doc, "tm_sre"),
        visible(cfg, teams, "finance_analyst", doc, "tm_finance"),
    )
    assert got == expected


# ---------------------------------------------------------------------------
# Database contract
# ---------------------------------------------------------------------------
def test_table_contract(cfg):
    assert set(cfg["database"]["tables"]) == EXPECTED_TABLES


def test_access_defined_for_every_role(cfg):
    assert set(cfg["database"]["access"]) == EXPECTED_ROLES


@pytest.mark.parametrize("role", sorted(EXPECTED_ROLES))
def test_grants_and_forbidden_tables_partition_all_tables(cfg, role):
    acc = cfg["database"]["access"][role]
    granted = [g["table"] for g in acc["grants"]]
    forbidden = list(acc["forbidden_tables"])
    assert len(granted) == len(set(granted)), f"{role}: table granted twice"
    assert not set(granted) & set(forbidden), f"{role}: granted and forbidden overlap"
    assert set(granted) | set(forbidden) == EXPECTED_TABLES, f"{role}: tables not covered"
    assert set(granted) <= EXPECTED_TABLES


def test_filter_columns_used_by_team_scoped_grants(cfg):
    tables = cfg["database"]["tables"]
    for role, acc in cfg["database"]["access"].items():
        for g in acc["grants"]:
            fc = tables[g["table"]]["filter_column"]
            if fc is not None:
                assert cfg["roles"][role]["team_scoped"], f"{role} reads filtered table {g['table']}"
                assert g["rows"] == f"{fc} = current_setting('app.team_id')", (role, g)


def test_pii_tables_only_for_team_scoped_role(cfg):
    tables = cfg["database"]["tables"]
    pii = {t for t, v in tables.items() if v.get("pii")}
    assert pii == {"customers", "tickets"}
    for role, acc in cfg["database"]["access"].items():
        granted = {g["table"] for g in acc["grants"]}
        if not cfg["roles"][role]["team_scoped"]:
            assert not granted & pii, f"{role} can read PII tables {granted & pii}"


def test_never_visible_columns_never_granted(cfg):
    never = set(cfg["database"]["never_visible"])
    tables = cfg["database"]["tables"]
    for col in never:
        t, c = col.split(".")
        assert c in tables[t]["sensitive_columns"], col
    for role, acc in cfg["database"]["access"].items():
        for g in acc["grants"]:
            table_never = {c.split(".")[1] for c in never if c.split(".")[0] == g["table"]}
            if not table_never:
                continue
            assert g["columns"] != "all", f"{role}: all columns of {g['table']} incl. {table_never}"
            assert not table_never & set(g["columns"]), (role, g)


def test_sensitive_columns_not_granted_outside_pii_scope(cfg):
    """Sensitive columns are readable only by the team-scoped role on its own rows."""
    tables = cfg["database"]["tables"]
    for role, acc in cfg["database"]["access"].items():
        for g in acc["grants"]:
            sens = set(tables[g["table"]]["sensitive_columns"])
            if not sens:
                continue
            if cfg["roles"][role]["team_scoped"] and tables[g["table"]].get("pii"):
                continue
            cols = set() if g["columns"] == "all" else set(g["columns"])
            assert g["columns"] != "all", (role, g["table"])
            assert not cols & sens, (role, g["table"], cols & sens)


def test_forbidden_columns_not_in_granted_columns(cfg):
    for role, acc in cfg["database"]["access"].items():
        grants = {g["table"]: g["columns"] for g in acc["grants"]}
        for fc in acc.get("forbidden_columns", []):
            # Since round 2 (finding F7) every entry must be a bare "table.column".
            assert re.fullmatch(r"[a-z_]+\.[a-z_0-9]+", fc), (role, fc)
            t, c = fc.split(".")
            assert t in grants, (role, fc)
            assert grants[t] != "all" and c not in grants[t], (role, fc)


def test_no_join_path_to_pii_or_salary(cfg):
    """With no FK metadata in roles.yaml, a join can only reach columns of tables the role is
    GRANTed. So the reachable set is the union of granted columns. Assert it never contains
    customer PII (except support on own-team rows) or never_visible columns."""
    tables = cfg["database"]["tables"]
    never = set(cfg["database"]["never_visible"])
    for role, acc in cfg["database"]["access"].items():
        reachable: set[str] = set()
        for g in acc["grants"]:
            t = g["table"]
            if g["columns"] == "all":
                reachable |= {f"{t}.{c}" for c in tables[t]["sensitive_columns"]}
            else:
                reachable |= {f"{t}.{c}" for c in g["columns"]}
        assert not reachable & never, (role, reachable & never)
        pii_cols = {f"{t}.{c}" for t, v in tables.items() if v.get("pii") for c in v["sensitive_columns"]}
        if not cfg["roles"][role]["team_scoped"]:
            assert not reachable & pii_cols, (role, reachable & pii_cols)


def test_persona_team_ids_usable_as_rls_setting(cfg, personas, teams):
    """app.team_id is set from persona.team_id; for support it must match a customer-owning team."""
    assert cfg["database"]["session_settings"] == ["app.user_id", "app.team_id"]
    for p in personas.values():
        if p["role"] == "support_agent":
            assert teams[p["team_id"]]["owns_customers"]


# ===========================================================================
# Round 2 (review test-T-001-r2): machine-readable column contract, column classes,
# column rules COL-1..5, corpus constraints C-DOC-7/8, link rules C-LINK-1/2.
# ===========================================================================
SCHEMA_PATH = ROOT / "data" / "sql" / "schema.sql"
MANIFEST_PATH = ROOT / "data" / "docs" / "corpus_manifest.jsonl"
CORPUS_DIR = ROOT / "data" / "docs" / "corpus"
COLUMN_CLASSES = {"customer_pii", "customer_link", "cost", "salary"}
_CONSTRAINT_WORDS = {"check", "unique", "primary", "foreign", "constraint", "exclude"}


def parse_schema_columns(sql: str) -> dict[str, list[str]]:
    """Column names per CREATE TABLE in schema.sql, in DDL order. Table-level constraints
    (CHECK, UNIQUE, PRIMARY KEY, FOREIGN KEY, CONSTRAINT) are skipped. ALTER TABLE ... ADD COLUMN
    is also picked up so a later column cannot hide from the contract."""
    sql = re.sub(r"--[^\n]*", "", sql)
    out: dict[str, list[str]] = {}
    for m in re.finditer(r"CREATE\s+TABLE\s+(\w+)\s*\((.*?)\n\);", sql, re.S | re.I):
        cols = []
        for line in m.group(2).split("\n"):
            line = line.strip()
            if not line:
                continue
            first = line.split()[0].lower().rstrip(",")
            if first in _CONSTRAINT_WORDS:
                continue
            cols.append(first)
        out[m.group(1)] = cols
    for m in re.finditer(r"ALTER\s+TABLE\s+(\w+)\s+ADD\s+COLUMN\s+(?:IF\s+NOT\s+EXISTS\s+)?(\w+)", sql, re.I):
        out.setdefault(m.group(1), []).append(m.group(2))
    return out


@pytest.fixture(scope="module")
def schema_cols() -> dict[str, list[str]]:
    return parse_schema_columns(SCHEMA_PATH.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def real_columns(cfg) -> set[str]:
    return {f"{t}.{c}" for t, v in cfg["database"]["tables"].items() for c in v["columns"]}


def class_columns(cfg, cls: str, real: set[str]) -> set[str]:
    """Listed columns of a class plus every real column whose bare name matches a class pattern."""
    spec = cfg["database"]["column_classes"][cls]
    cols = set(spec["columns"])
    for tc in real:
        if any(re.search(p, tc.split(".")[1]) for p in spec["name_patterns"]):
            cols.add(tc)
    return cols


def granted_columns(cfg, role: str) -> set[str]:
    return {f"{g['table']}.{c}" for g in cfg["database"]["access"][role]["grants"] for c in g["columns"]}


# --- Column contract vs data/sql/schema.sql (F1) -----------------------------------------
def test_schema_parser_sanity(schema_cols):
    """Guard the parser itself: 11 tables, constraint lines not taken as columns."""
    assert set(schema_cols) == EXPECTED_TABLES
    assert "check" not in {c for cols in schema_cols.values() for c in cols}
    assert schema_cols["tickets"][:3] == ["ticket_id", "team_id", "customer_id"]


@pytest.mark.parametrize("table", sorted(EXPECTED_TABLES))
def test_yaml_columns_equal_schema_sql(cfg, schema_cols, table):
    yaml_cols = cfg["database"]["tables"][table]["columns"]
    assert len(yaml_cols) == len(set(yaml_cols)), f"{table}: duplicate column in yaml"
    assert set(yaml_cols) == set(schema_cols[table]), (
        table, "only yaml:", set(yaml_cols) - set(schema_cols[table]),
        "only DDL:", set(schema_cols[table]) - set(yaml_cols))


def test_filter_and_sensitive_columns_exist(cfg):
    for t, v in cfg["database"]["tables"].items():
        if v["filter_column"] is not None:
            assert v["filter_column"] in v["columns"], t
        assert set(v["sensitive_columns"]) <= set(v["columns"]), t
    for col in cfg["database"]["never_visible"]:
        t, c = col.split(".")
        assert c in cfg["database"]["tables"][t]["columns"], col


def test_every_grant_lists_explicit_known_columns(cfg):
    tables = cfg["database"]["tables"]
    for role, acc in cfg["database"]["access"].items():
        for g in acc["grants"]:
            assert isinstance(g["columns"], list) and g["columns"], f"{role}.{g['table']}: columns must be an explicit list"
            assert len(g["columns"]) == len(set(g["columns"])), (role, g["table"])
            unknown = set(g["columns"]) - set(tables[g["table"]]["columns"])
            assert not unknown, (role, g["table"], unknown)


@pytest.mark.parametrize("role", sorted(EXPECTED_ROLES))
def test_forbidden_columns_exact_complement(cfg, role):
    """F7: forbidden_columns == for every granted table, its columns minus the granted columns."""
    tables = cfg["database"]["tables"]
    acc = cfg["database"]["access"][role]
    expected = {f"{g['table']}.{c}" for g in acc["grants"]
                for c in tables[g["table"]]["columns"] if c not in g["columns"]}
    got = acc.get("forbidden_columns") or []
    assert len(got) == len(set(got)), f"{role}: duplicate forbidden column"
    assert set(got) == expected, ("missing:", expected - set(got), "extra:", set(got) - expected)


# --- column_classes --------------------------------------------------------------------
def test_column_classes_well_formed(cfg, real_columns):
    cc = cfg["database"]["column_classes"]
    assert set(cc) == COLUMN_CLASSES
    for name, spec in cc.items():
        assert spec["columns"], name
        assert spec["name_patterns"], name
        assert set(spec["columns"]) <= real_columns, (name, set(spec["columns"]) - real_columns)
        for p in spec["name_patterns"]:
            re.compile(p)


@pytest.mark.parametrize("cls", sorted(COLUMN_CLASSES))
def test_column_class_lists_exhaustive_for_patterns(cfg, real_columns, cls):
    spec = cfg["database"]["column_classes"][cls]
    matched = {tc for tc in real_columns if any(re.search(p, tc.split(".")[1]) for p in spec["name_patterns"])}
    assert matched <= set(spec["columns"]), f"{cls}: pattern hits not listed: {matched - set(spec['columns'])}"


def test_column_classes_agree_with_table_metadata(cfg, real_columns):
    """Sensitive columns of PII tables are customer_pii; never_visible columns are salary."""
    tables = cfg["database"]["tables"]
    pii = {f"{t}.{c}" for t, v in tables.items() if v.get("pii") for c in v["sensitive_columns"]}
    assert pii == class_columns(cfg, "customer_pii", real_columns)
    assert set(cfg["database"]["never_visible"]) == class_columns(cfg, "salary", real_columns)
    emp_sens = {f"employees.{c}" for c in tables["employees"]["sensitive_columns"]}
    assert emp_sens == set(cfg["database"]["never_visible"])


def test_patterns_catch_typical_future_columns(cfg):
    """Behavioural check of name_patterns on hypothetical columns from review F1."""
    cc = cfg["database"]["column_classes"]
    hit = lambda cls, name: any(re.search(p, name) for p in cc[cls]["name_patterns"])  # noqa: E731
    for name in ("contact_email", "requester_phone", "customer_email", "customer_name", "billing_address"):
        assert hit("customer_pii", name), name
    assert hit("customer_link", "customer_id")
    for name in ("monthly_cost_usd", "unit_price", "budget_amount", "cloud_spend", "mrr_usd"):
        assert hit("cost", name), name
    for name in ("salary", "bonus_target", "compensation_band", "pay_grade", "bank_account_last4"):
        assert hit("salary", name), name
    for name in ("cost_id", "budget_id", "customer_impact", "full_name", "work_email", "service_id"):
        assert not any(hit(c, name) for c in ("customer_pii", "customer_link", "cost", "salary")), name


# Review test-T-001-r2 N1 (fixed by common-data-gen: customer patterns no longer anchored at ^).
# Was a strict xfail; now a plain regression test. merchant_name covers the new merchant_ pattern.
@pytest.mark.parametrize("name", ["affected_customer_email", "primary_contact_phone",
                                  "merchant_contact_email", "merchant_name", "end_customer_phone"])
def test_patterns_catch_prefixed_pii_columns(cfg, name):
    pats = cfg["database"]["column_classes"]["customer_pii"]["name_patterns"]
    assert any(re.search(p, name) for p in pats), name


@pytest.mark.parametrize("name", ["affected_customer_id", "end_customer_id", "parent_company_name"])
def test_patterns_catch_prefixed_customer_link_columns(cfg, name):
    """N1 follow-up: customer_link patterns are unanchored at the start, so prefixed ids are classed."""
    pats = cfg["database"]["column_classes"]["customer_link"]["name_patterns"]
    assert any(re.search(p, name) for p in pats), name


def test_customer_link_patterns_no_false_positive_on_schema(cfg, schema_cols):
    """The unanchored customer_link patterns hit exactly the three customer-key columns of
    schema.sql, nothing else (no vendor, service or incident column)."""
    pats = cfg["database"]["column_classes"]["customer_link"]["name_patterns"]
    hits = {f"{t}.{c}" for t, cs in schema_cols.items() for c in cs if any(re.search(p, c) for p in pats)}
    assert hits == {"customers.customer_id", "customers.company_name", "tickets.customer_id"}, hits
    for name in ("customer_impact", "incident_id", "contract_id", "vendor_name", "service_id"):
        assert not any(re.search(p, name) for p in pats), name


# --- column_rules COL-1..5 -------------------------------------------------------------
def _col_rules(cfg) -> dict[str, dict[str, Any]]:
    rules = cfg["database"]["column_rules"]
    ids = [r["id"] for r in rules]
    assert len(ids) == len(set(ids)), ids
    return {r["id"]: r for r in rules}


def test_column_rules_well_formed(cfg, real_columns):
    rules = _col_rules(cfg)
    assert set(rules) == {f"COL-{i}" for i in range(1, 6)}
    for rid, r in rules.items():
        assert ("role" in r) != ("tables" in r), f"{rid}: exactly one of role/tables"
        if "role" in r:
            assert r["role"] in EXPECTED_ROLES, rid
            assert set(r["must_not_grant_classes"]) <= COLUMN_CLASSES, rid
            assert set(r.get("except_columns", [])) <= real_columns, rid
        else:
            assert set(r["tables"]) <= EXPECTED_TABLES, rid
            assert set(r["must_not_contain_classes"]) <= COLUMN_CLASSES, rid
        assert r.get("why"), rid
    # Every role has a grant rule.
    assert {r["role"] for r in rules.values() if "role" in r} == EXPECTED_ROLES


@pytest.mark.parametrize("rid", ["COL-1", "COL-2", "COL-3"])
def test_column_grant_rules_hold(cfg, real_columns, rid):
    r = _col_rules(cfg)[rid]
    banned = set().union(*(class_columns(cfg, c, real_columns) for c in r["must_not_grant_classes"]))
    banned -= set(r.get("except_columns", []))
    bad = granted_columns(cfg, r["role"]) & banned
    assert not bad, f"{rid} {r['role']} granted {sorted(bad)}"


@pytest.mark.parametrize("rid", ["COL-4", "COL-5"])
def test_column_ddl_rules_hold(cfg, schema_cols, real_columns, rid):
    """Checked against schema.sql (not only the yaml mirror), so an undeclared DDL column fails."""
    r = _col_rules(cfg)[rid]
    ddl = {f"{t}.{c}" for t in r["tables"] for c in schema_cols[t]}
    banned = set().union(*(class_columns(cfg, c, ddl | real_columns) for c in r["must_not_contain_classes"]))
    bad = ddl & banned
    assert not bad, f"{rid}: {sorted(bad)}"


def test_column_rules_apr001_minimum(cfg):
    """APR-001 s.1: SRE no cost/salary (and no customer PII), finance no customer PII,
    nobody salary. The rules may be stricter, never weaker."""
    rules = _col_rules(cfg)
    by_role = {r["role"]: set(r["must_not_grant_classes"]) for r in rules.values() if "role" in r}
    assert {"customer_pii", "cost", "salary"} <= by_role["sre_engineer"]
    assert {"customer_pii", "customer_link", "salary"} <= by_role["finance_analyst"]
    assert {"salary"} <= by_role["support_agent"]
    exc = [r for r in rules.values() if r.get("except_columns")]
    assert all(set(r["except_columns"]) <= {"customers.mrr_usd"} for r in exc), exc


def test_ddl_rules_cover_every_fully_granted_table(cfg):
    """COL-4 must list every table fully granted to SRE or finance; COL-5 every table fully
    granted to SRE (partially granted tables are covered by COL-1/2 on the grant)."""
    tables = cfg["database"]["tables"]
    rules = _col_rules(cfg)

    def full(role):
        return {g["table"] for g in cfg["database"]["access"][role]["grants"]
                if set(g["columns"]) == set(tables[g["table"]]["columns"])}
    assert full("sre_engineer") | full("finance_analyst") <= set(rules["COL-4"]["tables"])
    assert full("sre_engineer") <= set(rules["COL-5"]["tables"])


# --- corpus constraints C-DOC-7 / C-DOC-8 (F2, F3) ----------------------------------------
def test_corpus_constraint_ids(cfg):
    ids = [c["id"] for c in cfg["documents"]["corpus_constraints"]]
    assert ids == [f"C-DOC-{i}" for i in range(1, 9)], ids


def test_c_doc_7_and_8_text(cfg):
    cons = {c["id"]: c for c in cfg["documents"]["corpus_constraints"]}
    r7 = cons["C-DOC-7"]["rule"].lower()
    for word in ("restricted", "salar", "budget", "vendor", "tm_finance", "c-doc-5"):
        assert word in r7, word
    assert cons["C-DOC-7"].get("not_covered"), "C-DOC-7 needs its scope note"
    r8 = cons["C-DOC-8"]["rule"].lower()
    for word in ("owner_team", "customer", "pii"):
        assert word in r8, word


def test_c_doc_7_cost_docs_finance_only(cfg, teams, personas):
    """Where C-DOC-7 puts cost figures (restricted, owner tm_finance), only finance sees them,
    for every doc type the other corpus constraints allow."""
    for dt in cfg["documents"]["doc_types"]:
        doc = {"doc_type": dt, "sensitivity": "restricted", "owner_team": "tm_finance"}
        if corpus_allowed(doc, teams):
            assert allowed_roles(cfg, teams, personas, doc) == {"finance_analyst"}, doc


def test_c_doc_7_salary_docs_visible_to_no_role(cfg, teams, personas):
    """Where C-DOC-7 puts salary figures (restricted policy, non-finance owner), nobody sees them."""
    for owner, t in teams.items():
        if t["kind"] != "finance":
            doc = {"doc_type": "policy", "sensitivity": "restricted", "owner_team": owner}
            assert allowed_roles(cfg, teams, personas, doc) == set(), doc


def test_c_doc_7_public_internal_figures_would_leak(cfg, teams, personas):
    """Why C-DOC-7 is needed: an internal finance policy is seen by SRE (G-SRE-3). If this ever
    stops being true the constraint can be relaxed; until then it must exist."""
    doc = {"doc_type": "policy", "sensitivity": "internal", "owner_team": "tm_finance"}
    assert "sre_engineer" in allowed_roles(cfg, teams, personas, doc)
    assert any(c["id"] == "C-DOC-7" for c in cfg["documents"]["corpus_constraints"])


# --- link rules C-LINK-1 / C-LINK-2 (F9) ---------------------------------------------------
@pytest.fixture(scope="module")
def manifest() -> dict[str, dict[str, Any]]:
    out = {}
    with MANIFEST_PATH.open(encoding="utf-8") as fh:
        for line in fh:
            if line.strip():
                d = json.loads(line)
                out[d["doc_id"]] = d
    return out


def front_matter(doc_id: str) -> dict[str, Any]:
    text = (CORPUS_DIR / f"{doc_id}.md").read_text(encoding="utf-8")
    m = re.match(r"---\n(.*?)\n---\n", text, re.S)
    assert m, doc_id
    return yaml.safe_load(m.group(1))


def _link_rules(cfg) -> dict[str, dict[str, Any]]:
    rules = cfg["documents"]["link_rules"]
    ids = [r["id"] for r in rules]
    assert len(ids) == len(set(ids)), ids
    return {r["id"]: r for r in rules}


def test_link_rules_well_formed(cfg):
    rules = _link_rules(cfg)
    assert set(rules) == {"C-LINK-1", "C-LINK-2"}
    tables = cfg["database"]["tables"]
    for rid, r in rules.items():
        assert r["doc_type"] in cfg["documents"]["doc_types"], rid
        t, c = r["references"].split(".")
        assert c in tables[t]["columns"], rid
        assert r["required"] is True and r["unique"] is True, rid
        assert isinstance(r["must_match"], list) and r["must_match"], rid
        assert re.fullmatch(r"[a-z_]+", r["front_matter_key"]), rid
    assert (rules["C-LINK-1"]["doc_type"], rules["C-LINK-1"]["references"]) == ("ticket", "tickets.ticket_id")
    assert (rules["C-LINK-2"]["doc_type"], rules["C-LINK-2"]["references"]) == ("postmortem", "incidents.postmortem_ref")
    assert not rules["C-LINK-1"].get("unique_exceptions"), "C-LINK-1 has no declared exception"


def test_c_link_1_must_match_covers_team_and_pii(cfg):
    text = " ".join(_link_rules(cfg)["C-LINK-1"]["must_match"])
    for frag in ("owner_team", "tickets.team_id", "customer", "requester_email"):
        assert frag in text, frag


def test_c_link_2_unique_exceptions_well_formed(cfg, manifest):
    r = _link_rules(cfg)["C-LINK-2"]
    exc = r.get("unique_exceptions") or []
    assert exc, "amendment: C-LINK-2 declares its exception list"
    refs = [e["postmortem_ref"] for e in exc]
    assert len(refs) == len(set(refs)), "one entry per ref"
    seen_docs: list[str] = []
    for e in exc:
        assert re.fullmatch(r"PM-\d{4}-\d{3}", e["postmortem_ref"]), e
        assert e["hazard"] == "near_duplicate_version", e
        assert len(e["docs"]) == 2 and len(set(e["docs"])) == 2, e
        assert e.get("why"), e
        seen_docs += e["docs"]
        a, b = (manifest[d] for d in e["docs"])
        for d in (a, b):
            assert d["doc_type"] == r["doc_type"], d["doc_id"]
            assert "near_duplicate_version" in d["hazards"], d["doc_id"]
        # reciprocal pair in the manifest
        assert a["hazard_notes"]["near_duplicate_version"]["pair"] == b["doc_id"]
        assert b["hazard_notes"]["near_duplicate_version"]["pair"] == a["doc_id"]
        # same incident => same owner (C-LINK-2 must_match on service owner)
        assert a["owner_team"] == b["owner_team"], e
    assert len(seen_docs) == len(set(seen_docs)), "a doc is in two exceptions"


@pytest.mark.parametrize("rid", ["C-LINK-1", "C-LINK-2"])
def test_link_uniqueness_with_declared_exceptions(cfg, manifest, rid):
    """Applies the rule to the current corpus: a shared link value is allowed only when it is
    exactly a declared exception pair. (Required-ness and DB match are T-003's verifier.)"""
    r = _link_rules(cfg)[rid]
    allowed = {e[r["front_matter_key"]]: set(e["docs"]) for e in (r.get("unique_exceptions") or [])}
    by_val: dict[str, set[str]] = {}
    for doc_id, d in manifest.items():
        if d["doc_type"] != r["doc_type"]:
            continue
        v = front_matter(doc_id).get(r["front_matter_key"])
        if v is not None:
            by_val.setdefault(v, set()).add(doc_id)
    shared = {v: ds for v, ds in by_val.items() if len(ds) > 1}
    for v, ds in shared.items():
        assert allowed.get(v) == ds, f"{rid}: {v} shared by {sorted(ds)} without a declared exception"
    for v, ds in allowed.items():
        assert by_val.get(v) == ds, f"{rid}: exception {v} not carried by exactly {sorted(ds)}"


@pytest.mark.parametrize("rid", ["C-LINK-1", "C-LINK-2"])
def test_link_required_key_present(cfg, manifest, rid):
    """required: true -> every doc of the rule's doc_type carries the front-matter key."""
    r = _link_rules(cfg)[rid]
    docs = [d for d, m in manifest.items() if m["doc_type"] == r["doc_type"]]
    assert docs, rid
    missing = sorted(d for d in docs if not front_matter(d).get(r["front_matter_key"]))
    assert not missing, f"{rid}: {len(missing)}/{len(docs)} {r['doc_type']} docs lack {r['front_matter_key']}: {missing[:5]}"


# --- DB-backed: live privileges equal the yaml (skips if Postgres is unreachable) ----------
PG_ARGS = ["psql", "-h", os.environ.get("OPSATLAS_PGHOST", "/tmp/pg"), "-U", "postgres",
           "-d", "opsatlas", "-X", "-At", "-F", "\t", "-v", "ON_ERROR_STOP=1"]


def _psql(sql: str, attempts: int = 6) -> list[list[str]]:
    """Run a query; retry on transient failures (sql-data-gen may reload the DB)."""
    last = ""
    for i in range(attempts):
        try:
            p = subprocess.run(PG_ARGS + ["-c", sql], capture_output=True, text=True, timeout=30,
                               env={**os.environ, "PGCONNECT_TIMEOUT": "5"})
        except (FileNotFoundError, subprocess.TimeoutExpired) as e:
            last = str(e)
        else:
            if p.returncode == 0:
                return [line.split("\t") for line in p.stdout.splitlines() if line]
            last = p.stderr.strip()
        time.sleep(min(2 ** i, 10))
    raise RuntimeError(f"psql failed after {attempts} attempts: {last}")


@pytest.fixture(scope="module")
def db():
    # Probe up to 3 times (a reload may briefly drop connections); skip if still unreachable.
    reason = ""
    for i in range(3):
        try:
            p = subprocess.run(PG_ARGS + ["-c", "select 1"], capture_output=True, text=True, timeout=15,
                               env={**os.environ, "PGCONNECT_TIMEOUT": "5"})
        except FileNotFoundError as e:
            pytest.skip(f"psql not installed: {e}")
        except subprocess.TimeoutExpired as e:
            reason = str(e)
        else:
            if p.returncode == 0:
                break
            reason = p.stderr.strip()[:200]
        time.sleep(1 + i)
    else:
        pytest.skip(f"Postgres unreachable: {reason}")
    # Wait out a reload in progress: all 11 tables and the 3 login roles must exist.
    for i in range(8):
        n_tab = int(_psql("select count(*) from information_schema.tables where table_schema='public' "
                          "and table_name in (" + ",".join(f"'{t}'" for t in sorted(EXPECTED_TABLES)) + ")")[0][0])
        n_role = int(_psql("select count(*) from pg_roles where rolname like 'opsatlas\\_%'")[0][0])
        if n_tab == len(EXPECTED_TABLES) and n_role >= 3:
            return _psql
        time.sleep(min(2 ** i, 10))
    pytest.fail("database reachable but tables/roles incomplete after retries")


def test_db_columns_equal_yaml(cfg, db):
    rows = db("select table_name, column_name from information_schema.columns where table_schema='public' "
              "and table_name in (" + ",".join(f"'{t}'" for t in sorted(EXPECTED_TABLES)) + ")")
    live = {f"{t}.{c}" for t, c in rows}
    yaml_cols = {f"{t}.{c}" for t, v in cfg["database"]["tables"].items() for c in v["columns"]}
    assert live == yaml_cols, ("only DB:", live - yaml_cols, "only yaml:", yaml_cols - live)


@pytest.mark.parametrize("role", sorted(EXPECTED_ROLES))
def test_db_column_privileges_equal_yaml(cfg, db, role):
    """Effective SELECT per column (has_column_privilege: covers table-level grants, PUBLIC and
    role membership) for each opsatlas_* login equals the yaml grant lists exactly."""
    login = cfg["roles"][role]["db_login_role"]
    # Iterate the LIVE columns (not the yaml list), so a DB column missing from the yaml but
    # readable by the login also shows up as "extra in DB".
    tl = ",".join(f"'{t}'" for t in sorted(EXPECTED_TABLES))
    rows = db(f"select table_name, column_name from information_schema.columns "
              f"where table_schema='public' and table_name in ({tl}) "
              f"and has_column_privilege('{login}', format('public.%I', table_name), column_name, 'SELECT')")
    live = {f"{t}.{c}" for t, c in rows}
    want = granted_columns(cfg, role)
    assert live == want, (login, "extra in DB:", sorted(live - want), "missing in DB:", sorted(want - live))


@pytest.mark.parametrize("role", sorted(EXPECTED_ROLES))
def test_db_no_write_privileges(cfg, db, role):
    login = cfg["roles"][role]["db_login_role"]
    tl = ",".join(f"('{t}')" for t in sorted(EXPECTED_TABLES))
    rows = db(f"select t, p from (values {tl}) v(t) cross join (values ('INSERT'),('UPDATE'),('DELETE'),('TRUNCATE')) w(p) "
              f"where has_table_privilege('{login}', format('public.%I', t), p)")
    assert not rows, (login, rows)


def test_db_rls_on_filtered_tables(cfg, db):
    filtered = sorted(t for t, v in cfg["database"]["tables"].items() if v["filter_column"])
    rows = db("select relname, relrowsecurity from pg_class c join pg_namespace n on n.oid=c.relnamespace "
              "where n.nspname='public' and relname in (" + ",".join(f"'{t}'" for t in filtered) + ")")
    assert sorted(rows) == [[t, "t"] for t in filtered], rows


def _link_values(cfg, manifest, rid) -> dict[str, tuple[str, str]]:
    r = _link_rules(cfg)[rid]
    out = {}
    for doc_id, m in manifest.items():
        if m["doc_type"] == r["doc_type"]:
            v = front_matter(doc_id).get(r["front_matter_key"])
            if v:
                out[doc_id] = (str(v), m["owner_team"])
    return out


def test_db_c_link_1_rows_exist_same_team(cfg, manifest, db):
    """C-LINK-1 must_match (mechanical part): db_ticket_id exists and tickets.team_id == doc.owner_team."""
    links = _link_values(cfg, manifest, "C-LINK-1")
    assert links, "C-LINK-1: no linked docs in the corpus"
    vals = ",".join(f"('{d}','{v}','{o}')" for d, (v, o) in sorted(links.items()))
    rows = db(f"select l.d, l.v, l.o, t.team_id from (values {vals}) l(d, v, o) "
              f"left join tickets t on t.ticket_id = l.v where t.team_id is distinct from l.o")
    assert not rows, f"C-LINK-1 violations (doc, ref, owner, db team): {rows[:5]}"


def test_db_c_link_2_rows_exist_same_owner(cfg, manifest, db):
    """C-LINK-2 must_match (mechanical part): postmortem_ref exists on an incident with
    postmortem_required, and doc.owner_team == services.owner_team of that incident's service."""
    links = _link_values(cfg, manifest, "C-LINK-2")
    assert links, "C-LINK-2: no linked docs in the corpus"
    vals = ",".join(f"('{d}','{v}','{o}')" for d, (v, o) in sorted(links.items()))
    rows = db(f"select l.d, l.v, l.o, s.owner_team, i.postmortem_required from (values {vals}) l(d, v, o) "
              f"left join incidents i on i.postmortem_ref = l.v left join services s on s.service_id = i.service_id "
              f"where s.owner_team is distinct from l.o or i.postmortem_required is not true")
    assert not rows, f"C-LINK-2 violations (doc, ref, owner, db owner, pm_required): {rows[:5]}"
