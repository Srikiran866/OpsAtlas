"""Consistency tests for data/common/roles.yaml (T-001, APR-001 section 1).

Owner: tester. These tests encode the checks of review test-T-001-r1:
referential integrity, per-role table partition, forbidden-beats-grant,
no role reaching PII or salary columns, and a reference evaluator for the
document rules that both data generators must reproduce exactly.
"""

from __future__ import annotations

import itertools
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


# Visibility matrix as published in data/common/README.md lines 63-76.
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
            if "." not in fc or " " in fc:
                continue  # free-text entry, see review finding F7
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
