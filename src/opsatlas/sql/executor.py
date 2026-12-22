"""Safe executor for guard-approved SQL (T-033, ADR 0007).

Runs an ``ApprovedQuery`` on a persona connection (opsatlas.store.session) so the database's grants
and row-level security decide what the persona sees. Per query:

1. the connection must be idle (no open transaction) and the approved query's role must equal the
   persona's role;
2. ``BEGIN``; ``SET TRANSACTION READ ONLY``; transaction-local ``statement_timeout`` and
   ``search_path = public`` (both from trusted code, via ``set_config(..., true)``);
3. re-check inside that transaction: the login is not a superuser / BYPASSRLS member, it is the
   persona's own login role, and ``app.user_id`` / ``app.team_id`` hold the persona's values;
   otherwise ``UnsafeConnectionError`` is raised and nothing runs;
4. run the SQL with the extended query protocol (``prepare=True``), so PostgreSQL rejects a string with
   more than one command even if one ever got past the guard; fetch at most ``row_cap + 1`` rows
   (``truncated`` flags the extra row), roll back.

Results are typed (``ResultKind``): ``ok``, ``no_data`` (zero rows), ``not_allowed`` (SQLSTATE 42501),
``timeout`` (57014), ``error`` (any other database error, with SQLSTATE and message).
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

import psycopg
from psycopg import errors
from psycopg.pq import TransactionStatus

from opsatlas.config import SqlConfig
from opsatlas.sql.guard import ApprovedQuery
from opsatlas.store.session import PersonaContext

SQLSTATE_NOT_ALLOWED = "42501"
SQLSTATE_TIMEOUT = "57014"


class ExecutorError(RuntimeError):
    """A programming or configuration error: the query was not run."""


class UnsafeConnectionError(ExecutorError):
    """The connection is privileged (superuser/BYPASSRLS) or not the persona's own session."""


class ResultKind(StrEnum):
    OK = "ok"
    NO_DATA = "no_data"
    NOT_ALLOWED = "not_allowed"
    TIMEOUT = "timeout"
    ERROR = "error"


@dataclass(frozen=True)
class ExecutorLimits:
    statement_timeout_ms: int
    row_cap: int

    def __post_init__(self) -> None:
        if self.statement_timeout_ms <= 0:
            raise ExecutorError(f"statement_timeout_ms must be > 0, got {self.statement_timeout_ms}")
        if self.row_cap <= 0:
            raise ExecutorError(f"row_cap must be > 0, got {self.row_cap}")

    @classmethod
    def from_config(cls, cfg: SqlConfig) -> ExecutorLimits:
        return cls(cfg.statement_timeout_ms, cfg.row_cap)


@dataclass(frozen=True)
class QueryResult:
    kind: ResultKind
    columns: tuple[str, ...] = ()
    rows: tuple[tuple[Any, ...], ...] = ()
    truncated: bool = False
    sqlstate: str | None = None
    message: str | None = None
    elapsed_ms: float = 0.0

    @property
    def row_count(self) -> int:
        return len(self.rows)

    def as_result(self) -> dict[str, Any]:
        """The golden ``expected_result`` shape (eval/answer_match.py): rows or an error."""
        if self.kind in (ResultKind.OK, ResultKind.NO_DATA):
            return {"columns": list(self.columns), "rows": [list(r) for r in self.rows], "row_count": self.row_count}
        return {"error": {"sqlstate": self.sqlstate, "message": self.message}}


_VERIFY_SQL = """
SELECT current_user,
       EXISTS (SELECT 1 FROM pg_roles r
               WHERE (r.rolsuper OR r.rolbypassrls) AND pg_has_role(current_user, r.oid, 'MEMBER')),
       current_setting('app.user_id', true), current_setting('app.team_id', true),
       current_setting('transaction_read_only')
"""


def verify_connection(conn: psycopg.Connection[Any], persona: PersonaContext) -> None:
    """Raise ``UnsafeConnectionError`` unless ``conn`` is the persona's own unprivileged, read-only session."""
    row = conn.execute(_VERIFY_SQL).fetchone()
    if row is None:  # pragma: no cover - a SELECT without FROM always returns one row
        raise UnsafeConnectionError("connection check returned no row")
    user, privileged, user_id, team_id, read_only = str(row[0]), bool(row[1]), row[2], row[3], row[4]
    if privileged:
        raise UnsafeConnectionError(f"refusing to run model SQL as {user}: superuser or BYPASSRLS")
    if user != persona.login_role:
        raise UnsafeConnectionError(f"connected as {user}, expected {persona.login_role}")
    if user_id != persona.employee_id or team_id != persona.team_id:
        raise UnsafeConnectionError(f"session context ({user_id}, {team_id}) is not persona {persona.persona_id}")
    if read_only != "on":
        raise UnsafeConnectionError("transaction is not read-only")


def execute(
    conn: psycopg.Connection[Any], query: ApprovedQuery, persona: PersonaContext, limits: ExecutorLimits
) -> QueryResult:
    """Run a guard-approved query as ``persona``; see the module docstring for the steps."""
    if not isinstance(query, ApprovedQuery):
        raise ExecutorError("execute() takes an ApprovedQuery from SqlGuard.check")
    if query.role != persona.role:
        raise ExecutorError(f"query was approved for role {query.role}, persona {persona.persona_id} is {persona.role}")
    return _run_sql(conn, query.sql, persona, limits)


def _run_sql(conn: psycopg.Connection[Any], sql: str, persona: PersonaContext, limits: ExecutorLimits) -> QueryResult:
    """Execution path WITHOUT the guard. Only ``execute`` and integration tests call it."""
    if conn.closed:
        raise ExecutorError("connection is closed")
    if conn.info.transaction_status != TransactionStatus.IDLE:
        raise ExecutorError("connection has an open transaction; the executor needs its own")
    start = time.perf_counter()
    try:
        with conn.transaction(force_rollback=True):
            conn.execute("SET TRANSACTION READ ONLY")
            conn.execute(
                "SELECT set_config('statement_timeout', %s, true), set_config('search_path', 'public', true)",
                (f"{limits.statement_timeout_ms}ms",),
            )
            verify_connection(conn, persona)
            with conn.cursor() as cur:
                # prepare=True sends the text through the extended query protocol (Parse/Bind/Execute),
                # where PostgreSQL itself rejects a string holding more than one command (42601). The
                # guard already allows exactly one statement; this is the second, independent stop
                # (review test-step3-r1 F2, ADR 0007).
                cur.execute(sql, prepare=True)
                columns = tuple(d.name for d in cur.description or ())
                fetched = cur.fetchmany(limits.row_cap + 1) if cur.description else []
    except errors.InsufficientPrivilege as exc:
        return _failure(ResultKind.NOT_ALLOWED, exc, start)
    except errors.QueryCanceled as exc:
        return _failure(ResultKind.TIMEOUT, exc, start)
    except psycopg.Error as exc:
        if isinstance(exc, psycopg.OperationalError) and conn.closed:
            raise
        return _failure(ResultKind.ERROR, exc, start)
    elapsed = (time.perf_counter() - start) * 1000
    truncated = len(fetched) > limits.row_cap
    rows = tuple(tuple(r) for r in fetched[: limits.row_cap])
    kind = ResultKind.OK if rows else ResultKind.NO_DATA
    return QueryResult(kind, columns, rows, truncated, elapsed_ms=elapsed)


def _failure(kind: ResultKind, exc: psycopg.Error, start: float) -> QueryResult:
    message = exc.diag.message_primary or next(iter(str(exc).splitlines()), "")
    return QueryResult(
        kind,
        sqlstate=exc.sqlstate,
        message=message,
        elapsed_ms=(time.perf_counter() - start) * 1000,
    )
