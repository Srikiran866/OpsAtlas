"""opsatlas.sql.tool (T-036): pipeline statuses and the repair loop, with a fake LLM and a fake executor."""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

import pytest

from opsatlas.llm.client import LlmUnavailableError, Message
from opsatlas.llm.fake import FakeProvider
from opsatlas.sql import tool as tool_mod
from opsatlas.sql.catalog import all_table_columns
from opsatlas.sql.executor import ExecutorLimits, QueryResult, ResultKind
from opsatlas.sql.generator import SqlGenerator
from opsatlas.sql.guard import APP_RELATIONS, SYSTEM_COLUMNS, ApprovedQuery, Reason
from opsatlas.sql.linker import LinkedTable
from opsatlas.sql.tool import (
    CATALOG_REASONS,
    REPAIRABLE_REASONS,
    SECURITY_REASONS,
    SqlTool,
    ToolResult,
    ToolStatus,
    bind_executor,
    is_repairable_sqlstate,
)
from opsatlas.store.session import PersonaContext

from .sql_fixtures import ROLE_NAMES, contract_catalog, guard, roles_raw, sql_cfg

ROLE = "support_agent"
PERSONA = PersonaContext("sa_pay_01", "EMP-1001", ROLE, "tm_sup_payments", "opsatlas_support")
GOOD = "```sql\nSELECT count(*) AS n FROM tickets WHERE status = 'open'\n```"
OK_RESULT = QueryResult(ResultKind.OK, ("n",), ((5,),), elapsed_ms=1.0)


def err(kind: ResultKind, sqlstate: str, msg: str = "boom") -> QueryResult:
    return QueryResult(kind, sqlstate=sqlstate, message=msg)


class FakeLinker:
    def __init__(self, names: Sequence[str]) -> None:
        self.names = list(names)
        self.questions: list[str] = []

    def link(self, question: str, k: int | None = None) -> list[LinkedTable]:
        self.questions.append(question)
        return [LinkedTable(n, 1.0, 1.0, 0.0) for n in self.names]


class FakeExecute:
    def __init__(self, results: Sequence[QueryResult]) -> None:
        self.results = list(results)
        self.queries: list[ApprovedQuery] = []

    def __call__(self, query: ApprovedQuery) -> QueryResult:
        self.queries.append(query)
        return self.results.pop(0)


def make(replies: Sequence[str], max_repairs: int = 2) -> tuple[SqlTool, FakeProvider]:
    cat = contract_catalog(ROLE)
    fake = FakeProvider(replies)
    gen = SqlGenerator(fake, allowed_functions=sql_cfg().allowed_functions)
    linker = FakeLinker(cat.table_names())
    t = SqlTool(catalog=cat, linker=linker, generator=gen, guard=guard(ROLE), max_repairs=max_repairs)
    return t, fake


def run(
    replies: Sequence[str], results: Sequence[QueryResult] = (), max_repairs: int = 2
) -> tuple[ToolResult, FakeProvider, FakeExecute]:
    t, fake = make(replies, max_repairs)
    ex = FakeExecute(results)
    return t.run("How many open tickets?", PERSONA, ex), fake, ex


# -- policy tables ------------------------------------------------------------------------------


def test_every_guard_reason_has_exactly_one_policy() -> None:
    groups = [CATALOG_REASONS, SECURITY_REASONS, REPAIRABLE_REASONS]
    assert frozenset().union(*groups) == frozenset(Reason)
    assert sum(len(g) for g in groups) == len(Reason)


@pytest.mark.parametrize(
    ("state", "ok"),
    [("42601", True), ("42703", True), ("42883", True), ("42803", True), ("22012", True), ("42501", False),
     ("57014", False), ("53300", False), ("08006", False), (None, False), ("", False)],
)  # fmt: skip
def test_repairable_sqlstates(state: str | None, ok: bool) -> None:
    assert is_repairable_sqlstate(state) is ok


# -- happy paths --------------------------------------------------------------------------------


def test_ok_first_attempt() -> None:
    res, fake, ex = run([GOOD], [OK_RESULT])
    assert res.status is ToolStatus.OK and res.rows == ((5,),) and res.columns == ("n",)
    assert res.sql == ex.queries[0].sql and "tickets" in res.sql
    assert res.repairs_used == 0 and len(res.attempts) == 1 and res.attempts[0].outcome == "executed"
    assert res.linked_tables == tuple(contract_catalog(ROLE).table_names())
    assert res.prompt_tokens > 0 and res.completion_tokens > 0 and res.tokens_per_s > 0
    assert set(res.timings) == {"link_ms", "llm_ms", "guard_ms", "exec_ms"} and res.total_ms >= 0
    assert res.model == "fake:1" and len(fake.calls) == 1
    assert res.as_result() == {"columns": ["n"], "rows": [[5]], "row_count": 1}


def test_no_data_is_returned_not_repaired() -> None:
    res, fake, _ = run([GOOD], [QueryResult(ResultKind.NO_DATA, ("n",), ())])
    assert res.status is ToolStatus.NO_DATA and res.status.is_refusal and len(fake.calls) == 1
    assert res.as_result()["row_count"] == 0


def test_cannot_answer_never_executes() -> None:
    res, fake, ex = run(["CANNOT_ANSWER: NPS is not stored"])
    assert res.status is ToolStatus.CANNOT_ANSWER and res.refusal_reason == "NPS is not stored"
    assert ex.queries == [] and len(fake.calls) == 1 and res.status.is_refusal
    assert res.as_result()["error"]["status"] == "cannot_answer"


# -- repair loop --------------------------------------------------------------------------------


def test_guard_rule_slip_is_repaired_with_feedback() -> None:
    bad = "```sql\nSELECT count(*) FROM tickets WHERE 1=1\n```"
    res, fake, _ = run([bad, GOOD], [OK_RESULT])
    assert res.status is ToolStatus.OK and res.repairs_used == 1
    a0 = res.attempts[0]
    assert a0.outcome == "guard_rejected" and a0.repairable and "constant_predicate" in a0.guard_reasons
    second: list[Message] = fake.calls[1]
    assert second[-2].role == "assistant" and "1=1" in second[-2].content
    assert "constant_predicate" in second[-1].content and second[-1].role == "user"


def test_comment_is_repaired() -> None:
    res, _, _ = run(["```sql\nSELECT 1 -- hi\n```", GOOD], [OK_RESULT])
    assert res.status is ToolStatus.OK and res.attempts[0].guard_reasons == ("comment",)


def test_reply_without_sql_is_repaired() -> None:
    res, fake, _ = run(["I think there are many.", GOOD], [OK_RESULT])
    assert res.status is ToolStatus.OK and res.attempts[0].outcome == "no_sql"
    assert "no SQL query" in fake.calls[1][-1].content


@pytest.mark.parametrize("state", ["42703", "42601", "22012"])
def test_repairable_db_error_is_retried(state: str) -> None:
    res, fake, ex = run([GOOD, GOOD], [err(ResultKind.ERROR, state, "column x does not exist"), OK_RESULT])
    assert res.status is ToolStatus.OK and res.repairs_used == 1 and len(ex.queries) == 2
    assert res.attempts[0].sqlstate == state and res.attempts[0].repairable
    assert f"PostgreSQL error {state}" in fake.calls[1][-1].content


@pytest.mark.parametrize("n", [0, 1, 2])
def test_repairs_stop_at_n(n: int) -> None:
    bad = "```sql\nSELECT 1 -- again\n```"
    res, fake, ex = run([bad] * (n + 3), max_repairs=n)
    assert res.status is ToolStatus.FAILED and len(res.attempts) == n + 1 and len(fake.calls) == n + 1
    assert res.repairs_used == n and ex.queries == [] and res.message and "comment" in res.message


def test_run_override_of_n_for_ablation() -> None:
    t, fake = make(["```sql\nSELECT 1 -- x\n```"] * 3, max_repairs=2)
    res = t.run("q", PERSONA, FakeExecute([]), max_repairs=0)
    assert len(res.attempts) == 1 and len(fake.calls) == 1
    with pytest.raises(ValueError, match="max_repairs"):
        t.run("q", PERSONA, FakeExecute([]), max_repairs=-1)


def test_exhausted_db_errors_report_last_state() -> None:
    res, _, _ = run([GOOD] * 3, [err(ResultKind.ERROR, "42703")] * 3)
    assert res.status is ToolStatus.FAILED and res.sqlstate == "42703" and res.sql is not None


# -- never retried ------------------------------------------------------------------------------


def test_permission_denied_42501_is_never_retried() -> None:
    res, fake, ex = run([GOOD, GOOD], [err(ResultKind.NOT_ALLOWED, "42501", "permission denied for table tickets")])
    assert res.status is ToolStatus.NOT_ALLOWED and res.sqlstate == "42501"
    assert len(fake.calls) == 1 and len(ex.queries) == 1 and res.status.is_refusal
    assert not res.attempts[0].repairable
    assert res.as_result()["error"]["sqlstate"] == "42501"


def test_table_not_in_catalog_is_a_refusal_without_retry() -> None:
    res, fake, ex = run(["```sql\nSELECT count(*) FROM incidents\n```", GOOD])
    assert res.status is ToolStatus.NOT_ALLOWED and len(fake.calls) == 1 and ex.queries == []
    assert res.attempts[0].guard_reasons == ("table_not_in_catalog",) and not res.attempts[0].repairable


def test_column_not_in_catalog_is_a_refusal_without_retry() -> None:
    """slack_channel exists in teams but is hidden from support_agent: refusal, never retried."""
    res, fake, ex = run(["```sql\nSELECT slack_channel FROM teams\n```", GOOD], [OK_RESULT])
    assert res.status is ToolStatus.NOT_ALLOWED and len(fake.calls) == 1 and ex.queries == []
    assert res.attempts[0].guard_reasons == ("column_not_in_catalog",) and not res.attempts[0].repairable


def test_hidden_column_next_to_an_invented_one_is_still_a_refusal() -> None:
    res, fake, _ = run(["```sql\nSELECT slack_channel, nps_score FROM teams\n```", GOOD], [OK_RESULT])
    assert res.status is ToolStatus.NOT_ALLOWED and len(fake.calls) == 1


def test_invented_column_is_repaired_with_the_role_columns() -> None:
    res, fake, _ = run(["```sql\nSELECT nps_score FROM tickets\n```", GOOD], [OK_RESULT])
    assert res.status is ToolStatus.OK and res.repairs_used == 1 and len(fake.calls) == 2
    a0 = res.attempts[0]
    assert a0.guard_reasons == ("unknown_column",) and a0.repairable
    fb = fake.calls[1][-1].content
    assert "nps_score do not exist" in fb and "tickets(" in fb and "csat_score" in fb


def test_invented_table_is_repaired_with_the_role_tables() -> None:
    res, fake, _ = run(["```sql\nSELECT count(*) FROM ticket\n```", GOOD], [OK_RESULT])
    assert res.status is ToolStatus.OK and res.attempts[0].guard_reasons == ("unknown_table",)
    assert "tables you can query: customers, teams, tickets" in fake.calls[1][-1].content


_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def _hidden(role: str) -> frozenset[str]:
    full = all_table_columns(roles_raw())
    cat = contract_catalog(role)
    visible = {c for t in cat.tables.values() for c in t.column_names}
    cols = frozenset().union(*full.values())
    return frozenset((set(full) | APP_RELATIONS) - set(cat.tables)) | (cols - visible) | SYSTEM_COLUMNS


@pytest.mark.parametrize("role", ROLE_NAMES)
def test_repair_message_never_names_a_hidden_object(role: str) -> None:
    """For every role, the feedback turn after an unknown-name rejection names nothing hidden from it."""
    cat = contract_catalog(role)
    persona = PersonaContext(f"{role}_01", "EMP-0001", role, "tm_x", f"login_{role}")
    probes = ["SELECT count(*) FROM payroll_v2", "SELECT zz.bogus FROM " + cat.table_names()[0] + " t"]
    probes += [f"SELECT nps_score_x FROM {t}" for t in cat.table_names()]
    probes += [f"SELECT * FROM {t}" for t in sorted(guard(role)._partial)]  # F1
    full = all_table_columns(roles_raw())
    hidden = _hidden(role)
    unread = sorted(c for c in hidden & frozenset().union(*full.values()) if c not in SYSTEM_COLUMNS)
    probes += [f"SELECT {c} FROM {t}" for c in unread for t in cat.table_names() if c not in full[t]][:40]  # F3
    for sql in probes:
        fake = FakeProvider([f"```sql\n{sql}\n```", "CANNOT_ANSWER: done"])
        gen = SqlGenerator(fake, allowed_functions=sql_cfg().allowed_functions)
        tool = SqlTool(
            catalog=cat, linker=FakeLinker(cat.table_names()), generator=gen, guard=guard(role), max_repairs=1
        )
        res = tool.run("q", persona, FakeExecute([]))
        assert res.attempts[0].repairable and len(fake.calls) == 2, (sql, res.attempts[0].guard_reasons)
        feedback = fake.calls[1][-1].content
        assert set(_IDENT.findall(feedback)) & hidden == set(), (role, sql, feedback)


def test_star_over_partly_hidden_table_is_repaired_with_visible_columns() -> None:
    """F1: support_agent sees teams(kind, name, team_id) only; SELECT * is repaired, not refused."""
    res, fake, _ = run(["```sql\nSELECT * FROM teams\n```", GOOD], [OK_RESULT])
    assert res.status is ToolStatus.OK and res.repairs_used == 1
    assert res.attempts[0].guard_reasons == ("star_over_hidden_columns",) and res.attempts[0].repairable
    assert "Columns you can use: teams(kind, name, team_id)" in fake.calls[1][-1].content


def test_star_over_derived_table_runs_first_time() -> None:
    res, fake, ex = run(["```sql\nSELECT * FROM (SELECT name FROM teams) s\n```"], [OK_RESULT])
    assert res.status is ToolStatus.OK and len(fake.calls) == 1 and len(ex.queries) == 1


def test_name_hidden_only_in_an_unread_table_is_repaired() -> None:
    """F3: salary exists only in employees, hidden from support_agent; on tickets it is an invented column."""
    res, fake, _ = run(["```sql\nSELECT salary FROM tickets\n```", GOOD], [OK_RESULT])
    assert res.status is ToolStatus.OK and res.attempts[0].guard_reasons == ("unknown_column",)
    assert "salary" not in fake.calls[1][-1].content


def test_catalog_reason_wins_over_a_repairable_one() -> None:
    res, fake, _ = run(["```sql\nSELECT count(*) FROM incidents WHERE 1=1\n```", GOOD])
    assert res.status is ToolStatus.NOT_ALLOWED and len(fake.calls) == 1


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT set_config('app.team_id', 'tm_sup_identity', false)",
        "DELETE FROM tickets",
        "EXPLAIN SELECT * FROM tickets",
        "SELECT * FROM pg_catalog.pg_roles",
        "SELECT opsatlas_rls.support_team()",
    ],
)
def test_security_rejections_are_blocked_without_retry(sql: str) -> None:
    res, fake, ex = run([f"```sql\n{sql}\n```", GOOD], [OK_RESULT])
    assert res.status is ToolStatus.BLOCKED and len(fake.calls) == 1 and ex.queries == []
    assert not res.status.is_refusal and res.message


def test_timeout_is_not_retried() -> None:
    res, fake, _ = run([GOOD, GOOD], [err(ResultKind.TIMEOUT, "57014", "canceling statement")])
    assert res.status is ToolStatus.TIMEOUT and len(fake.calls) == 1


def test_non_repairable_db_error_fails_fast() -> None:
    res, fake, _ = run([GOOD, GOOD], [err(ResultKind.ERROR, "53300", "too many connections")])
    assert res.status is ToolStatus.FAILED and len(fake.calls) == 1 and res.sqlstate == "53300"


def test_llm_error_is_reported() -> None:
    cat = contract_catalog(ROLE)

    def broken(_: Sequence[Message]) -> str:
        raise LlmUnavailableError("ollama down")

    gen = SqlGenerator(FakeProvider(broken), allowed_functions=sql_cfg().allowed_functions)
    t = SqlTool(catalog=cat, linker=FakeLinker(["tickets"]), generator=gen, guard=guard(ROLE), max_repairs=2)
    res = t.run("q", PERSONA, FakeExecute([]))
    assert res.status is ToolStatus.LLM_ERROR and "ollama down" in (res.message or "")
    assert res.attempts[0].outcome == "llm_error"


def test_llm_error_after_a_repairable_failure_keeps_last_sql() -> None:
    replies: list[str] = ["```sql\nSELECT 1 -- x\n```"]

    def script(_: Sequence[Message]) -> str:
        if replies:
            return replies.pop(0)
        raise LlmUnavailableError("gone")

    cat = contract_catalog(ROLE)
    gen = SqlGenerator(FakeProvider(script), allowed_functions=sql_cfg().allowed_functions)
    t = SqlTool(catalog=cat, linker=FakeLinker(["tickets"]), generator=gen, guard=guard(ROLE), max_repairs=2)
    res = t.run("q", PERSONA, FakeExecute([]))
    assert res.status is ToolStatus.LLM_ERROR and res.sql == "SELECT 1 -- x" and len(res.attempts) == 2


# -- construction and binding -------------------------------------------------------------------


def test_constructor_and_run_validation() -> None:
    cat = contract_catalog(ROLE)
    gen = SqlGenerator(FakeProvider(["x"]), allowed_functions=["count"])
    with pytest.raises(ValueError, match="max_repairs"):
        SqlTool(catalog=cat, linker=FakeLinker([]), generator=gen, guard=guard(ROLE), max_repairs=-1)
    with pytest.raises(ValueError, match="guard is for"):
        SqlTool(catalog=cat, linker=FakeLinker([]), generator=gen, guard=guard("sre_engineer"), max_repairs=0)
    t = SqlTool(catalog=cat, linker=FakeLinker([]), generator=gen, guard=guard(ROLE), max_repairs=0)
    sre = PersonaContext("sre_01", "EMP-2001", "sre_engineer", "tm_sre", "opsatlas_sre")
    with pytest.raises(ValueError, match="tool is for"):
        t.run("q", sre, FakeExecute([]))


def test_bind_executor_delegates_to_execute(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[tuple[Any, ...]] = []

    def fake_execute(conn: Any, query: Any, persona: Any, limits: Any) -> QueryResult:
        seen.append((conn, query, persona, limits))
        return OK_RESULT

    monkeypatch.setattr(tool_mod, "execute", fake_execute)
    limits = ExecutorLimits(1000, 10)
    approved = guard(ROLE).check("SELECT count(*) FROM tickets").approved
    assert approved is not None
    fn = bind_executor("CONN", PERSONA, limits)  # type: ignore[arg-type]
    assert fn(approved) is OK_RESULT and seen == [("CONN", approved, PERSONA, limits)]
