"""Types and the per-persona connection cache shared by every retriever (T-017, T-019).

Access control lives in the database (CLAUDE.md): every retriever runs its SQL on a persona login
session (``opsatlas.store.session``, RLS applies) and puts the roles.yaml ACL in the WHERE clause
with parameters from ``acl_params(persona)``, never from the query text.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

import psycopg

from opsatlas.store.session import PersonaContext

SUPPORT_ROLE = "support_agent"

# The roles.yaml documents.rules pre-filter, shared verbatim by every leg (dense, keyword) so the
# legs cannot drift apart. Parameters: %(role)s, %(team)s from acl_params().
ACL_WHERE = (
    "allowed_roles @> ARRAY[%(role)s]::text[]\n"
    "  AND (%(role)s <> 'support_agent' OR doc_type <> 'ticket' OR owner_team = %(team)s)"
)


class RetrievalError(RuntimeError):
    """Raised for an unknown persona, a bad k, or a store not loaded with this retriever's model."""


@dataclass(frozen=True)
class RetrievedChunk:
    """Same fields as eval.retriever_protocol.RetrievedChunk (the harness reads them by name)."""

    chunk_id: str
    doc_id: str
    section: str
    score: float


Connector = Callable[[PersonaContext], "psycopg.Connection[Any]"]
ConnCheck = Callable[["psycopg.Connection[Any]", PersonaContext], None]


def acl_params(persona: PersonaContext) -> dict[str, str]:
    """Pre-filter parameters for ACL_WHERE (role and team come from roles.yaml, never the query)."""
    return {"role": persona.role, "team": persona.team_id}


class PersonaConnections:
    """One open persona session per persona id, opened lazily and checked once on open.

    ``check`` runs on a fresh connection (e.g. the dense model-coverage check); if it raises, the
    connection is closed and the error propagates. ``drop`` closes a connection after a DB error so
    the next query reconnects.
    """

    def __init__(
        self, personas: Mapping[str, PersonaContext], connect: Connector, check: ConnCheck | None = None
    ) -> None:
        self._personas = dict(personas)
        self._connect = connect
        self._check = check
        self._conns: dict[str, psycopg.Connection[Any]] = {}

    @property
    def conns(self) -> Mapping[str, psycopg.Connection[Any]]:
        """Open connections by persona id (read-only view; tests inspect session state through it)."""
        return MappingProxyType(self._conns)

    def persona(self, persona_id: str) -> PersonaContext:
        ctx = self._personas.get(persona_id)
        if ctx is None:
            raise RetrievalError(f"unknown persona {persona_id!r}")
        return ctx

    def get(self, persona: PersonaContext) -> psycopg.Connection[Any]:
        conn = self._conns.get(persona.persona_id)
        if conn is not None and not conn.closed:
            return conn
        conn = self._connect(persona)
        try:
            if self._check is not None:
                self._check(conn, persona)
        except BaseException:
            conn.close()
            raise
        self._conns[persona.persona_id] = conn
        return conn

    def drop(self, persona: PersonaContext) -> None:
        conn = self._conns.pop(persona.persona_id, None)
        if conn is not None:
            conn.close()

    def close(self) -> None:
        for conn in self._conns.values():
            conn.close()
        self._conns.clear()


def cap_query(query: str, max_chars: int | None) -> tuple[str, bool]:
    """``query`` cut to ``max_chars`` characters (None = no cap); returns (text, was_truncated).

    T-019 review F6: retrievers bound the work one query can cause (``retrieval.max_query_chars``).
    Truncation, not rejection: the user-facing API layer (Step 3) is where an error message belongs.
    """
    if max_chars is None or len(query) <= max_chars:
        return query, False
    if max_chars < 1:
        raise RetrievalError(f"max_query_chars must be >= 1, got {max_chars}")
    return query[:max_chars], True


def to_chunks(rows: list[tuple[Any, ...]]) -> list[RetrievedChunk]:
    """(chunk_id, doc_id, section, score) rows -> RetrievedChunk list, order kept."""
    return [RetrievedChunk(str(r[0]), str(r[1]), str(r[2]), float(r[3])) for r in rows]
