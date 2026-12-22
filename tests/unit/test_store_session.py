from typing import Any, cast

import psycopg
import pytest

from opsatlas.store.session import (
    DbTarget,
    PersonaContext,
    SessionError,
    configure_session,
    load_persona_contexts,
    persona_contexts_from_mapping,
    persona_session,
)

from .conftest import ROLES

SA = PersonaContext("sa_pay_01", "EMP-1001", "support_agent", "tm_sup_payments", "opsatlas_support")


class FakeResult:
    def __init__(self, row: tuple[Any, ...] | None) -> None:
        self.row = row

    def fetchone(self) -> tuple[Any, ...] | None:
        return self.row


class FakeConn:
    def __init__(self, user: str, privileged: bool) -> None:
        self.user, self.privileged = user, privileged
        self.calls: list[tuple[str, Any]] = []

    def execute(self, sql: str, params: Any = None) -> FakeResult:
        self.calls.append((sql, params))
        return FakeResult((self.user, self.privileged))


def test_repo_personas() -> None:
    ctx = load_persona_contexts(ROLES)
    assert len(ctx) == 9
    assert ctx["sa_pay_01"] == SA
    assert ctx["sre_02"].login_role == "opsatlas_sre" and ctx["sre_02"].team_id == "tm_eng_platform"
    assert {c.login_role for c in ctx.values()} == {"opsatlas_support", "opsatlas_sre", "opsatlas_finance"}


def _raw(**over: Any) -> dict[str, Any]:
    raw: dict[str, Any] = {
        "roles": {"support_agent": {"db_login_role": "opsatlas_support"}},
        "personas": [{"persona_id": "p", "employee_id": "E", "role": "support_agent", "team_id": "t"}],
    }
    raw.update(over)
    return raw


def test_mapping_errors() -> None:
    with pytest.raises(SessionError, match="unknown role"):
        persona_contexts_from_mapping(
            _raw(personas=[{"persona_id": "p", "employee_id": "E", "role": "x", "team_id": "t"}])
        )
    with pytest.raises(SessionError, match="no db_login_role"):
        persona_contexts_from_mapping(_raw(roles={"support_agent": {}}))
    with pytest.raises(SessionError, match="duplicate persona"):
        persona_contexts_from_mapping(_raw(personas=_raw()["personas"] * 2))
    with pytest.raises(SessionError, match="missing a required key"):
        persona_contexts_from_mapping({"roles": {}})


def test_db_target_from_env() -> None:
    assert DbTarget.from_env({}) == DbTarget("/tmp/pg", 5432, "opsatlas", None)
    t = DbTarget.from_env({"PGHOST": "localhost", "PGPORT": "5433", "OPSATLAS_DB": "x", "PGUSER": "u"})
    assert t == DbTarget("localhost", 5433, "x", "u")
    with pytest.raises(SessionError, match="PGPORT"):
        DbTarget.from_env({"PGPORT": "abc"})


def _conn(fake: FakeConn) -> psycopg.Connection[Any]:
    return cast("psycopg.Connection[Any]", fake)


def test_configure_sets_context_and_timeout() -> None:
    fake = FakeConn("opsatlas_support", False)
    configure_session(_conn(fake), SA, 5000)
    assert fake.calls[-1][1] == ("5000ms", "EMP-1001", "tm_sup_payments")
    assert "set_config('app.user_id'" in fake.calls[-1][0]


def test_configure_refuses_privileged_login() -> None:
    fake = FakeConn("postgres", True)
    with pytest.raises(SessionError, match="superuser or BYPASSRLS"):
        configure_session(_conn(fake), SA, 5000)
    assert len(fake.calls) == 1  # nothing set after the refusal


def test_configure_refuses_wrong_login() -> None:
    with pytest.raises(SessionError, match="expected opsatlas_support"):
        configure_session(_conn(FakeConn("opsatlas_sre", False)), SA, 5000)


@pytest.mark.parametrize("ms", [0, -1])
def test_configure_refuses_bad_timeout(ms: int) -> None:
    fake = FakeConn("opsatlas_support", False)
    with pytest.raises(SessionError, match="statement_timeout_ms"):
        configure_session(_conn(fake), SA, ms)
    assert fake.calls == []


def test_persona_session_unknown_persona() -> None:
    with pytest.raises(SessionError, match="unknown persona"), persona_session("nobody", roles_path=ROLES):
        pass  # pragma: no cover
