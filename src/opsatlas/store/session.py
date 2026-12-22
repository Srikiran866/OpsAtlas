"""Persona database sessions (T-016).

A persona session connects as the persona's role login (roles.yaml ``roles.<role>.db_login_role``),
sets ``app.user_id`` (employee_id) and ``app.team_id`` for the whole session, and sets a
``statement_timeout`` from config/thresholds.yaml (``store.statement_timeout_ms``). It refuses
any login that is, or is a member of, a superuser or BYPASSRLS role, because RLS would not apply.

Connection target: ``PGHOST`` (default ``/tmp/pg``), ``PGPORT`` (default 5432), ``OPSATLAS_DB``
(default ``opsatlas``). Passwords, when needed (Docker), come from libpq (PGPASSFILE), never code.
"""

from __future__ import annotations

import os
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import psycopg
import yaml

from opsatlas.config import DEFAULT_THRESHOLDS_PATH, load_store_config
from opsatlas.ingest.acl import DEFAULT_ROLES_PATH

DEFAULT_HOST = "/tmp/pg"
DEFAULT_PORT = 5432
DEFAULT_DB = "opsatlas"
APPLICATION_NAME = "opsatlas-persona"


class SessionError(RuntimeError):
    """Raised when a persona session cannot be opened safely."""


@dataclass(frozen=True)
class DbTarget:
    host: str
    port: int
    dbname: str
    env_user: str | None = None

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> DbTarget:
        e = os.environ if env is None else env
        port_raw = e.get("PGPORT", str(DEFAULT_PORT))
        try:
            port = int(port_raw)
        except ValueError as exc:
            raise SessionError(f"PGPORT must be an integer, got {port_raw!r}") from exc
        return cls(
            host=e.get("PGHOST", DEFAULT_HOST),
            port=port,
            dbname=e.get("OPSATLAS_DB", DEFAULT_DB),
            env_user=e.get("PGUSER"),
        )


@dataclass(frozen=True)
class PersonaContext:
    persona_id: str
    employee_id: str
    role: str
    team_id: str
    login_role: str


def persona_contexts_from_mapping(raw: Mapping[str, Any]) -> dict[str, PersonaContext]:
    """Persona id -> context, from the parsed roles.yaml mapping."""
    try:
        roles: Mapping[str, Any] = raw["roles"]
        personas = raw["personas"]
        out: dict[str, PersonaContext] = {}
        for p in personas:
            role = str(p["role"])
            if role not in roles:
                raise SessionError(f"persona {p['persona_id']} has unknown role {role}")
            login = roles[role].get("db_login_role")
            if not isinstance(login, str) or not login:
                raise SessionError(f"role {role} has no db_login_role")
            ctx = PersonaContext(str(p["persona_id"]), str(p["employee_id"]), role, str(p["team_id"]), login)
            if ctx.persona_id in out:
                raise SessionError(f"duplicate persona {ctx.persona_id}")
            out[ctx.persona_id] = ctx
    except (KeyError, TypeError, AttributeError) as exc:
        raise SessionError(f"roles file is missing a required key: {exc}") from exc
    return out


def load_persona_contexts(path: Path = DEFAULT_ROLES_PATH) -> dict[str, PersonaContext]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, Mapping):
        raise SessionError(f"{path} is not a mapping")
    return persona_contexts_from_mapping(raw)


_PRIVILEGE_CHECK = """
SELECT current_user,
       EXISTS (SELECT 1 FROM pg_roles r
               WHERE (r.rolsuper OR r.rolbypassrls) AND pg_has_role(current_user, r.oid, 'MEMBER'))
"""


def configure_session(conn: psycopg.Connection[Any], persona: PersonaContext, statement_timeout_ms: int) -> None:
    """Verify the login and set the persona context on an autocommit connection."""
    if statement_timeout_ms <= 0:
        raise SessionError(f"statement_timeout_ms must be > 0, got {statement_timeout_ms}")
    row = conn.execute(_PRIVILEGE_CHECK).fetchone()
    if row is None:  # pragma: no cover - SELECT without FROM always returns a row
        raise SessionError("privilege check returned no row")
    user, privileged = str(row[0]), bool(row[1])
    if privileged:
        raise SessionError(f"refusing persona session as {user}: superuser or BYPASSRLS (RLS would not apply)")
    if user != persona.login_role:
        raise SessionError(f"connected as {user}, expected {persona.login_role}")
    conn.execute(
        "SELECT set_config('statement_timeout', %s, false), "
        "set_config('app.user_id', %s, false), set_config('app.team_id', %s, false)",
        (f"{statement_timeout_ms}ms", persona.employee_id, persona.team_id),
    )


def open_persona_session(
    persona: PersonaContext, *, target: DbTarget, statement_timeout_ms: int
) -> psycopg.Connection[Any]:
    """Open a connection as ``persona``. The caller closes it (or use ``persona_session``)."""
    conn = psycopg.connect(
        host=target.host,
        port=target.port,
        dbname=target.dbname,
        user=persona.login_role,
        application_name=APPLICATION_NAME,
        autocommit=True,
    )
    try:
        configure_session(conn, persona, statement_timeout_ms)
        conn.autocommit = False
    except BaseException:
        conn.close()
        raise
    return conn


@contextmanager
def persona_session(
    persona_id: str,
    *,
    roles_path: Path = DEFAULT_ROLES_PATH,
    thresholds_path: Path = DEFAULT_THRESHOLDS_PATH,
    target: DbTarget | None = None,
) -> Iterator[psycopg.Connection[Any]]:
    """Context manager: persona connection with timeout from config; closed on exit."""
    contexts = load_persona_contexts(roles_path)
    if persona_id not in contexts:
        raise SessionError(f"unknown persona {persona_id!r}")
    cfg = load_store_config(thresholds_path)
    conn = open_persona_session(
        contexts[persona_id], target=target or DbTarget.from_env(), statement_timeout_ms=cfg.statement_timeout_ms
    )
    try:
        yield conn
    finally:
        conn.close()
