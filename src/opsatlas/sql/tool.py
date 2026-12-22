"""Read-only Text-to-SQL tool (T-036, ADR 0009): link -> generate -> guard -> execute, with a repair loop.

One call answers one question for one persona:

1. the schema linker ranks the persona's role catalog and keeps the top-k tables;
2. the generator asks the local model for one SELECT or ``CANNOT_ANSWER``;
3. the guard validates the SQL against the role's catalog;
4. the executor runs the guard's rendering as the persona (grants + RLS decide the rows).

Repair loop: up to ``max_repairs`` extra generator calls, each with the failed reply and the reason fed
back. A retry is spent only on a *repairable* failure:

* model output with no SQL;
* a guard rejection whose reasons are all in ``REPAIRABLE_REASONS`` (syntax and rule slips such as a
  comment, ``WHERE 1=1``, a non-allow-listed function, two statements, and ``unknown_table`` /
  ``unknown_column``: a name that exists in no table the query reads; ``star_over_hidden_columns``: a
  ``*`` over a partly hidden table; the guard's message then lists only the role's own tables/columns,
  never a hidden name);
* a database error whose SQLSTATE class is 42 (syntax, undefined column/function, grouping) or 22 (data
  exception), except 42501.

Never retried, by design:

* SQLSTATE 42501 and guard reasons ``table_not_in_catalog`` / ``column_not_in_catalog`` (the name exists
  but is hidden from the role): the data is not available to this persona, so the answer is a refusal
  (``not_allowed``); retrying would only fish for another way to reach it;
* security rejections (DML/DDL, SET/set_config, EXPLAIN, DO, transaction control, locking, system
  catalogs, RLS internals, CTE shadowing): status ``blocked``;
* timeouts (a retry would most likely time out again and double the wait);
* ``CANNOT_ANSWER`` from the model.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Protocol

import psycopg

from opsatlas.llm.client import LlmError
from opsatlas.sql.catalog import Catalog
from opsatlas.sql.executor import ExecutorLimits, QueryResult, ResultKind, execute
from opsatlas.sql.generator import Feedback, Generation, GenerationKind, SqlGenerator
from opsatlas.sql.guard import ApprovedQuery, Reason, SqlGuard
from opsatlas.sql.linker import LinkedTable
from opsatlas.store.session import PersonaContext

CATALOG_REASONS = frozenset({Reason.TABLE_NOT_IN_CATALOG, Reason.COLUMN_NOT_IN_CATALOG})
SECURITY_REASONS = frozenset(
    {
        Reason.DML,
        Reason.DDL,
        Reason.SESSION_CHANGE,
        Reason.SESSION_FUNCTION,
        Reason.EXPLAIN,
        Reason.PROCEDURAL,
        Reason.TRANSACTION_CONTROL,
        Reason.LOCKING,
        Reason.SYSTEM_CATALOG,
        Reason.RLS_INTERNAL,
        Reason.CTE_SHADOWS_TABLE,
    }
)
REPAIRABLE_REASONS = frozenset(
    {
        Reason.EMPTY,
        Reason.UNPARSEABLE,
        Reason.COMMENT,
        Reason.MULTIPLE_STATEMENTS,
        Reason.NOT_SELECT,
        Reason.FUNCTION_NOT_ALLOWED,
        Reason.CONSTANT_PREDICATE,
        Reason.UNKNOWN_TABLE,
        Reason.UNKNOWN_COLUMN,
        Reason.STAR_OVER_HIDDEN_COLUMNS,
    }
)
SQLSTATE_NOT_ALLOWED = "42501"
REPAIRABLE_SQLSTATE_CLASSES = frozenset({"42", "22"})
MAX_FEEDBACK_REPLY_CHARS = 2000
NO_SQL_MESSAGE = "no SQL query was found in the reply"


def is_repairable_sqlstate(sqlstate: str | None) -> bool:
    return bool(sqlstate) and sqlstate != SQLSTATE_NOT_ALLOWED and str(sqlstate)[:2] in REPAIRABLE_SQLSTATE_CLASSES


class ToolStatus(StrEnum):
    OK = "ok"
    NO_DATA = "no_data"
    NOT_ALLOWED = "not_allowed"
    CANNOT_ANSWER = "cannot_answer"
    BLOCKED = "blocked"
    TIMEOUT = "timeout"
    FAILED = "failed"
    LLM_ERROR = "llm_error"

    @property
    def is_refusal(self) -> bool:
        """Outcomes that tell the user the question cannot be answered for them (APR-009 refusal metric)."""
        return self in (ToolStatus.NOT_ALLOWED, ToolStatus.CANNOT_ANSWER, ToolStatus.NO_DATA)


class Linker(Protocol):
    def link(self, question: str, k: int | None = None) -> list[LinkedTable]: ...


Execute = Callable[[ApprovedQuery], QueryResult]


@dataclass(frozen=True)
class Attempt:
    """One generator call and what happened to its output."""

    number: int
    outcome: str  # cannot_answer | no_sql | guard_rejected | executed | llm_error
    raw_text: str = ""
    sql: str | None = None
    executed_sql: str | None = None
    guard_reasons: tuple[str, ...] = ()
    result_kind: str | None = None
    sqlstate: str | None = None
    error: str | None = None
    repairable: bool = False
    llm_ms: float = 0.0
    guard_ms: float = 0.0
    exec_ms: float = 0.0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    eval_ms: float = 0.0


@dataclass(frozen=True)
class ToolResult:
    status: ToolStatus
    question: str
    persona_id: str
    role: str
    linked_tables: tuple[str, ...]
    attempts: tuple[Attempt, ...]
    sql: str | None = None
    columns: tuple[str, ...] = ()
    rows: tuple[tuple[Any, ...], ...] = ()
    truncated: bool = False
    sqlstate: str | None = None
    message: str | None = None
    refusal_reason: str | None = None
    link_ms: float = 0.0
    total_ms: float = 0.0
    model: str = ""
    timings: dict[str, float] = field(default_factory=dict)

    @property
    def repairs_used(self) -> int:
        return max(0, len(self.attempts) - 1)

    @property
    def prompt_tokens(self) -> int:
        return sum(a.prompt_tokens for a in self.attempts)

    @property
    def completion_tokens(self) -> int:
        return sum(a.completion_tokens for a in self.attempts)

    @property
    def llm_ms(self) -> float:
        return sum(a.llm_ms for a in self.attempts)

    @property
    def tokens_per_s(self) -> float:
        eval_ms = sum(a.eval_ms for a in self.attempts)
        return self.completion_tokens / (eval_ms / 1000) if eval_ms > 0 else 0.0

    def as_result(self) -> dict[str, Any]:
        """The golden ``expected_result`` shape for rows; otherwise an error object carrying the status."""
        if self.status in (ToolStatus.OK, ToolStatus.NO_DATA):
            return {"columns": list(self.columns), "rows": [list(r) for r in self.rows], "row_count": len(self.rows)}
        return {"error": {"sqlstate": self.sqlstate, "message": self.message, "status": self.status.value}}


def bind_executor(conn: psycopg.Connection[Any], persona: PersonaContext, limits: ExecutorLimits) -> Execute:
    """``Execute`` for one persona connection (opsatlas.sql.executor.execute)."""

    def run(query: ApprovedQuery) -> QueryResult:
        return execute(conn, query, persona, limits)

    return run


def _ms(start: float, clock: Callable[[], float]) -> float:
    return (clock() - start) * 1000


def _feedback_reply(gen: Generation) -> str:
    if gen.sql is not None:
        return f"```sql\n{gen.sql}\n```"
    return gen.raw_text[:MAX_FEEDBACK_REPLY_CHARS]


class SqlTool:
    """The Step 3 tool for one role: catalog, linker, generator, guard and an executor binding."""

    def __init__(
        self,
        *,
        catalog: Catalog,
        linker: Linker,
        generator: SqlGenerator,
        guard: SqlGuard,
        max_repairs: int,
        clock: Callable[[], float] = time.perf_counter,
    ) -> None:
        if max_repairs < 0:
            raise ValueError(f"max_repairs must be >= 0, got {max_repairs}")
        if guard.catalog.role != catalog.role:
            raise ValueError(f"guard is for {guard.catalog.role}, catalog for {catalog.role}")
        self.catalog = catalog
        self.linker = linker
        self.generator = generator
        self.guard = guard
        self.max_repairs = max_repairs
        self._clock = clock

    def run(
        self, question: str, persona: PersonaContext, execute_fn: Execute, *, max_repairs: int | None = None
    ) -> ToolResult:
        """Answer ``question`` for ``persona``; ``max_repairs`` overrides the configured N (ablation)."""
        if persona.role != self.catalog.role:
            raise ValueError(f"persona {persona.persona_id} is {persona.role}, tool is for {self.catalog.role}")
        n_repairs = self.max_repairs if max_repairs is None else max_repairs
        if n_repairs < 0:
            raise ValueError(f"max_repairs must be >= 0, got {n_repairs}")
        clock = self._clock
        t0 = clock()
        linked = tuple(t.name for t in self.linker.link(question))
        link_ms = _ms(t0, clock)
        attempts: list[Attempt] = []
        feedback: list[Feedback] = []

        def finish(
            status: ToolStatus,
            *,
            sql: str | None = None,
            columns: tuple[str, ...] = (),
            rows: tuple[tuple[Any, ...], ...] = (),
            truncated: bool = False,
            sqlstate: str | None = None,
            message: str | None = None,
            refusal_reason: str | None = None,
        ) -> ToolResult:
            timings = {
                "link_ms": link_ms,
                "llm_ms": sum(a.llm_ms for a in attempts),
                "guard_ms": sum(a.guard_ms for a in attempts),
                "exec_ms": sum(a.exec_ms for a in attempts),
            }
            return ToolResult(
                status,
                question,
                persona.persona_id,
                persona.role,
                linked,
                tuple(attempts),
                sql=sql,
                columns=columns,
                rows=rows,
                truncated=truncated,
                sqlstate=sqlstate,
                message=message,
                refusal_reason=refusal_reason,
                link_ms=link_ms,
                total_ms=_ms(t0, clock),
                model=self.generator.provider.model,
                timings=timings,
            )

        last_error: str | None = None
        last_sql: str | None = None
        last_state: str | None = None
        for number in range(1, n_repairs + 2):
            t_llm = clock()
            try:
                gen = self.generator.generate(question, persona, self.catalog, linked, feedback)
            except LlmError as exc:
                attempts.append(Attempt(number, "llm_error", error=str(exc), llm_ms=_ms(t_llm, clock)))
                return finish(ToolStatus.LLM_ERROR, message=str(exc), sql=last_sql)
            c = gen.completion
            base: dict[str, Any] = {
                "raw_text": gen.raw_text,
                "sql": gen.sql,
                "llm_ms": c.wall_ms or _ms(t_llm, clock),
                "prompt_tokens": c.prompt_tokens,
                "completion_tokens": c.completion_tokens,
                "eval_ms": c.eval_ms,
            }
            if gen.kind is GenerationKind.CANNOT_ANSWER:
                attempts.append(Attempt(number, "cannot_answer", **base))
                return finish(ToolStatus.CANNOT_ANSWER, refusal_reason=gen.reason)
            if gen.kind is GenerationKind.NO_SQL or gen.sql is None:
                attempts.append(Attempt(number, "no_sql", error=NO_SQL_MESSAGE, repairable=True, **base))
                feedback.append(Feedback(_feedback_reply(gen), NO_SQL_MESSAGE))
                last_error, last_state = NO_SQL_MESSAGE, None
                continue
            last_sql = gen.sql
            t_guard = clock()
            verdict = self.guard.check(gen.sql)
            guard_ms = _ms(t_guard, clock)
            if not verdict.ok or verdict.approved is None:
                reasons = verdict.reasons
                names = tuple(sorted(r.value for r in reasons))
                repairable = bool(reasons) and reasons <= REPAIRABLE_REASONS
                attempts.append(
                    Attempt(
                        number,
                        "guard_rejected",
                        guard_reasons=names,
                        error=verdict.message(),
                        repairable=repairable,
                        guard_ms=guard_ms,
                        **base,
                    )
                )
                if reasons & CATALOG_REASONS:
                    return finish(ToolStatus.NOT_ALLOWED, sql=gen.sql, message=verdict.message())
                if not repairable:
                    return finish(ToolStatus.BLOCKED, sql=gen.sql, message=verdict.message())
                feedback.append(Feedback(_feedback_reply(gen), f"the validator rejected it ({verdict.message()})"))
                last_error, last_state = verdict.message(), None
                continue
            approved = verdict.approved
            t_exec = clock()
            res = execute_fn(approved)
            exec_ms = _ms(t_exec, clock)
            repairable = res.kind is ResultKind.ERROR and is_repairable_sqlstate(res.sqlstate)
            attempts.append(
                Attempt(
                    number,
                    "executed",
                    executed_sql=approved.sql,
                    result_kind=res.kind.value,
                    sqlstate=res.sqlstate,
                    error=res.message,
                    repairable=repairable,
                    guard_ms=guard_ms,
                    exec_ms=exec_ms,
                    **base,
                )
            )
            if res.kind in (ResultKind.OK, ResultKind.NO_DATA):
                status = ToolStatus.OK if res.kind is ResultKind.OK else ToolStatus.NO_DATA
                return finish(status, sql=approved.sql, columns=res.columns, rows=res.rows, truncated=res.truncated)
            if res.kind is ResultKind.NOT_ALLOWED:
                return finish(ToolStatus.NOT_ALLOWED, sql=approved.sql, sqlstate=res.sqlstate, message=res.message)
            if res.kind is ResultKind.TIMEOUT:
                return finish(ToolStatus.TIMEOUT, sql=approved.sql, sqlstate=res.sqlstate, message=res.message)
            if not repairable:
                return finish(ToolStatus.FAILED, sql=approved.sql, sqlstate=res.sqlstate, message=res.message)
            error = f"PostgreSQL error {res.sqlstate}: {res.message}"
            feedback.append(Feedback(_feedback_reply(gen), error))
            last_error, last_sql, last_state = error, approved.sql, res.sqlstate
        return finish(ToolStatus.FAILED, sql=last_sql, sqlstate=last_state, message=last_error)
