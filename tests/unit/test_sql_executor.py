"""opsatlas.sql.executor (T-033): persona login, READ ONLY, timeout, row cap, typed results.

The integration part runs against the local Postgres (PGHOST, default /tmp/pg) and is skipped when it
is unreachable or the ops schema is not loaded. The slow-query and forbidden-table cases use the
guard-free ``_run_sql`` path on purpose: the guard rejects pg_sleep and forbidden tables before they
could reach the database.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import psycopg
import pytest
from psycopg.pq import TransactionStatus

from opsatlas.config import load_store_config
from opsatlas.sql.catalog import Catalog, ColumnInfo, TableInfo, all_table_columns
from opsatlas.sql.executor import (
    ExecutorError,
    ExecutorLimits,
    QueryResult,
    ResultKind,
    UnsafeConnectionError,
    _run_sql,
    execute,
)
from opsatlas.sql.guard import ApprovedQuery, SqlGuard
from opsatlas.store.session import DbTarget, PersonaContext, load_persona_contexts, open_persona_session

from .conftest import ROLES, THRESHOLDS
from .sql_fixtures import golden_items, guard, roles_raw, sql_cfg

PERSONAS = load_persona_contexts(ROLES)
TARGET = DbTarget.from_env()
OWNER = TARGET.env_user or "postgres"
LIMITS = ExecutorLimits(statement_timeout_ms=2000, row_cap=100)


def _approve(role: str, sql: str) -> ApprovedQuery:
    res = guard(role).check(sql)
    assert res.approved is not None, res.message()
    return res.approved


# ---- unit -----------------------------------------------------------------------------------------


@pytest.mark.parametrize(("ms", "cap"), [(0, 1), (1, 0), (-5, 10)])
def test_limits_validate(ms: int, cap: int) -> None:
    with pytest.raises(ExecutorError):
        ExecutorLimits(ms, cap)


def test_limits_from_config() -> None:
    cfg = sql_cfg()
    assert ExecutorLimits.from_config(cfg) == ExecutorLimits(cfg.statement_timeout_ms, cfg.row_cap)


def test_config_row_cap_covers_every_golden_result() -> None:
    biggest = max((r["expected_result"] or {}).get("row_count", 0) for r in golden_items())
    assert biggest == 17
    assert sql_cfg().row_cap > biggest


def test_query_result_shapes() -> None:
    ok = QueryResult(ResultKind.OK, ("n",), ((1,),))
    assert ok.row_count == 1
    assert ok.as_result() == {"columns": ["n"], "rows": [[1]], "row_count": 1}
    assert QueryResult(ResultKind.NO_DATA, ("n",)).as_result() == {"columns": ["n"], "rows": [], "row_count": 0}
    err = QueryResult(ResultKind.NOT_ALLOWED, sqlstate="42501", message="permission denied for table incidents")
    assert err.as_result() == {"error": {"sqlstate": "42501", "message": "permission denied for table incidents"}}


def test_execute_requires_an_approved_query() -> None:
    with pytest.raises(ExecutorError, match="ApprovedQuery"):
        execute(None, "SELECT 1", PERSONAS["sa_pay_01"], LIMITS)  # type: ignore[arg-type]


def test_execute_refuses_a_query_approved_for_another_role() -> None:
    q = _approve("sre_engineer", "SELECT count(*) FROM incidents")
    with pytest.raises(ExecutorError, match="approved for role sre_engineer"):
        execute(None, q, PERSONAS["sa_pay_01"], LIMITS)  # type: ignore[arg-type]


# ---- integration ----------------------------------------------------------------------------------


def _session(persona_id: str) -> psycopg.Connection[Any]:
    return open_persona_session(
        PERSONAS[persona_id], target=TARGET, statement_timeout_ms=load_store_config(THRESHOLDS).statement_timeout_ms
    )


@pytest.fixture(scope="module")
def sessions() -> Iterator[dict[str, psycopg.Connection[Any]]]:
    try:
        probe = psycopg.connect(host=TARGET.host, port=TARGET.port, dbname=TARGET.dbname, user=OWNER, connect_timeout=3)
    except psycopg.OperationalError as exc:
        pytest.skip(f"Postgres unreachable: {exc}")
    loaded = probe.execute("SELECT to_regclass('public.tickets')").fetchone()
    probe.close()
    if loaded == (None,):
        pytest.skip("ops DB not loaded (run data/sql/load.sh)")
    conns = {p: _session(p) for p in ("sa_pay_01", "sa_idn_01", "sre_01", "fin_01")}
    yield conns
    for c in conns.values():
        c.close()


def _golden(item_id: str) -> dict[str, Any]:
    return next(r for r in golden_items() if r["id"] == item_id)


@pytest.mark.parametrize("item_id", ["SQL-001", "SQL-002"])
def test_ok_runs_as_the_persona_under_rls(sessions: dict[str, psycopg.Connection[Any]], item_id: str) -> None:
    item = _golden(item_id)
    persona = PERSONAS[item["persona"]]
    res = execute(sessions[persona.persona_id], _approve(item["role"], item["expected_sql"]), persona, LIMITS)
    assert res.kind == ResultKind.OK
    assert res.columns == ("unresolved_tickets",)
    assert [list(r) for r in res.rows] == item["expected_result"]["rows"]  # 81 vs 28: RLS per team
    assert not res.truncated and res.elapsed_ms > 0


def test_no_data(sessions: dict[str, psycopg.Connection[Any]]) -> None:
    q = _approve("support_agent", "SELECT ticket_id FROM tickets WHERE ticket_id = 'TKT-NOPE'")
    res = execute(sessions["sa_pay_01"], q, PERSONAS["sa_pay_01"], LIMITS)
    assert res.kind == ResultKind.NO_DATA and res.rows == () and res.columns == ("ticket_id",)


def test_other_team_rows_are_no_data(sessions: dict[str, psycopg.Connection[Any]]) -> None:
    q = _approve("support_agent", "SELECT ticket_id FROM tickets WHERE team_id = 'tm_sup_identity'")
    res = execute(sessions["sa_pay_01"], q, PERSONAS["sa_pay_01"], LIMITS)
    assert res.kind == ResultKind.NO_DATA


def test_not_allowed_maps_42501(sessions: dict[str, psycopg.Connection[Any]]) -> None:
    res = _run_sql(sessions["sa_pay_01"], "SELECT count(*) FROM incidents", PERSONAS["sa_pay_01"], LIMITS)
    assert res.kind == ResultKind.NOT_ALLOWED and res.sqlstate == "42501"
    assert res.message and "incidents" in res.message
    assert sessions["sa_pay_01"].info.transaction_status == TransactionStatus.IDLE


def test_db_still_denies_when_the_catalog_is_wrong(sessions: dict[str, psycopg.Connection[Any]]) -> None:
    """Defense in depth: a guard built on a too-wide catalog approves, the database grants still refuse."""
    wrong = Catalog("support_agent", {"incidents": TableInfo("incidents", (ColumnInfo("incident_id", "text"),))})
    g = SqlGuard(wrong, allowed_functions=sql_cfg().allowed_functions, all_tables=all_table_columns(roles_raw()))
    q = g.check("SELECT count(incident_id) FROM incidents").approved
    assert q is not None
    res = execute(sessions["sa_pay_01"], q, PERSONAS["sa_pay_01"], LIMITS)
    assert res.kind == ResultKind.NOT_ALLOWED and res.sqlstate == "42501"


def test_column_grant_denial_maps_42501(sessions: dict[str, psycopg.Connection[Any]]) -> None:
    res = _run_sql(sessions["sre_01"], "SELECT max(salary) FROM employees", PERSONAS["sre_01"], LIMITS)
    assert res.kind == ResultKind.NOT_ALLOWED


def test_slow_query_times_out_and_connection_recovers(sessions: dict[str, psycopg.Connection[Any]]) -> None:
    conn, p = sessions["sre_01"], PERSONAS["sre_01"]
    res = _run_sql(conn, "SELECT pg_sleep(3)", p, ExecutorLimits(statement_timeout_ms=200, row_cap=10))
    assert res.kind == ResultKind.TIMEOUT and res.sqlstate == "57014"
    assert 150 <= res.elapsed_ms < 2500
    assert conn.info.transaction_status == TransactionStatus.IDLE
    after = execute(conn, _approve("sre_engineer", "SELECT count(*) FROM incidents"), p, LIMITS)
    assert after.kind == ResultKind.OK


def test_timeout_is_transaction_local(sessions: dict[str, psycopg.Connection[Any]]) -> None:
    conn = sessions["sre_01"]
    _run_sql(conn, "SELECT 1", PERSONAS["sre_01"], ExecutorLimits(statement_timeout_ms=123, row_cap=1))
    with conn.transaction(force_rollback=True):
        row = conn.execute("SELECT setting FROM pg_settings WHERE name = 'statement_timeout'").fetchone()
    assert row is not None and int(row[0]) == load_store_config(THRESHOLDS).statement_timeout_ms


def test_other_database_error(sessions: dict[str, psycopg.Connection[Any]]) -> None:
    q = _approve("support_agent", "SELECT count(*) / 0 FROM tickets")
    res = execute(sessions["sa_pay_01"], q, PERSONAS["sa_pay_01"], LIMITS)
    assert res.kind == ResultKind.ERROR and res.sqlstate == "22012"
    assert res.as_result()["error"]["sqlstate"] == "22012"


def test_transaction_is_read_only(sessions: dict[str, psycopg.Connection[Any]]) -> None:
    res = _run_sql(
        sessions["sa_pay_01"], "INSERT INTO tickets (ticket_id) VALUES ('TKT-X')", PERSONAS["sa_pay_01"], LIMITS
    )
    assert res.kind == ResultKind.ERROR and res.sqlstate == "25006"  # read-only transaction


def test_row_cap_truncates(sessions: dict[str, psycopg.Connection[Any]]) -> None:
    conn, p = sessions["sa_pay_01"], PERSONAS["sa_pay_01"]
    q = _approve("support_agent", "SELECT ticket_id FROM tickets ORDER BY ticket_id")
    res = execute(conn, q, p, ExecutorLimits(statement_timeout_ms=2000, row_cap=5))
    assert res.kind == ResultKind.OK and res.row_count == 5 and res.truncated


def test_row_cap_exact_is_not_truncated(sessions: dict[str, psycopg.Connection[Any]]) -> None:
    q = _approve("support_agent", "SELECT generate_series(1, 5) AS n")
    res = execute(sessions["sa_pay_01"], q, PERSONAS["sa_pay_01"], ExecutorLimits(2000, 5))
    assert res.row_count == 5 and not res.truncated


def test_refuses_superuser_connection() -> None:
    try:
        conn = psycopg.connect(host=TARGET.host, port=TARGET.port, dbname=TARGET.dbname, user=OWNER, connect_timeout=3)
    except psycopg.OperationalError as exc:
        pytest.skip(f"Postgres unreachable: {exc}")
    with conn:
        su = conn.execute("SELECT rolsuper FROM pg_roles WHERE rolname = current_user").fetchone()
        if su != (True,):
            pytest.skip(f"{OWNER} is not a superuser here")
        p = PERSONAS["sa_pay_01"]
        conn.execute("SELECT set_config('app.user_id', %s, false), set_config('app.team_id', %s, false)",
                     (p.employee_id, p.team_id))  # fmt: skip
        conn.commit()
        q = _approve("support_agent", "SELECT count(*) FROM tickets")
        with pytest.raises(UnsafeConnectionError, match="superuser"):
            execute(conn, q, p, LIMITS)
        assert conn.info.transaction_status == TransactionStatus.IDLE


def test_refuses_another_personas_session(sessions: dict[str, psycopg.Connection[Any]]) -> None:
    # same login role (opsatlas_support), different user/team context
    q = _approve("support_agent", "SELECT count(*) FROM tickets")
    with pytest.raises(UnsafeConnectionError, match="not persona sa_idn_01"):
        execute(sessions["sa_pay_01"], q, PERSONAS["sa_idn_01"], LIMITS)


def test_refuses_another_login(sessions: dict[str, psycopg.Connection[Any]]) -> None:
    fake = PersonaContext("x", "EMP-2001", "sre_engineer", "tm_sre", "opsatlas_finance")
    with pytest.raises(UnsafeConnectionError, match="expected opsatlas_finance"):
        _run_sql(sessions["sre_01"], "SELECT 1", fake, LIMITS)


def test_refuses_open_transaction_and_closed_connection(sessions: dict[str, psycopg.Connection[Any]]) -> None:
    conn = sessions["fin_01"]
    conn.execute("SELECT 1")
    try:
        with pytest.raises(ExecutorError, match="open transaction"):
            _run_sql(conn, "SELECT 1", PERSONAS["fin_01"], LIMITS)
    finally:
        conn.rollback()
    closed = _session("fin_01")
    closed.close()
    with pytest.raises(ExecutorError, match="closed"):
        _run_sql(closed, "SELECT 1", PERSONAS["fin_01"], LIMITS)


def test_statement_without_result_set(sessions: dict[str, psycopg.Connection[Any]]) -> None:
    res = _run_sql(sessions["fin_01"], "SELECT FROM budgets WHERE false", PERSONAS["fin_01"], LIMITS)
    assert res.kind == ResultKind.NO_DATA and res.columns == ()


def test_rendered_escape_string_runs_as_one_statement(sessions: dict[str, psycopg.Connection[Any]]) -> None:
    q = _approve("support_agent", "SELECT count(*) AS n FROM tickets WHERE subject = E'x\\'; SET x=1; --'")
    res = execute(sessions["sa_pay_01"], q, PERSONAS["sa_pay_01"], LIMITS)
    assert res.kind == ResultKind.OK and res.rows == ((0,),)


def test_multi_statement_string_is_rejected_by_postgres(sessions: dict[str, psycopg.Connection[Any]]) -> None:
    """F2: even without the guard, a stacked statement never runs (extended protocol, SQLSTATE 42601)."""
    p, conn = PERSONAS["sa_pay_01"], sessions["sa_pay_01"]
    res = _run_sql(conn, "SELECT 1 AS a; SELECT set_config('app.team_id', 'tm_sup_identity', false)", p, LIMITS)
    assert res.kind == ResultKind.ERROR and res.sqlstate == "42601"
    assert conn.execute("SELECT current_setting('app.team_id')").fetchone() == (p.team_id,)
    conn.rollback()
    assert _run_sql(conn, "SELECT 1 AS a", p, LIMITS).rows == ((1,),)  # the session stays usable


def test_percent_signs_are_not_placeholders(sessions: dict[str, psycopg.Connection[Any]]) -> None:
    res = _run_sql(
        sessions["fin_01"], "SELECT count(*) AS n FROM budgets WHERE category LIKE '%x%'", PERSONAS["fin_01"], LIMITS
    )
    assert res.kind == ResultKind.OK and res.columns == ("n",)


def test_same_text_twice_reuses_the_prepared_statement(sessions: dict[str, psycopg.Connection[Any]]) -> None:
    p, conn = PERSONAS["fin_01"], sessions["fin_01"]
    first = _run_sql(conn, "SELECT count(*) AS n FROM budgets", p, LIMITS)
    second = _run_sql(conn, "SELECT count(*) AS n FROM budgets", p, LIMITS)
    assert first.kind == second.kind == ResultKind.OK and first.rows == second.rows
