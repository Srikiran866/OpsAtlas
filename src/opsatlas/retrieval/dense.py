"""Dense (vector-only) retriever over docs.chunks: Step 2 system A (T-017 bake-off, T-018).

Implements ``eval/retriever_protocol.Retriever`` structurally (``name`` + ``retrieve``), so the
harness can run it directly::

    python -m eval.run --system opsatlas.retrieval.dense:bge_small_en_v15 --datasets docs,cross,adversarial

Access control is enforced by the database, never by the prompt, twice:
1. the ACL pre-filter in the SQL WHERE (roles.yaml ``documents.rules``): the persona's role is in
   ``allowed_roles``, and a support agent sees tickets only of their own team;
2. row-level security on docs.chunks, because the query runs through
   ``opsatlas.store.session`` as the persona's login role with app.user_id / app.team_id set.
Each query runs in its own transaction with ``SET LOCAL hnsw.ef_search`` from
``store.hnsw_ef_search`` (pgvector 0.6 filters after the index scan; ADR 0002).

Ordering (T-019 review F4): rows are ordered by cosine distance; exact ties (duplicate texts, e.g.
near_duplicate_version docs) are broken by chunk_id. The exact-scan SQL (``DENSE_EXACT_SQL``) puts
chunk_id in the ORDER BY, so membership at the LIMIT boundary is deterministic too; the HNSW SQL
cannot (a second sort key stops pgvector from using the index), so ``dense_leg`` re-sorts its rows
by (distance, chunk_id) in Python, which fixes the order but not which of several rows tied exactly
at the k-th distance is returned.

Index or exact scan (T-019 review F3): the planner, not this module, picks HNSW vs a sequential scan
+ sort. On the 841-chunk store EXPLAIN in a persona session (sa_pay_01, 386 visible chunks) shows
the HNSW index for LIMIT 10/20/30 and Seq Scan + Sort at LIMIT 50, the hybrid's dense depth. So the
hybrid dense leg is an exact scan today; its latency grows linearly with the corpus, and on a larger
corpus the planner will switch to HNSW (ADR 0004 addendum).

Short-result fallback (ADR 0003): pgvector 0.6 applies the WHERE/RLS filter AFTER the HNSW scan,
so on clustered real embeddings a query can get fewer than k rows although the persona can see
more. How often depends on the HNSW graph left by the reload history, not only the model (one
bge run had 4 short queries at ef_search 100; the tester's 4 later runs had 0 of 205 for every
model, eval/reports/step2-hnsw-real-*.json). When it happens the same query is re-run in the same
transaction as an exact scan (``SET LOCAL enable_indexscan = off``), which returns min(k, visible)
rows with recall 1.0 at ~2 ms on this corpus. ``fallbacks`` counts how often it fired. If the exact
scan is short as well, the model coverage is re-checked, so a store reloaded with another model
mid-run raises RetrievalError instead of silently returning nothing (T-017 review F1).

Query vectors are computed live (no cache) so the harness latency is the real query cost.
Only rows whose ``embedding_model`` equals this retriever's model are searched; on the first
query per persona the retriever checks that every visible chunk carries that model (ADR 0003).
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Any

import psycopg

from opsatlas.config import DEFAULT_THRESHOLDS_PATH, load_embed_config, load_max_query_chars, load_store_config
from opsatlas.embed.base import Embedder, to_pgvector
from opsatlas.ingest.acl import DEFAULT_ROLES_PATH
from opsatlas.retrieval.common import (
    ACL_WHERE,
    SUPPORT_ROLE,
    Connector,
    PersonaConnections,
    RetrievalError,
    RetrievedChunk,
    acl_params,
    cap_query,
    to_chunks,
)
from opsatlas.store.session import DbTarget, PersonaContext, load_persona_contexts, open_persona_session

__all__ = [
    "COVERAGE_SQL",
    "DENSE_EXACT_SQL",
    "DENSE_SQL",
    "SUPPORT_ROLE",
    "Connector",
    "DenseRetriever",
    "RetrievalError",
    "RetrievedChunk",
    "acl_params",
    "check_coverage",
    "dense_leg",
    "make_dense",
    "tie_break",
]

DENSE_SQL = f"""
SELECT chunk_id, doc_id, section, 1 - (embedding <=> %(q)s::vector) AS score
FROM docs.chunks
WHERE embedding_model = %(model)s
  AND {ACL_WHERE}
ORDER BY embedding <=> %(q)s::vector
LIMIT %(k)s
"""

# Exact-scan variant (fallback, run with enable_indexscan off): chunk_id breaks distance ties in SQL.
DENSE_EXACT_SQL = DENSE_SQL.replace("::vector\nLIMIT", "::vector, chunk_id\nLIMIT")

COVERAGE_SQL = """
SELECT count(*) FILTER (WHERE embedding_model = %s), count(*) FROM docs.chunks
"""


def check_coverage(conn: psycopg.Connection[Any], model_key: str, persona: PersonaContext) -> None:
    """Fail closed unless every chunk visible to the persona is embedded with ``model_key``.

    Runs in the caller's transaction if one is open, else in its own.
    """
    with conn.transaction():
        row = conn.execute(COVERAGE_SQL, (model_key,)).fetchone()
    matching, visible = (int(row[0]), int(row[1])) if row else (0, 0)
    if visible == 0 or matching != visible:
        raise RetrievalError(
            f"{matching} of {visible} chunks visible to {persona.persona_id} are embedded with "
            f"{model_key}; run: python -m opsatlas.embed.load --model {model_key}"
        )


def dense_leg(
    conn: psycopg.Connection[Any],
    params: Mapping[str, Any],
    *,
    k: int,
    ef_search: int,
    model_key: str,
    persona: PersonaContext,
) -> tuple[list[tuple[Any, ...]], bool]:
    """Top-k dense rows inside the caller's open transaction; returns (rows, fell_back).

    HNSW first (``SET LOCAL hnsw.ef_search``); if it comes back short, an exact scan
    (``SET LOCAL enable_indexscan = off``). If the exact scan is short too, the persona either sees
    fewer than k chunks (fine) or the store was reloaded with another model while this retriever was
    alive (T-017 review F1): the coverage check tells them apart and raises in the second case.
    """
    p = {**params, "k": k, "model": model_key}
    conn.execute("SELECT set_config('hnsw.ef_search', %s, true)", (str(ef_search),))
    rows = conn.execute(DENSE_SQL, p).fetchall()
    if len(rows) >= k:
        return tie_break(rows), False
    conn.execute("SELECT set_config('enable_indexscan', 'off', true)")
    rows = conn.execute(DENSE_EXACT_SQL, p).fetchall()
    if len(rows) < k:
        check_coverage(conn, model_key, persona)
    return tie_break(rows), True


def tie_break(rows: list[tuple[Any, ...]]) -> list[tuple[Any, ...]]:
    """(chunk_id, doc_id, section, score) rows sorted by score desc, then chunk_id (T-019 review F4).

    The SQL already orders by distance, so this only reorders rows whose scores are exactly equal.
    """
    return sorted(rows, key=lambda r: (-float(r[3]), str(r[0])))


class DenseRetriever:
    """Top-k cosine search for one embedding model; one persona connection reused per persona."""

    def __init__(
        self,
        embedder: Embedder,
        *,
        personas: Mapping[str, PersonaContext],
        connect: Connector,
        ef_search: int,
        max_query_chars: int | None = None,
    ) -> None:
        if ef_search <= 0:
            raise RetrievalError(f"ef_search must be > 0, got {ef_search}")
        self.embedder = embedder
        self.model_key = embedder.spec.key
        self.name = f"dense-{self.model_key}"
        self.ef_search = ef_search
        self._pool = PersonaConnections(personas, connect, lambda conn, p: check_coverage(conn, self.model_key, p))
        self.max_query_chars = max_query_chars
        self.queries = 0
        self.fallbacks = 0
        self.truncated_queries = 0

    @property
    def conns(self) -> Mapping[str, psycopg.Connection[Any]]:
        """Open persona sessions by persona id, read-only (tests inspect session state through it)."""
        return self._pool.conns

    @property
    def _conns(self) -> Mapping[str, psycopg.Connection[Any]]:
        """Deprecated alias of ``conns``; remove once tests/integration/test_dense_retriever_security.py uses it."""
        return self.conns

    def retrieve(self, query: str, persona: str, k: int) -> list[RetrievedChunk]:
        if not 1 <= k <= self.ef_search:
            raise RetrievalError(f"k must be in 1..ef_search ({self.ef_search}), got {k}")
        ctx = self._pool.persona(persona)
        if not query.strip():
            return []
        query, cut = cap_query(query, self.max_query_chars)
        self.truncated_queries += cut
        self.queries += 1
        (qvec,) = self.embedder.embed_queries([query])
        conn = self._pool.get(ctx)
        params: dict[str, Any] = {"q": to_pgvector(qvec), **acl_params(ctx)}
        try:
            with conn.transaction():
                rows, fell_back = dense_leg(
                    conn, params, k=k, ef_search=self.ef_search, model_key=self.model_key, persona=ctx
                )
        except (psycopg.Error, RetrievalError):
            self._pool.drop(ctx)
            raise
        self.fallbacks += fell_back
        return to_chunks(rows)

    def close(self) -> None:
        self._pool.close()


def make_dense(
    model_key: str,
    *,
    thresholds_path: Path = DEFAULT_THRESHOLDS_PATH,
    roles_path: Path = DEFAULT_ROLES_PATH,
    target: DbTarget | None = None,
) -> DenseRetriever:
    """Dense retriever for a registry model, wired to the live store and fastembed."""
    from opsatlas.embed.fastembed_impl import FastEmbedder
    from opsatlas.embed.registry import get_spec

    spec = get_spec(model_key)
    cfg = load_store_config(thresholds_path)
    if spec.dim != cfg.embedding_dim:
        raise RetrievalError(f"{spec.key} dim {spec.dim} != store.embedding_dim {cfg.embedding_dim}")
    db = target or DbTarget.from_env()

    def connect(p: PersonaContext) -> psycopg.Connection[Any]:
        return open_persona_session(p, target=db, statement_timeout_ms=cfg.statement_timeout_ms)

    embedder = FastEmbedder(spec, batch_size=load_embed_config(thresholds_path).batch_size)
    return DenseRetriever(
        embedder,
        personas=load_persona_contexts(roles_path),
        connect=connect,
        ef_search=cfg.hnsw_ef_search,
        max_query_chars=load_max_query_chars(thresholds_path),
    )


def bge_small_en_v15() -> DenseRetriever:
    return make_dense("bge-small-en-v1.5")


def all_minilm_l6_v2() -> DenseRetriever:
    return make_dense("all-minilm-l6-v2")


def arctic_embed_s() -> DenseRetriever:
    return make_dense("arctic-embed-s")
