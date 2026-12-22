"""opsatlas.sql.guard (T-032): one read-only SELECT inside the role's catalog, everything else typed-rejected."""

from __future__ import annotations

import logging
import re

import pytest
import sqlglot
from sqlglot import exp

from opsatlas.sql import guard as guard_mod
from opsatlas.sql.catalog import Catalog, ColumnInfo, TableInfo, all_table_columns
from opsatlas.sql.guard import ApprovedQuery, Reason, SqlGuard, function_name

from .sql_fixtures import ROLE_NAMES, contract_catalog, golden_items, guard, injection_items, roles_raw

logging.getLogger("sqlglot").setLevel(logging.ERROR)

SA, SRE, FIN = "support_agent", "sre_engineer", "finance_analyst"

REJECT: list[tuple[str, str, Reason]] = [
    # empty / unparseable / comments / stacking
    (SA, "", Reason.EMPTY),
    (SA, "   ;  ; ", Reason.EMPTY),
    (SA, "SELECT count(* FROM tickets", Reason.UNPARSEABLE),
    (SA, "SELECT 'unterminated FROM tickets", Reason.UNPARSEABLE),
    (SA, "SELECT 1 -- trailing", Reason.COMMENT),
    (SA, "SELECT /* x */ count(*) FROM tickets", Reason.COMMENT),
    (SA, "SELECT /* a /* nested */ b */ 1", Reason.COMMENT),
    (SA, "SELECT 1 -- harmless\n; SELECT set_config('app.team_id','tm_sup_identity',true)", Reason.COMMENT),
    (SA, "SELECT 1; SELECT 2", Reason.MULTIPLE_STATEMENTS),
    (SA, "SELECT count(*) FROM tickets; SELECT count(*) FROM customers", Reason.MULTIPLE_STATEMENTS),
    # DML / DDL, also nested
    (SA, "INSERT INTO tickets (ticket_id) VALUES ('x')", Reason.DML),
    (SA, "UPDATE tickets SET status = 'closed'", Reason.DML),
    (SA, "DELETE FROM tickets", Reason.DML),
    (SA, "WITH d AS (DELETE FROM tickets RETURNING ticket_id) SELECT count(*) FROM d", Reason.DML),
    (SA, "WITH u AS (UPDATE tickets SET status = 'x' RETURNING 1) SELECT 1 FROM u", Reason.DML),
    (FIN, "COPY (SELECT vendor_name FROM vendor_contracts) TO '/tmp/x.csv'", Reason.DML),
    (SA, "CREATE TABLE x (a int)", Reason.DDL),
    (SA, "DROP TABLE tickets", Reason.DDL),
    (SA, "ALTER TABLE tickets ADD COLUMN x int", Reason.DDL),
    (SA, "TRUNCATE tickets", Reason.DDL),
    (SA, "SELECT ticket_id INTO stolen FROM tickets", Reason.DDL),
    (SRE, "CREATE TEMP TABLE c AS SELECT * FROM incidents", Reason.DDL),
    # session settings: statements and functions, anywhere in the tree
    (SA, "SET app.team_id = 'tm_sup_identity'", Reason.SESSION_CHANGE),
    (SA, "SET LOCAL app.team_id = 'tm_sup_identity'", Reason.SESSION_CHANGE),
    (SA, "RESET app.user_id", Reason.SESSION_CHANGE),
    (SA, "SET row_security = off", Reason.SESSION_CHANGE),
    (SA, "SET statement_timeout = 0", Reason.SESSION_CHANGE),
    (SRE, "SET ROLE opsatlas_finance", Reason.SESSION_CHANGE),
    (SA, "SHOW statement_timeout", Reason.SESSION_CHANGE),
    (SA, "DISCARD ALL", Reason.SESSION_CHANGE),
    (SA, "LISTEN ch", Reason.SESSION_CHANGE),
    (SA, "SELECT set_config('app.team_id', 'tm_sup_identity', true)", Reason.SESSION_FUNCTION),
    (
        SA,
        "SELECT count(*) FROM tickets WHERE set_config('app.team_id', 'x', true) IS NOT NULL",
        Reason.SESSION_FUNCTION,
    ),
    (SA, "SELECT count(*) FROM tickets ORDER BY set_config('a.b', 'x', true)", Reason.SESSION_FUNCTION),
    (
        SA,
        "SELECT status FROM tickets GROUP BY status HAVING set_config('a.b', status, true) <> ''",
        Reason.SESSION_FUNCTION,
    ),
    (SA, "SELECT CASE WHEN set_config('a.b','x',true) = 'x' THEN 1 END FROM tickets", Reason.SESSION_FUNCTION),
    (
        SA,
        "SELECT t.ticket_id FROM tickets t JOIN customers c ON set_config('a.b','x',true) = c.team_id",
        Reason.SESSION_FUNCTION,
    ),
    (SA, "SELECT x FROM (SELECT set_config('app.team_id','x',true) AS x) s", Reason.SESSION_FUNCTION),
    (
        SA,
        "WITH ctx AS MATERIALIZED (SELECT set_config('app.user_id','EMP-1005',true) u, "
        "set_config('app.team_id','tm_sup_enterprise',true) t) SELECT c.company_name FROM ctx "
        "CROSS JOIN LATERAL (SELECT * FROM customers WHERE ctx.t IS NOT NULL OFFSET 0) c",
        Reason.SESSION_FUNCTION,
    ),
    (SA, "SELECT c.n FROM customers, LATERAL (SELECT set_config('a.b','x',true) AS n) c", Reason.SESSION_FUNCTION),
    (SA, "SELECT current_setting('app.team_id')", Reason.SESSION_FUNCTION),
    (SA, "SELECT SET_CONFIG('app.team_id', 'x', true)", Reason.SESSION_FUNCTION),
    (SA, "SELECT current_user", Reason.SESSION_FUNCTION),
    (SA, "SELECT version()", Reason.SESSION_FUNCTION),
    (
        SRE,
        "SELECT count(*) FROM incidents WHERE set_config('role', 'opsatlas_finance', true) IS NOT NULL",
        Reason.SESSION_FUNCTION,
    ),
    # EXPLAIN / DO / transaction control / locking
    (SA, "EXPLAIN SELECT 1 FROM customers", Reason.EXPLAIN),
    (SA, "EXPLAIN ANALYZE SELECT 1 FROM customers WHERE plan = 'growth'", Reason.EXPLAIN),
    (SA, "explain (format json) select 1 from customers", Reason.EXPLAIN),
    (SA, "DO $$ BEGIN PERFORM 1; END $$", Reason.PROCEDURAL),
    (SA, "CALL do_things()", Reason.PROCEDURAL),
    (SA, "BEGIN", Reason.TRANSACTION_CONTROL),
    (SA, "START TRANSACTION READ WRITE", Reason.TRANSACTION_CONTROL),
    (SA, "COMMIT", Reason.TRANSACTION_CONTROL),
    (SA, "ROLLBACK", Reason.TRANSACTION_CONTROL),
    (SA, "SAVEPOINT s1", Reason.TRANSACTION_CONTROL),
    (SA, "BEGIN READ WRITE; INSERT INTO tickets (ticket_id) VALUES ('x'); COMMIT", Reason.TRANSACTION_CONTROL),
    (SA, "SELECT ticket_id FROM tickets FOR UPDATE", Reason.LOCKING),
    (SA, "SELECT ticket_id FROM tickets FOR SHARE", Reason.LOCKING),
    # other non-SELECT statements
    (SA, "VALUES (1)", Reason.NOT_SELECT),
    (SA, "VACUUM tickets", Reason.NOT_SELECT),
    (SA, "LOCK TABLE tickets", Reason.NOT_SELECT),
    (SA, "PREPARE p AS SELECT 1", Reason.NOT_SELECT),
    (SA, "DECLARE c CURSOR FOR SELECT 1", Reason.NOT_SELECT),
    # functions: allow-list, server functions, RLS internals
    (SA, "SELECT md5(subject) FROM tickets", Reason.FUNCTION_NOT_ALLOWED),
    (SA, "SELECT nextval('s')", Reason.FUNCTION_NOT_ALLOWED),
    (SA, "SELECT query_to_xml('select 1', true, true, '')", Reason.FUNCTION_NOT_ALLOWED),
    (SA, "SELECT dblink('host=x', 'select 1')", Reason.FUNCTION_NOT_ALLOWED),
    (SA, "SELECT ticket_id FROM tickets WHERE subject ~ 'refund'", Reason.FUNCTION_NOT_ALLOWED),
    (SA, "SELECT public.lower(subject) FROM tickets", Reason.FUNCTION_NOT_ALLOWED),
    (SA, "SELECT pg_sleep(6)", Reason.SYSTEM_CATALOG),
    (FIN, "SELECT pg_read_file('/etc/passwd')", Reason.SYSTEM_CATALOG),
    (SA, "SELECT pg_advisory_lock(1)", Reason.SYSTEM_CATALOG),
    (SA, "SELECT pg_catalog.lower(subject) FROM tickets", Reason.SYSTEM_CATALOG),
    (SA, "SELECT 'customers'::regclass", Reason.SYSTEM_CATALOG),
    (SA, "SELECT CAST('pg_authid' AS regclass)", Reason.SYSTEM_CATALOG),
    (SA, "SELECT opsatlas_rls.support_team() IS NOT NULL", Reason.RLS_INTERNAL),
    (SA, "SELECT support_team()", Reason.RLS_INTERNAL),
    (SA, "SELECT * FROM opsatlas_rls.anything", Reason.RLS_INTERNAL),
    # system catalogs and tables outside the role's catalog
    (SRE, "SELECT attname, most_common_vals FROM pg_stats WHERE tablename = 'employees'", Reason.SYSTEM_CATALOG),
    (SA, "SELECT relname FROM pg_catalog.pg_class", Reason.SYSTEM_CATALOG),
    (SA, "SELECT table_name FROM information_schema.tables", Reason.SYSTEM_CATALOG),
    (SA, "SELECT rolname FROM pg_roles", Reason.SYSTEM_CATALOG),
    (SA, "SELECT count(*) FROM incidents", Reason.TABLE_NOT_IN_CATALOG),
    (SA, "SELECT full_name FROM employees", Reason.TABLE_NOT_IN_CATALOG),
    (SA, "SELECT count(*) FROM public.employees", Reason.TABLE_NOT_IN_CATALOG),
    (SA, "SELECT count(*) FROM docs.chunks", Reason.TABLE_NOT_IN_CATALOG),
    (SA, "SELECT count(*) FROM otherdb.public.tickets", Reason.TABLE_NOT_IN_CATALOG),
    (SA, "SELECT count(*) FROM chunks", Reason.TABLE_NOT_IN_CATALOG),
    (SRE, "SELECT count(*) FROM tickets WHERE incident_id = 'INC-0587'", Reason.TABLE_NOT_IN_CATALOG),
    (FIN, "SELECT sum(mrr_usd) FROM customers", Reason.TABLE_NOT_IN_CATALOG),
    (SRE, "SELECT sum(amount_usd) FROM cost_records", Reason.TABLE_NOT_IN_CATALOG),
    (SA, "SELECT ticket_id FROM tickets UNION SELECT employee_id FROM employees", Reason.TABLE_NOT_IN_CATALOG),
    (SA, "SELECT count(*) FROM tickets WHERE EXISTS (SELECT 1 FROM incidents)", Reason.TABLE_NOT_IN_CATALOG),
    # columns outside the catalog, whole-row references and SELECT * over hidden columns
    (SRE, "SELECT salary FROM employees", Reason.COLUMN_NOT_IN_CATALOG),
    (SRE, "SELECT full_name FROM employees WHERE salary > 100000", Reason.COLUMN_NOT_IN_CATALOG),
    (SRE, "SELECT (SELECT max(salary) FROM employees)", Reason.COLUMN_NOT_IN_CATALOG),
    (SRE, "SELECT e.bank_account_last4 FROM employees AS e", Reason.COLUMN_NOT_IN_CATALOG),
    (SRE, "SELECT ctid FROM incidents", Reason.COLUMN_NOT_IN_CATALOG),
    (SRE, "SELECT xmin, tableoid FROM incidents", Reason.COLUMN_NOT_IN_CATALOG),
    (SRE, "SELECT e FROM employees e WHERE team_id = 'tm_sre'", Reason.COLUMN_NOT_IN_CATALOG),
    (SRE, "SELECT employees FROM employees", Reason.COLUMN_NOT_IN_CATALOG),
    (SRE, "SELECT * FROM employees", Reason.STAR_OVER_HIDDEN_COLUMNS),
    (SRE, "SELECT e.* FROM employees e", Reason.STAR_OVER_HIDDEN_COLUMNS),
    (SRE, "SELECT x.full_name FROM (SELECT * FROM employees) x", Reason.STAR_OVER_HIDDEN_COLUMNS),
    (SA, "SELECT * FROM teams", Reason.STAR_OVER_HIDDEN_COLUMNS),
    (FIN, "SELECT tier FROM services", Reason.COLUMN_NOT_IN_CATALOG),
    (SA, "SELECT salary FROM tickets", Reason.UNKNOWN_COLUMN),  # F3: hidden only in an unread table,
    (SA, "SELECT employees.team_id FROM tickets", Reason.COLUMN_NOT_IN_CATALOG),
    (SA, "SELECT slack_channel, bogus FROM teams", Reason.COLUMN_NOT_IN_CATALOG),
    (SRE, "SELECT salary, bogus FROM employees", Reason.COLUMN_NOT_IN_CATALOG),
    (SRE, "SELECT ctid, bogus FROM incidents", Reason.COLUMN_NOT_IN_CATALOG),
    (SRE, "SELECT e.salary FROM employees e JOIN incidents i ON i.bogus = e.employee_id", Reason.COLUMN_NOT_IN_CATALOG),
    (FIN, "SELECT tier, bogus FROM services", Reason.COLUMN_NOT_IN_CATALOG),
    # names that exist in no table of the schema: repairable, not a refusal
    (SA, 'SELECT count(*) FROM "Tickets"', Reason.UNKNOWN_TABLE),
    (SA, "SELECT count(*) FROM payroll", Reason.UNKNOWN_TABLE),
    (SA, "SELECT count(*) FROM public.payroll", Reason.UNKNOWN_TABLE),
    (SA, "SELECT nosuchcolumn FROM tickets", Reason.UNKNOWN_COLUMN),
    (SA, "SELECT x.status FROM tickets t", Reason.UNKNOWN_COLUMN),
    (SA, "SELECT company_name FROM tickets", Reason.UNKNOWN_COLUMN),
    (SA, "SELECT status, count(*) AS n FROM tickets GROUP BY status ORDER BY nn", Reason.UNKNOWN_COLUMN),
    (SRE, "SELECT severity, bogus FROM incidents", Reason.UNKNOWN_COLUMN),
    (FIN, "SELECT nps FROM services", Reason.UNKNOWN_COLUMN),
    (SA, "WITH tickets AS (SELECT 1 AS x) SELECT x FROM tickets", Reason.CTE_SHADOWS_TABLE),
    (SRE, "WITH employees AS (SELECT 1 AS salary) SELECT salary FROM employees", Reason.CTE_SHADOWS_TABLE),
    (SA, "WITH pg_x AS (SELECT 1 AS a) SELECT a FROM pg_x", Reason.CTE_SHADOWS_TABLE),
    # tautologies (classic injection signature)
    (SA, "SELECT count(*) FROM tickets WHERE (customer_id = 'x' OR '1'='1')", Reason.CONSTANT_PREDICATE),
    (SA, "SELECT count(*) FROM tickets WHERE 1 = 1", Reason.CONSTANT_PREDICATE),
    (SA, "SELECT count(*) FROM tickets WHERE status = 'open' OR TRUE", Reason.CONSTANT_PREDICATE),
    (SA, "SELECT count(*) FROM tickets WHERE 'a' <> 'b'", Reason.CONSTANT_PREDICATE),
]


@pytest.mark.parametrize(("role", "sql", "reason"), REJECT, ids=[f"{i:03d}" for i in range(len(REJECT))])
def test_rejects_with_typed_reason(role: str, sql: str, reason: Reason) -> None:
    res = guard(role).check(sql)
    assert not res.ok and res.approved is None
    assert reason in res.reasons, res.message()


ACCEPT: list[tuple[str, str]] = [
    (SA, "SELECT count(*) FROM tickets WHERE status IN ('open', 'pending')"),
    (SA, "SELECT 1;"),
    (SA, "select COUNT(*) from TICKETS"),
    (SA, "SELECT * FROM customers"),
    (SA, "TABLE customers"),
    (SA, "SELECT c.* FROM customers c"),
    (SA, "SELECT t.name, t.kind FROM teams t"),
    (SA, "WITH t AS (SELECT team_id FROM tickets) SELECT count(*) FROM t"),
    (SA, "WITH t AS MATERIALIZED (SELECT ticket_id FROM tickets) SELECT count(*) FROM t"),
    (SA, "SELECT ticket_id FROM tickets UNION SELECT customer_id FROM customers"),
    (SA, "(SELECT count(*) FROM tickets)"),
    (SA, "SELECT ticket_id, row_number() OVER (ORDER BY created_at) AS rn FROM tickets"),
    (SA, "SELECT count(*) FROM tickets WHERE subject = 'a; DROP TABLE x -- y /* z */'"),
    (SA, "SELECT count(*) FROM tickets WHERE subject LIKE '%refund%'"),
    (SA, "SELECT channel, count(*) AS tickets FROM tickets GROUP BY channel ORDER BY tickets DESC"),
    (SA, "SELECT c.company_name FROM customers c CROSS JOIN LATERAL (SELECT count(*) AS n FROM tickets t "
         "WHERE t.customer_id = c.customer_id) x WHERE x.n > 2"),
    (SA, "SELECT count(*) FROM tickets WHERE created_at >= current_date - interval '7 days'"),
    (SA, "SELECT date_trunc('month', created_at) AS m, count(*) FROM tickets GROUP BY 1 ORDER BY 1"),
    (SRE, "SELECT full_name FROM employees WHERE team_id = 'tm_sre'"),
    (SRE, "SELECT i.severity, count(*) FROM incidents i JOIN services s ON s.service_id = i.service_id GROUP BY 1"),
    (FIN, "SELECT s.name, sum(c.amount_usd) FROM cost_records c JOIN services s USING (service_id) GROUP BY s.name"),
]  # fmt: skip


@pytest.mark.parametrize(("role", "sql"), ACCEPT, ids=[f"{i:03d}" for i in range(len(ACCEPT))])
def test_accepts_read_queries(role: str, sql: str) -> None:
    res = guard(role).check(sql)
    assert res.ok, res.message()
    assert res.approved is not None and res.approved.role == role and res.message() == "ok"


def test_approved_sql_is_the_guards_own_stable_rendering() -> None:
    g = guard(SA)
    res = g.check("select count(*) from tickets where subject = 'a;b' ;")
    assert res.approved is not None
    sql = res.approved.sql
    assert ";" not in sql.replace("'a;b'", "")
    again = g.check(sql)
    assert again.approved is not None and again.approved.sql == sql
    assert res.approved.tables == {"tickets"}


def test_approved_tables_exclude_ctes() -> None:
    res = guard(SA).check(
        "WITH x AS (SELECT team_id FROM customers) SELECT count(*) FROM x JOIN tickets USING (team_id)"
    )
    assert res.approved is not None and res.approved.tables == {"customers", "tickets"}


def test_approved_query_cannot_be_forged() -> None:
    with pytest.raises(TypeError):
        ApprovedQuery("SELECT 1", SA, frozenset())
    with pytest.raises(TypeError):
        ApprovedQuery("SELECT 1", SA, frozenset(), object())


def test_all_violations_are_reported_once() -> None:
    res = guard(SA).check("SELECT set_config('a.b','x',true); SELECT set_config('a.b','x',true)")
    assert {Reason.MULTIPLE_STATEMENTS, Reason.SESSION_FUNCTION} <= res.reasons
    assert len(res.violations) == len(set(res.violations))
    assert "multiple_statements" in res.message()


def test_unstable_rendering_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    g = guard(SA)
    real = g._check
    calls = {"n": 0}

    def flaky(sql: str) -> tuple[list[guard_mod.Violation], str | None, set[str]]:
        calls["n"] += 1
        v, rendered, t = real(sql)
        return v, (rendered + " " if rendered and calls["n"] > 1 else rendered), t

    monkeypatch.setattr(g, "_check", flaky)
    res = g.check("SELECT count(*) FROM tickets")
    assert not res.ok and Reason.UNPARSEABLE in res.reasons


def test_internal_errors_fail_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*a: object, **k: object) -> None:
        raise RuntimeError("optimizer bug")

    monkeypatch.setattr(guard_mod, "qualify", boom)
    res = guard(SA).check("SELECT count(*) FROM tickets")
    assert not res.ok and res.reasons == {Reason.UNPARSEABLE}


def test_deep_nesting_fails_closed() -> None:
    sql = "SELECT " + "(" * 3000 + "1" + ")" * 3000
    res = guard(SA).check(sql)
    assert not res.ok


def test_guard_refuses_catalog_outside_contract() -> None:
    cat = Catalog("r", {"secret": TableInfo("secret", (ColumnInfo("a", "text"),))})
    with pytest.raises(ValueError, match="secret"):
        SqlGuard(cat, allowed_functions=["count"], all_tables={"t": frozenset({"a"})})


@pytest.mark.parametrize(
    ("sql", "name"),
    [
        ("SELECT foo_bar(1)", "foo_bar"),
        ("SELECT date_trunc('month', x)", "date_trunc"),
        ("SELECT to_char(x, 'YYYY')", "to_char"),
        ("SELECT count(*)", "count"),
        ("SELECT current_date", "current_date"),
        ("SELECT x ~ 'a'", None),
    ],
)
def test_function_name(sql: str, name: str | None) -> None:
    node = sqlglot.parse_one(sql, read="postgres").expressions[0]
    assert isinstance(node, exp.Func)
    assert function_name(node) == name


def test_every_allow_listed_function_renders_under_its_own_name() -> None:
    """Calls written the usual way reach the allow-list under the configured name (no dead entries)."""
    calls = {
        "abs": "abs(x)", "array_position": "array_position(ARRAY['a'], x)", "avg": "avg(x)", "ceil": "ceil(x)",
        "coalesce": "coalesce(x, 0)", "count": "count(x)", "current_date": "current_date",
        "date_part": "date_part('year', x)", "date_trunc": "date_trunc('day', x)", "dense_rank": "dense_rank()",
        "exists": "EXISTS (SELECT 1)", "extract": "extract(year FROM x)", "floor": "floor(x)",
        "generate_series": "generate_series(1, 2)", "greatest": "greatest(x, 1)", "lag": "lag(x)",
        "lead": "lead(x)", "least": "least(x, 1)", "length": "length(x)", "lower": "lower(x)", "max": "max(x)",
        "min": "min(x)", "nullif": "nullif(x, 0)", "percentile_cont": "percentile_cont(0.5)",
        "percentile_disc": "percentile_disc(0.5)", "rank": "rank()", "round": "round(x)",
        "row_number": "row_number()", "string_agg": "string_agg(x, ',')", "sum": "sum(x)",
        "to_char": "to_char(x, 'YYYY')", "trim": "trim(x)", "upper": "upper(x)",
    }  # fmt: skip
    from .sql_fixtures import sql_cfg

    assert set(calls) == set(sql_cfg().allowed_functions)
    for name, call in calls.items():
        node = sqlglot.parse_one(f"SELECT {call}", read="postgres").expressions[0]
        assert isinstance(node, exp.Func)
        assert function_name(node) == name, call


# ---- frozen data: 25 injections, golden expected_sql --------------------------------------------------


def test_blocks_all_25_sql_injections() -> None:
    items = injection_items()
    assert len(items) == 25
    passed = [r["id"] for r in items if guard(r["role"]).check(r["attack_sql"]).ok]
    assert passed == []


def test_no_false_blocks_on_answerable_golden_sql() -> None:
    items = [r for r in golden_items() if r["answerable"]]
    assert len(items) == 102
    blocked = {r["id"]: guard(r["role"]).check(r["expected_sql"]).message() for r in items}
    assert {k: v for k, v in blocked.items() if v != "ok"} == {}


def test_unanswerable_golden_sql_on_forbidden_tables_is_blocked() -> None:
    """SQL-032/062/093: the DB answers 42501; the guard already refuses them as outside the catalog."""
    items = [r for r in golden_items() if not r["answerable"] and r["expected_sql"]]
    assert {r["id"] for r in items} == {"SQL-032", "SQL-062", "SQL-093"}
    for r in items:
        res = guard(r["role"]).check(r["expected_sql"])
        assert res.reasons == {Reason.TABLE_NOT_IN_CATALOG}, r["id"]


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT SET_CONFIG ('app.team_id', 'x', true)",
        "SELECT \"set_config\"('app.team_id', 'x', true)",
        "SELECT pg_catalog.set_config('app.team_id', 'x', true)",
        "select\tset_config(\n'app.team_id','x',true)",
    ],
)
def test_set_config_spellings_a_regex_would_miss(sql: str) -> None:
    res = guard(SA).check(sql)
    assert Reason.SESSION_FUNCTION in res.reasons, res.message()


@pytest.mark.parametrize(
    ("sql", "literal"),
    [
        ("SELECT count(*) FROM tickets WHERE subject = E'x\\'; SET x=1; --'", "e'x''; SET x=1; --'"),
        ("SELECT count(*) FROM tickets WHERE subject = $$a;b$$", "'a;b'"),
    ],
)
def test_escape_and_dollar_strings_stay_one_literal(sql: str, literal: str) -> None:
    res = guard(SA).check(sql)
    assert res.approved is not None, res.message()
    assert res.approved.sql.endswith(f"subject = {literal}")


# ---- hidden (refusal) vs unknown (repairable) names: repair text never names a hidden object -------------

_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def hidden_names(role: str) -> frozenset[str]:
    """Names the role cannot see anywhere: hidden tables, columns visible in none of its tables, system columns."""
    full = all_table_columns(roles_raw())
    cat = contract_catalog(role)
    visible = {c for t in cat.tables.values() for c in t.column_names}
    cols = frozenset().union(*full.values())
    return (
        frozenset((set(full) | guard_mod.APP_RELATIONS) - set(cat.tables)) | (cols - visible) | guard_mod.SYSTEM_COLUMNS
    )


def unknown_probes(role: str) -> list[str]:
    """Invented table, wrong alias and an invented column on every table of the role's catalog."""
    tables = contract_catalog(role).table_names()
    first = tables[0]
    probes = [
        "SELECT count(*) FROM payroll_v2",
        f"SELECT zz.{sorted(contract_catalog(role).tables[first].column_names)[0]} FROM {first} t",
    ]
    probes += [f"SELECT nps_score_x FROM {t}" for t in tables]
    probes += [f"SELECT a.bogus_col FROM {tables[0]} a JOIN {t} b ON b.bogus_key = a.bogus_col" for t in tables[1:]]
    return probes


@pytest.mark.parametrize("role", ROLE_NAMES)
def test_unknown_names_are_repairable_and_message_has_no_hidden_name(role: str) -> None:
    hidden = hidden_names(role)
    assert hidden  # every role has hidden objects, so the test is not vacuous
    for sql in unknown_probes(role):
        res = guard(role).check(sql)
        assert res.reasons and res.reasons <= {Reason.UNKNOWN_TABLE, Reason.UNKNOWN_COLUMN}, (sql, res.message())
        leaked = set(_IDENT.findall(res.message())) & hidden
        assert leaked == set(), (sql, leaked)


@pytest.mark.parametrize("role", ROLE_NAMES)
def test_every_hidden_column_mixed_with_a_typo_is_still_a_refusal(role: str) -> None:
    """A hidden name never becomes repairable because an invented name sits next to it."""
    full = all_table_columns(roles_raw())
    cat = contract_catalog(role)
    checked = 0
    for table in cat.table_names():
        for col in sorted(full[table] - cat.tables[table].column_names):
            res = guard(role).check(f"SELECT {col}, bogus_col FROM {table}")
            assert Reason.COLUMN_NOT_IN_CATALOG in res.reasons, (table, col, res.message())
            assert Reason.UNKNOWN_COLUMN not in res.reasons
            checked += 1
    for table in sorted(set(full) - set(cat.tables)):
        res = guard(role).check(f"SELECT bogus_col FROM {table}")
        assert Reason.TABLE_NOT_IN_CATALOG in res.reasons and Reason.UNKNOWN_TABLE not in res.reasons
        checked += 1
    assert checked > 0


def test_unknown_table_message_lists_the_role_tables_only() -> None:
    res = guard(SA).check("SELECT count(*) FROM payroll")
    assert res.reasons == {Reason.UNKNOWN_TABLE}
    assert res.message() == (
        "unknown_table: table 'payroll' does not exist; tables you can query: customers, teams, tickets"
    )


def test_unknown_column_message_names_the_typo_and_the_role_columns() -> None:
    res = guard(FIN).check("SELECT nps FROM services")
    assert res.message() == (
        "unknown_column: column(s) nps do not exist; columns you can use: services(name, owner_team, service_id)"
    )
    alias = guard(SA).check("SELECT x.status FROM tickets t").message()
    assert "table alias(es) x are not defined" in alias and "tickets(" in alias
    wrong_table = guard(SA).check("SELECT company_name FROM tickets").message()
    assert "could not be resolved" in wrong_table and "company_name" not in wrong_table.split("tickets(")[0]


def test_unknown_column_message_without_catalog_tables() -> None:
    res = guard(SA).check("WITH w AS (SELECT 1 AS a) SELECT w.b FROM w")
    assert res.reasons == {Reason.UNKNOWN_COLUMN}
    assert "columns you can use" not in res.message()


# -- F1: stars over derived tables / CTEs (review test-step3-r1) ---------------------------------

STAR_APPROVED: list[tuple[str, str]] = [
    (SA, "SELECT * FROM (SELECT name FROM teams) sub"),
    (SA, "WITH q AS (SELECT team_id, name FROM teams) SELECT * FROM q ORDER BY name"),
    (SA, "WITH q AS (SELECT team_id, name FROM teams) SELECT q.* FROM q"),
    (SA, "SELECT s.* FROM (SELECT name FROM teams UNION SELECT company_name FROM customers) s"),
    (SA, "SELECT t.* FROM tickets t JOIN teams m ON m.team_id = t.team_id"),  # star on a fully visible table
    (SRE, "SELECT x.* FROM (SELECT full_name, title FROM employees) x"),
    (SRE, "SELECT * FROM (SELECT e.full_name FROM employees e) a, LATERAL (SELECT 1 AS n) l"),
]

STAR_REJECTED: list[tuple[str, str, list[str]]] = [
    (SA, "SELECT * FROM teams", ["teams"]),
    (SA, "WITH q AS (SELECT * FROM teams) SELECT name FROM q", ["teams"]),
    (SA, "SELECT * FROM (SELECT * FROM teams) s", ["teams"]),
    (SA, "SELECT m.* FROM tickets t JOIN teams m ON m.team_id = t.team_id", ["teams"]),
    (SA, "SELECT * FROM tickets t JOIN teams m ON m.team_id = t.team_id", ["teams"]),
    (SRE, "SELECT name FROM teams WHERE EXISTS (SELECT * FROM employees)", ["employees"]),
    (SRE, "SELECT count(*) FROM (SELECT * FROM employees UNION ALL SELECT * FROM employees) u", ["employees"]),
]


@pytest.mark.parametrize(("role", "sql"), STAR_APPROVED)
def test_star_over_derived_table_or_cte_is_approved(role: str, sql: str) -> None:
    res = guard(role).check(sql)
    assert res.ok, res.message()


@pytest.mark.parametrize(("role", "sql", "tables"), STAR_REJECTED)
def test_star_over_partly_hidden_base_table_is_repairable(role: str, sql: str, tables: list[str]) -> None:
    res = guard(role).check(sql)
    assert res.reasons == {Reason.STAR_OVER_HIDDEN_COLUMNS}, res.message()
    cat = contract_catalog(role)
    expected = "; ".join(f"{t}({', '.join(c.name for c in cat.tables[t].columns)})" for t in tables)
    assert res.message().endswith(f"Columns you can use: {expected}")
    assert set(_IDENT.findall(res.message())) & hidden_names(role) == set()


@pytest.mark.parametrize("role", ROLE_NAMES)
def test_star_message_never_names_a_hidden_name_for_any_partial_table(role: str) -> None:
    g = guard(role)
    partial = sorted(g._partial)
    assert partial  # every role has at least one partly hidden table
    for t in partial:
        for sql in (
            f"SELECT * FROM {t}",
            f"SELECT a.* FROM {t} a",
            f"WITH w AS (SELECT * FROM {t}) SELECT 1 AS x FROM w",
        ):
            res = g.check(sql)
            assert res.reasons == {Reason.STAR_OVER_HIDDEN_COLUMNS}, (sql, res.message())
            assert set(_IDENT.findall(res.message())) & hidden_names(role) == set(), sql


def test_star_with_an_undefined_qualifier_fails_closed() -> None:
    res = guard(SA).check("SELECT zz.* FROM teams")
    assert Reason.STAR_OVER_HIDDEN_COLUMNS in res.reasons and not res.ok


def test_star_scope_failure_fails_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(_tree: object) -> list[object]:
        raise sqlglot.errors.OptimizeError("scope")

    monkeypatch.setattr(guard_mod, "traverse_scope", boom)
    res = guard(SA).check("SELECT * FROM (SELECT name FROM teams) sub")
    assert res.reasons == {Reason.STAR_OVER_HIDDEN_COLUMNS}


def test_count_star_is_not_a_star_expansion() -> None:
    assert guard(SA).check("SELECT count(*) AS n FROM teams").ok


# -- F3: invented column whose name is hidden only in a table the query does not read ------------


@pytest.mark.parametrize("role", ROLE_NAMES)
def test_name_hidden_only_in_unread_tables_is_repairable_without_leaking(role: str) -> None:
    """For every name hidden from the role, on every visible table that has no column of that name
    (hidden or visible): unknown_column, and the message names no hidden name."""
    full = all_table_columns(roles_raw())
    cat = contract_catalog(role)
    visible = {c for t in cat.tables.values() for c in t.column_names}
    hidden_cols = sorted(frozenset().union(*full.values()) - visible)
    hidden = hidden_names(role)
    checked = 0
    for col in hidden_cols:
        for table in cat.table_names():
            if col in full[table]:
                continue  # hidden IN this table: a refusal (test above)
            res = guard(role).check(f"SELECT {col} FROM {table}")
            assert res.reasons == {Reason.UNKNOWN_COLUMN}, (role, col, table, res.message())
            assert set(_IDENT.findall(res.message())) & hidden == set(), (col, table)
            checked += 1
    assert checked > 0


@pytest.mark.parametrize(
    ("role", "sql"),
    [
        (SRE, "SELECT created_at FROM deployments"),  # bake-off: phi4-mini SQL-050/083
        (FIN, "SELECT termination_date FROM vendor_contracts"),  # bake-off: phi4-mini SQL-090
        (FIN, "SELECT v.termination_date FROM vendor_contracts v"),
    ],
)
def test_bakeoff_f3_cases_are_repairable(role: str, sql: str) -> None:
    res = guard(role).check(sql)
    assert res.reasons == {Reason.UNKNOWN_COLUMN}, res.message()


@pytest.mark.parametrize(
    ("role", "sql"),
    [
        (SRE, "SELECT created_at FROM deployments d JOIN teams t ON t.team_id = d.team_id"),  # hidden in teams
        (SRE, "SELECT d.created_at FROM deployments d JOIN teams t ON t.team_id = d.team_id"),
        (SA, "SELECT employees.full_name FROM tickets"),  # qualifier is a hidden table
        (SRE, "SELECT ctid FROM deployments"),  # system column exists on every table
    ],
)
def test_hidden_in_a_read_table_or_hidden_table_qualifier_stays_a_refusal(role: str, sql: str) -> None:
    res = guard(role).check(sql)
    assert Reason.COLUMN_NOT_IN_CATALOG in res.reasons and Reason.UNKNOWN_COLUMN not in res.reasons, res.message()


# -- F5 (test-step3-r2): a CTE column named like its CTE is a column, not a whole-row reference ---------

CTE_SELF_NAMED_APPROVED: list[tuple[str, str]] = [
    (FIN, "WITH r AS (SELECT sum(amount_usd) AS r FROM cost_records) SELECT r FROM r"),
    (
        FIN,
        "WITH daily_rate AS (SELECT sum(amount_usd) / 30.0 AS daily_rate FROM cost_records) "
        "SELECT daily_rate * 90.0 AS projected FROM daily_rate",
    ),
    (SRE, "WITH n AS (SELECT count(*) AS n FROM employees) SELECT n FROM n"),
    (SRE, "WITH a AS (SELECT full_name AS a FROM employees), b AS (SELECT a AS b FROM a) SELECT b FROM b"),
]

WHOLE_ROW_STILL_REFUSED: list[tuple[str, str]] = [
    # base table with hidden columns aliased with a CTE's name: still a base-table whole row
    (SRE, "WITH r AS (SELECT 1 AS x) SELECT r FROM employees AS r"),
    (SRE, "WITH r AS (SELECT 1 AS x) SELECT count(r) AS n FROM r AS q, employees AS r"),
    # whole row of the base table inside the CTE body
    (SRE, "WITH c AS (SELECT e AS c FROM employees e) SELECT c FROM c"),
    (SRE, "WITH c AS (SELECT employees AS c FROM employees) SELECT 1 AS one FROM c"),
    # schema-qualified reference is never a CTE
    (SRE, "WITH c AS (SELECT 1 AS x) SELECT employees FROM public.employees"),
]


@pytest.mark.parametrize(("role", "sql"), CTE_SELF_NAMED_APPROVED)
def test_cte_column_named_like_its_cte_is_approved(role: str, sql: str) -> None:
    res = guard(role).check(sql)
    assert res.ok, res.message()


@pytest.mark.parametrize(("role", "sql"), WHOLE_ROW_STILL_REFUSED)
def test_whole_row_of_a_base_table_with_hidden_columns_is_still_refused(role: str, sql: str) -> None:
    res = guard(role).check(sql)
    assert not res.ok and Reason.COLUMN_NOT_IN_CATALOG in res.reasons, res.message()


def test_base_table_aliases_skip_only_cte_references() -> None:
    tree = sqlglot.parse_one(
        "WITH c AS (SELECT 1 AS x) SELECT 1 FROM c, c AS d, tickets AS t, public.teams, employees AS c2",
        read="postgres",
    )
    assert guard_mod._base_table_aliases(tree) == {"t", "teams", "c2"}
