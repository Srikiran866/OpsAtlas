"""opsatlas.sql.catalog (T-031): a role's catalog never lists a forbidden table or column."""

from __future__ import annotations

import copy
from collections.abc import Iterator
from typing import Any

import psycopg
import pytest

from opsatlas.sql.catalog import (
    Catalog,
    CatalogError,
    ColumnInfo,
    RoleAccess,
    SchemaRow,
    TableInfo,
    all_table_columns,
    build_catalog,
    load_catalog,
    role_access_from_mapping,
)
from opsatlas.store.session import DbTarget, load_persona_contexts

from .conftest import ROLES
from .sql_fixtures import ROLE_NAMES, contract_catalog, contract_rows, roles_raw

EXPECTED_TABLES = {
    "support_agent": {"customers", "tickets", "teams"},
    "sre_engineer": {"services", "incidents", "deployments", "oncall_shifts", "employees", "teams"},
    "finance_analyst": {"cost_records", "budgets", "vendor_contracts", "services", "teams"},
}


def _forbidden(role: str) -> tuple[set[str], set[str]]:
    db = roles_raw()["database"]
    spec = db["access"][role]
    return set(spec["forbidden_tables"]), set(spec["forbidden_columns"]) | set(db["never_visible"])


def _assert_no_forbidden(cat: Catalog, role: str) -> None:
    tables, columns = _forbidden(role)
    assert not tables & set(cat.tables), role
    listed = {f"{t.name}.{c}" for t in cat.tables.values() for c in t.column_names}
    assert not columns & listed, role
    for t in tables:
        assert not cat.has_table(t)


@pytest.mark.parametrize("role", ROLE_NAMES)
def test_contract_catalog_has_no_forbidden_table_or_column(role: str) -> None:
    cat = contract_catalog(role)
    assert set(cat.tables) == EXPECTED_TABLES[role]
    _assert_no_forbidden(cat, role)
    assert not cat.missing


@pytest.mark.parametrize("role", ROLE_NAMES)
def test_catalog_columns_equal_roles_yaml_grants(role: str) -> None:
    cat = contract_catalog(role)
    for g in roles_raw()["database"]["access"][role]["grants"]:
        assert cat.tables[g["table"]].column_names == set(g["columns"]) - {
            "salary",
            "bonus_target",
            "bank_account_last4",
        }


def test_salary_columns_are_never_listed_for_any_role() -> None:
    for role in ROLE_NAMES:
        cols = {f"{t}.{c}" for t, info in contract_catalog(role).tables.items() for c in info.column_names}
        assert not {"employees.salary", "employees.bonus_target", "employees.bank_account_last4"} & cols


def test_forbidden_entry_wins_over_grant() -> None:
    raw = copy.deepcopy(dict(roles_raw()))
    spec = raw["database"]["access"]["sre_engineer"]
    spec["forbidden_tables"] = [*spec["forbidden_tables"], "incidents"]
    spec["forbidden_columns"] = [*spec["forbidden_columns"], "services.repo_url"]
    access = role_access_from_mapping(raw, "sre_engineer")
    assert "incidents" not in access.allowed
    assert "repo_url" not in access.allowed["services"]


def test_never_visible_wins_over_grant() -> None:
    raw = copy.deepcopy(dict(roles_raw()))
    raw["database"]["access"]["sre_engineer"]["grants"].append({"table": "employees", "columns": ["salary"]})
    access = role_access_from_mapping(raw, "sre_engineer")
    assert "salary" not in access.allowed["employees"]


def test_db_column_outside_allow_list_is_dropped_and_missing_grant_reported() -> None:
    access = RoleAccess("r", {"t": frozenset({"a", "b"})})
    rows = [SchemaRow("t", "a", "text", "T", "col a"), SchemaRow("t", "secret", "text"), SchemaRow("u", "x", "int")]
    cat = build_catalog(access, rows)
    assert cat.table_names() == ["t"]
    assert cat.tables["t"].columns == (ColumnInfo("a", "text", "col a"),)
    assert cat.tables["t"].comment == "T"
    assert cat.missing == {"t.b"}
    assert cat.has_column("t", "a") and not cat.has_column("t", "secret") and not cat.has_column("u", "x")


def test_build_catalog_rejects_duplicate_rows() -> None:
    access = RoleAccess("r", {"t": frozenset({"a"})})
    with pytest.raises(CatalogError, match="duplicate"):
        build_catalog(access, [SchemaRow("t", "a", "text"), SchemaRow("t", "a", "text")])


def test_empty_db_view_gives_empty_catalog() -> None:
    cat = build_catalog(RoleAccess("r", {"t": frozenset({"a"})}), [])
    assert not cat.tables and cat.missing == {"t.a"}


def test_catalog_is_read_only() -> None:
    cat = contract_catalog("support_agent")
    with pytest.raises(TypeError):
        cat.tables["employees"] = TableInfo("employees", ())  # type: ignore[index]


def test_render_and_sqlglot_schema() -> None:
    cat = Catalog("r", {"t": TableInfo("t", (ColumnInfo("a", "integer"), ColumnInfo("b", "text")), "Things.")})
    assert cat.render() == "t(a integer, b text) -- Things."
    assert cat.render(["t", "nope"]) == cat.render()
    assert cat.render([]) == ""
    assert cat.sqlglot_schema() == {"t": {"a": "INTEGER", "b": "TEXT"}}
    no_comment = Catalog("r", {"t": TableInfo("t", (ColumnInfo("a", "int"),))})
    assert no_comment.render() == "t(a int)"


@pytest.mark.parametrize(
    "mutate",
    [
        lambda r: r.pop("database"),
        lambda r: r["database"].pop("tables"),
        lambda r: r["database"]["tables"]["teams"].update(columns=[]),
        lambda r: r["database"]["access"].pop("sre_engineer"),
        lambda r: r["database"]["access"]["sre_engineer"].update(grants="all"),
        lambda r: r["database"]["access"]["sre_engineer"]["grants"].append({"table": "nope", "columns": ["a"]}),
        lambda r: r["database"]["access"]["sre_engineer"]["grants"].append({"table": "teams", "columns": ["nope"]}),
        lambda r: r["database"]["access"]["sre_engineer"]["grants"].append({"table": "teams"}),
    ],
)
def test_malformed_roles_fail_closed(mutate: Any) -> None:
    raw = copy.deepcopy(dict(roles_raw()))
    mutate(raw)
    with pytest.raises(CatalogError):
        role_access_from_mapping(raw, "sre_engineer")


def test_unknown_role_fails() -> None:
    with pytest.raises(CatalogError):
        role_access_from_mapping(roles_raw(), "ceo")


def test_all_table_columns_covers_contract() -> None:
    full = all_table_columns(roles_raw())
    assert len(full) == 11 and "salary" in full["employees"]
    assert len(contract_rows(roles_raw())) == sum(len(c) for c in full.values())


# ---- live database (skipped when Postgres or the ops schema is not available) ----------------------

TARGET = DbTarget.from_env()
PERSONAS = load_persona_contexts(ROLES)
ROLE_PERSONA = {"support_agent": "sa_pay_01", "sre_engineer": "sre_01", "finance_analyst": "fin_01"}


def _connect(user: str) -> psycopg.Connection[Any]:
    return psycopg.connect(host=TARGET.host, port=TARGET.port, dbname=TARGET.dbname, user=user, connect_timeout=3)


@pytest.fixture(scope="module")
def live() -> Iterator[None]:
    try:
        conn = _connect(PERSONAS["sre_01"].login_role)
    except psycopg.OperationalError as exc:
        pytest.skip(f"Postgres unreachable: {exc}")
    found = conn.execute("SELECT to_regclass('public.incidents')").fetchone()
    conn.close()
    if found == (None,):
        pytest.skip("ops DB not loaded (run data/sql/load.sh)")
    yield


@pytest.mark.parametrize("role", ROLE_NAMES)
def test_live_catalog_matches_contract_and_hides_forbidden(live: None, role: str) -> None:
    p = PERSONAS[ROLE_PERSONA[role]]
    with _connect(p.login_role) as conn:
        cat = load_catalog(conn, role, p.login_role, roles_raw())
    _assert_no_forbidden(cat, role)
    assert set(cat.tables) == EXPECTED_TABLES[role]
    assert not cat.missing, f"roles.yaml grants not visible in the DB: {sorted(cat.missing)}"
    for name, info in cat.tables.items():
        assert info.column_names == contract_catalog(role).tables[name].column_names
        assert info.comment, f"{name} has no table comment"
        assert all(c.data_type for c in info.columns)


def test_live_catalog_refuses_another_login(live: None) -> None:
    with _connect(PERSONAS["sre_01"].login_role) as conn, pytest.raises(CatalogError, match="opsatlas_finance"):
        load_catalog(conn, "finance_analyst", PERSONAS["fin_01"].login_role, roles_raw())


def test_live_db_view_never_widens_the_catalog(live: None) -> None:
    """Even with a wider allow-list, the role's own information_schema view bounds the catalog."""
    p = PERSONAS["sre_01"]
    wide = RoleAccess("sre_engineer", all_table_columns(roles_raw()))
    with _connect(p.login_role) as conn:
        from opsatlas.sql.catalog import fetch_schema_rows

        cat = build_catalog(wide, fetch_schema_rows(conn))
    assert not {"customers", "tickets", "cost_records", "budgets", "vendor_contracts"} & set(cat.tables)
    assert "salary" not in cat.tables["employees"].column_names
