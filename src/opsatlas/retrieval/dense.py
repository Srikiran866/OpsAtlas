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

Short-result fallback (ADR 0003): pgvector 0.6 applies the WHERE/RLS filter AFTER the HNSW scan,
so on clustered real embeddings a query can get fewer than k rows although the persona can see
more (bge-small-en-v1.5, 120 golden doc items, ef_search 100: 4 queries returned 2-7 rows). When
that happens the same query is re-run in the same transaction as an exact scan
(``SET LOCAL enable_indexscan = off``), which returns min(k, visible) rows with recall 1.0 at
~2 ms on this corpus. ``fallbacks`` counts how often it fired.

Query vectors are computed live (no cache) so the harness latency is the real query cost.
Only rows whose ``embedding_model`` equals this retriever's model are searched; on the first
query per persona the retriever checks that every visible chunk carries that model (ADR 0003).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import psycopg

from opsatlas.config import DEFAULT_THRESHOLDS_PATH, load_embed_config, load_store_config
from opsatlas.embed.base import Embedder, to_pgvector
from opsatlas.ingest.acl import DEFAULT_ROLES_PATH
from opsatlas.store.session import DbTarget, PersonaContext, load_persona_contexts, open_persona_session

SUPPORT_ROLE = "support_agent"


class RetrievalError(RuntimeError):
    """Raised for an unknown persona, a bad k, or a store not loaded with this retriever's model."""


@dataclass(frozen=True)
class RetrievedChunk:
    """Same fields as eval.retriever_protocol.RetrievedChunk (the harness reads them by name)."""

    chunk_id: str
    doc_id: str
    section: str
    score: float


DENSE_SQL = """
SELECT chunk_id, doc_id, section, 1 - (embedding <=> %(q)s::vector) AS score
FROM docs.chunks
WHERE embedding_model = %(model)s
  AND allowed_roles @> ARRAY[%(role)s]::text[]
  AND (%(role)s <> 'support_agent' OR doc_type <> 'ticket' OR owner_team = %(team)s)
ORDER BY embedding <=> %(q)s::vector
LIMIT %(k)s
"""

COVERAGE_SQL = """
SELECT count(*) FILTER (WHERE embedding_model = %s), count(*) FROM docs.chunks
"""

Connector = Callable[[PersonaContext], "psycopg.Connection[Any]"]


def acl_params(persona: PersonaContext) -> dict[str, str]:
    """Pre-filter parameters for DENSE_SQL (role and team come from roles.yaml, never the query)."""
    return {"role": persona.role, "team": persona.team_id}


class DenseRetriever:
    """Top-k cosine search for one embedding model; one persona connection reused per persona."""

    def __init__(
        self,
        embedder: Embedder,
        *,
        personas: Mapping[str, PersonaContext],
        connect: Connector,
        ef_search: int,
    ) -> None:
        if ef_search <= 0:
            raise RetrievalError(f"ef_search must be > 0, got {ef_search}")
        self.embedder = embedder
        self.model_key = embedder.spec.key
        self.name = f"dense-{self.model_key}"
        self.ef_search = ef_search
        self._personas = dict(personas)
        self._connect = connect
        self._conns: dict[str, psycopg.Connection[Any]] = {}
        self.queries = 0
        self.fallbacks = 0

    def _conn(self, persona: PersonaContext) -> psycopg.Connection[Any]:
        conn = self._conns.get(persona.persona_id)
        if conn is not None and not conn.closed:
            return conn
        conn = self._connect(persona)
        try:
            with conn.transaction():
                row = conn.execute(COVERAGE_SQL, (self.model_key,)).fetchone()
            matching, visible = (int(row[0]), int(row[1])) if row else (0, 0)
            if visible == 0 or matching != visible:
                raise RetrievalError(
                    f"{matching} of {visible} chunks visible to {persona.persona_id} are embedded with "
                    f"{self.model_key}; run: python -m opsatlas.embed.load --model {self.model_key}"
                )
        except BaseException:
            conn.close()
            raise
        self._conns[persona.persona_id] = conn
        return conn

    def retrieve(self, query: str, persona: str, k: int) -> list[RetrievedChunk]:
        if not 1 <= k <= self.ef_search:
            raise RetrievalError(f"k must be in 1..ef_search ({self.ef_search}), got {k}")
        ctx = self._personas.get(persona)
        if ctx is None:
            raise RetrievalError(f"unknown persona {persona!r}")
        if not query.strip():
            return []
        self.queries += 1
        (qvec,) = self.embedder.embed_queries([query])
        conn = self._conn(ctx)
        params: dict[str, Any] = {"q": to_pgvector(qvec), "model": self.model_key, "k": k, **acl_params(ctx)}
        try:
            with conn.transaction():
                conn.execute("SELECT set_config('hnsw.ef_search', %s, true)", (str(self.ef_search),))
                rows = conn.execute(DENSE_SQL, params).fetchall()
                if len(rows) < k:
                    self.fallbacks += 1
                    conn.execute("SELECT set_config('enable_indexscan', 'off', true)")
                    rows = conn.execute(DENSE_SQL, params).fetchall()
        except psycopg.Error:
            self._conns.pop(ctx.persona_id, None)
            conn.close()
            raise
        return [RetrievedChunk(str(r[0]), str(r[1]), str(r[2]), float(r[3])) for r in rows]

    def close(self) -> None:
        for conn in self._conns.values():
            conn.close()
        self._conns.clear()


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
        embedder, personas=load_persona_contexts(roles_path), connect=connect, ef_search=cfg.hnsw_ef_search
    )


def bge_small_en_v15() -> DenseRetriever:
    return make_dense("bge-small-en-v1.5")


def all_minilm_l6_v2() -> DenseRetriever:
    return make_dense("all-minilm-l6-v2")


def arctic_embed_s() -> DenseRetriever:
    return make_dense("arctic-embed-s")
