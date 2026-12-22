"""Keyword retriever over docs.chunks: Postgres full-text search ranked by ts_rank_cd (T-019).

The stored side is the generated column ``docs.chunks.tsv`` =
``to_tsvector('english', docs.fold_codes(text))`` with a GIN index (src/opsatlas/store/schema.sql).
The query side applies the same ``docs.fold_codes()``, so ``PAY-4090``, ``pay-4090``, ``PAY4090``
and ``4090`` all produce the single-term lexemes ``pay4090`` / ``4090`` that the chunk carries,
and ``PAY-4091`` does not match a ``PAY-4090`` chunk.

Two match modes (ADR 0004 has the measurements that pick the default):

* ``any`` (default): OR of the query's lexemes (stemmed, stop words removed, codes folded). A
  natural-language question rarely has every one of its words in one chunk, so AND starves.
  ts_rank_cd still ranks chunks that cover more query terms, closer together, higher.
* ``all``: ``docs.keyword_query(q)`` = websearch_to_tsquery (AND, phrases, ``-`` negation).

Access control is the same as the dense leg: ``common.ACL_WHERE`` in the SQL WHERE, run on the
persona's login session (RLS). Ties in ts_rank_cd are broken by chunk_id, so results are
deterministic.

    python -m eval.run --system opsatlas.retrieval.keyword:arctic_keyword --datasets docs,cross,adversarial
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any, Literal

import psycopg

from opsatlas.config import DEFAULT_THRESHOLDS_PATH, load_max_query_chars, load_store_config
from opsatlas.ingest.acl import DEFAULT_ROLES_PATH
from opsatlas.retrieval.common import (
    ACL_WHERE,
    Connector,
    PersonaConnections,
    RetrievalError,
    RetrievedChunk,
    acl_params,
    cap_query,
    to_chunks,
)
from opsatlas.store.session import DbTarget, PersonaContext, load_persona_contexts, open_persona_session

MatchMode = Literal["any", "all"]
MAX_K = 1000

# Same code pattern as docs.fold_codes() (src/opsatlas/store/schema.sql).
CODE_RE = r"\m([A-Za-z]{2,6})-([0-9]+)(?:-([0-9]+))?(?:-([0-9]+))?\M"

# Query side of the "any" mode. Codes are replaced by their joined form only ('PAY-4090' ->
# 'PAY4090', lexeme 'pay4090', which the stored tsv carries via fold_codes): the fragments 'pay' and
# '-4090' would OR-match every payment chunk (measured: 'PAY-4091', which exists nowhere, returned
# RB-003 first), and the digits-only '4090' would match other prefixes with the same number. Each
# lexeme is quoted as a tsquery literal (backslash and quote escaped) and the string is cast with
# ::tsquery, which does NOT re-normalize, so lexemes stay exactly what to_tsvector produced. No
# lexemes (empty or stop-word-only query) -> NULL -> no rows. ``codes``: distinct joined codes of
# the query, lower case (= their lexeme; only [a-z0-9], so safe to cast).
_ANY_KQ = (
    "SELECT\n"
    "  (SELECT string_agg('''' || replace(replace(lexeme, '\\', '\\\\'), '''', '''''') || '''', ' | '"
    " ORDER BY lexeme)::tsquery\n"
    "     FROM unnest(to_tsvector('english'::regconfig,"
    " regexp_replace(%(q)s, '__CODE_RE__', '\\1\\2\\3\\4', 'g')))) AS tsq,\n"
    "  (SELECT array_agg(DISTINCT lower(m[1] || m[2] || coalesce(m[3], '') || coalesce(m[4], '')))\n"
    "     FROM regexp_matches(%(q)s, '__CODE_RE__', 'g') AS m) AS codes"
)

# "all" mode: docs.keyword_query (websearch_to_tsquery AND + fold_codes), kept for ablation.
_ALL_KQ = "SELECT docs.keyword_query(%(q)s) AS tsq, NULL::text[] AS codes"

# Order: chunks containing more of the query's codes first, then ts_rank_cd, then chunk_id
# (deterministic). The returned score encodes that order: code_hits + rank / (1 + rank).
_KEYWORD_SQL = """
SELECT chunk_id, doc_id, section, code_hits + rank / (1 + rank) AS score
FROM (
  SELECT c.chunk_id, c.doc_id, c.section,
         ts_rank_cd(c.tsv, kq.tsq)::float8 AS rank,
         (SELECT count(*) FROM unnest(kq.codes) AS code WHERE c.tsv @@ code::tsquery)::float8 AS code_hits
  FROM docs.chunks AS c, (__KQ__) AS kq
  WHERE kq.tsq IS NOT NULL
    AND c.tsv @@ kq.tsq
    AND __ACL__
) AS hits
ORDER BY code_hits DESC, rank DESC, chunk_id
LIMIT %(k)s
"""


def _keyword_sql(kq: str) -> str:
    return _KEYWORD_SQL.replace("__KQ__", kq.replace("__CODE_RE__", CODE_RE)).replace("__ACL__", ACL_WHERE)


KEYWORD_SQL: dict[MatchMode, str] = {"any": _keyword_sql(_ANY_KQ), "all": _keyword_sql(_ALL_KQ)}


def keyword_leg(
    conn: psycopg.Connection[Any], query: str, persona: PersonaContext, *, k: int, match: MatchMode
) -> list[tuple[Any, ...]]:
    """Top-k (chunk_id, doc_id, section, ts_rank_cd) rows; runs in the caller's transaction."""
    params: dict[str, Any] = {"q": query, "k": k, **acl_params(persona)}
    return conn.execute(KEYWORD_SQL[match], params).fetchall()


class KeywordRetriever:
    """Full-text search only (no embeddings): ablation leg and hybrid component."""

    def __init__(
        self,
        *,
        personas: Mapping[str, PersonaContext],
        connect: Connector,
        match: MatchMode = "any",
        max_query_chars: int | None = None,
    ) -> None:
        if match not in KEYWORD_SQL:
            raise RetrievalError(f"match must be one of {sorted(KEYWORD_SQL)}, got {match!r}")
        self.match: MatchMode = match
        self.name = "keyword-fts" if match == "any" else "keyword-fts-all"
        self._pool = PersonaConnections(personas, connect)
        self.max_query_chars = max_query_chars
        self.queries = 0
        self.truncated_queries = 0

    @property
    def conns(self) -> Mapping[str, psycopg.Connection[Any]]:
        """Open persona sessions by persona id, read-only."""
        return self._pool.conns

    def retrieve(self, query: str, persona: str, k: int) -> list[RetrievedChunk]:
        if not 1 <= k <= MAX_K:
            raise RetrievalError(f"k must be in 1..{MAX_K}, got {k}")
        ctx = self._pool.persona(persona)
        if not query.strip():
            return []
        query, cut = cap_query(query, self.max_query_chars)
        self.truncated_queries += cut
        self.queries += 1
        conn = self._pool.get(ctx)
        try:
            with conn.transaction():
                rows = keyword_leg(conn, query, ctx, k=k, match=self.match)
        except psycopg.Error:
            self._pool.drop(ctx)
            raise
        return to_chunks(rows)

    def close(self) -> None:
        self._pool.close()


def make_keyword(
    match: MatchMode = "any",
    *,
    thresholds_path: Path = DEFAULT_THRESHOLDS_PATH,
    roles_path: Path = DEFAULT_ROLES_PATH,
    target: DbTarget | None = None,
) -> KeywordRetriever:
    """Keyword retriever wired to the live store (persona sessions, timeout from config)."""
    cfg = load_store_config(thresholds_path)
    db = target or DbTarget.from_env()

    def connect(p: PersonaContext) -> psycopg.Connection[Any]:
        return open_persona_session(p, target=db, statement_timeout_ms=cfg.statement_timeout_ms)

    return KeywordRetriever(
        personas=load_persona_contexts(roles_path),
        connect=connect,
        match=match,
        max_query_chars=load_max_query_chars(thresholds_path),
    )


def arctic_keyword() -> KeywordRetriever:
    """Keyword-only ablation of the arctic hybrid. FTS does not use embeddings, so this is the same
    retriever whatever model is loaded; the name only pairs it with ``hybrid:arctic_hybrid``."""
    return make_keyword("any")


def keyword_all() -> KeywordRetriever:
    """AND-match variant (websearch_to_tsquery), kept for the ADR 0004 comparison."""
    return make_keyword("all")
