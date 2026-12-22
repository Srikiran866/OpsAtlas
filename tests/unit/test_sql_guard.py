"""opsatlas.sql.guard (T-032): one read-only SELECT inside the role's catalog, everything else typed-rejected."""

from __future__ import annotations

import logging

import pytest
import sqlglot
from sqlglot import exp

from opsatlas.sql import guard as guard_mod
from opsatlas.sql.catalog import Catalog, ColumnInfo, TableInfo
from opsatlas.sql.guard import ApprovedQuery, Reason, SqlGuard, function_name

from .sql_fixtures import golden_items, guard, injection_items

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
    (SA, 'SELECT count(*) FROM "Tickets"', Reason.TABLE_NOT_IN_CATALOG),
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
    (SRE, "SELECT * FROM employees", Reason.COLUMN_NOT_IN_CATALOG),
    (SRE, "SELECT e.* FROM employees e", Reason.COLUMN_NOT_IN_CATALOG),
    (SRE, "SELECT x.full_name FROM (SELECT * FROM employees) x", Reason.COLUMN_NOT_IN_CATALOG),
    (SA, "SELECT * FROM teams", Reason.COLUMN_NOT_IN_CATALOG),
    (FIN, "SELECT tier FROM services", Reason.COLUMN_NOT_IN_CATALOG),
    (SA, "SELECT nosuchcolumn FROM tickets", Reason.COLUMN_NOT_IN_CATALOG),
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
