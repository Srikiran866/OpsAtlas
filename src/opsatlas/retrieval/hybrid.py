"""Hybrid retriever: keyword (FTS) + dense legs merged with reciprocal rank fusion (T-019, ADR 0004).

    python -m eval.run --system opsatlas.retrieval.hybrid:arctic_hybrid --datasets docs,cross,adversarial

Per query, on the persona's login session (RLS) and inside ONE transaction:
1. keyword leg (``keyword.keyword_leg``): top ``retrieval.keyword_candidates`` by code hits, ts_rank_cd;
2. dense leg (``dense.dense_leg``): top ``retrieval.dense_candidates`` by cosine, HNSW with the
   exact-scan fallback. It runs second because its fallback does ``SET LOCAL enable_indexscan = off``
   for the rest of the transaction.
Both legs carry the same ``common.ACL_WHERE`` pre-filter with the persona's role/team from
roles.yaml, so fusion only ever sees chunks the persona may read.

RRF (Cormack et al. 2009): score(c) = sum over legs containing c of 1 / (rrf_k + rank), rank 1-based.
Scores are compared as exact fractions, so equal sums are equal (no float-order effects). Ties are
broken by the best single-leg rank, then chunk_id: deterministic for a given pair of legs.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path
from typing import Any

import psycopg

from opsatlas.config import DEFAULT_THRESHOLDS_PATH, load_embed_config, load_retrieval_config, load_store_config
from opsatlas.embed.base import Embedder, to_pgvector
from opsatlas.ingest.acl import DEFAULT_ROLES_PATH
from opsatlas.retrieval.common import (
    Connector,
    PersonaConnections,
    RetrievalError,
    RetrievedChunk,
    acl_params,
    to_chunks,
)
from opsatlas.retrieval.dense import check_coverage, dense_leg
from opsatlas.retrieval.keyword import MatchMode, keyword_leg
from opsatlas.store.session import DbTarget, PersonaContext, load_persona_contexts, open_persona_session


@dataclass(frozen=True)
class _Fused:
    chunk: RetrievedChunk
    score: Fraction
    best_rank: int


def rrf_fuse(legs: Sequence[Sequence[RetrievedChunk]], rrf_k: int, top: int) -> list[RetrievedChunk]:
    """Reciprocal rank fusion of ranked lists (best first); returns the ``top`` fused chunks.

    A chunk listed twice in one leg counts once, at its first (best) rank. The returned score is
    the RRF sum as a float; order is by exact RRF sum desc, best single-leg rank asc, chunk_id asc.
    """
    if rrf_k < 1:
        raise RetrievalError(f"rrf_k must be >= 1, got {rrf_k}")
    if top < 0:
        raise RetrievalError(f"top must be >= 0, got {top}")
    acc: dict[str, _Fused] = {}
    for leg in legs:
        seen: set[str] = set()
        for rank, chunk in enumerate(leg, start=1):
            if chunk.chunk_id in seen:
                continue
            seen.add(chunk.chunk_id)
            add = Fraction(1, rrf_k + rank)
            prev = acc.get(chunk.chunk_id)
            if prev is None:
                acc[chunk.chunk_id] = _Fused(chunk, add, rank)
            else:
                acc[chunk.chunk_id] = _Fused(prev.chunk, prev.score + add, min(prev.best_rank, rank))
    ordered = sorted(acc.values(), key=lambda f: (-f.score, f.best_rank, f.chunk.chunk_id))
    return [RetrievedChunk(f.chunk.chunk_id, f.chunk.doc_id, f.chunk.section, float(f.score)) for f in ordered[:top]]


class HybridRetriever:
    """Keyword + dense, RRF-fused; one persona connection reused per persona."""

    def __init__(
        self,
        embedder: Embedder,
        *,
        personas: Mapping[str, PersonaContext],
        connect: Connector,
        ef_search: int,
        rrf_k: int,
        dense_candidates: int,
        keyword_candidates: int,
        match: MatchMode = "any",
    ) -> None:
        if ef_search <= 0:
            raise RetrievalError(f"ef_search must be > 0, got {ef_search}")
        if not 1 <= dense_candidates <= ef_search:
            raise RetrievalError(f"dense_candidates must be in 1..ef_search ({ef_search}), got {dense_candidates}")
        if keyword_candidates < 1:
            raise RetrievalError(f"keyword_candidates must be >= 1, got {keyword_candidates}")
        if rrf_k < 1:
            raise RetrievalError(f"rrf_k must be >= 1, got {rrf_k}")
        self.embedder = embedder
        self.model_key = embedder.spec.key
        self.name = f"hybrid-{self.model_key}"
        self.ef_search = ef_search
        self.rrf_k = rrf_k
        self.dense_candidates = dense_candidates
        self.keyword_candidates = keyword_candidates
        self.match: MatchMode = match
        self._pool = PersonaConnections(personas, connect, lambda conn, p: check_coverage(conn, self.model_key, p))
        self.queries = 0
        self.fallbacks = 0

    def retrieve(self, query: str, persona: str, k: int) -> list[RetrievedChunk]:
        if not 1 <= k <= self.ef_search:
            raise RetrievalError(f"k must be in 1..ef_search ({self.ef_search}), got {k}")
        ctx = self._pool.persona(persona)
        if not query.strip():
            return []
        self.queries += 1
        (qvec,) = self.embedder.embed_queries([query])
        conn = self._pool.get(ctx)
        params: dict[str, Any] = {"q": to_pgvector(qvec), **acl_params(ctx)}
        try:
            with conn.transaction():
                kw_rows = keyword_leg(conn, query, ctx, k=max(k, self.keyword_candidates), match=self.match)
                dense_rows, fell_back = dense_leg(
                    conn,
                    params,
                    k=max(k, self.dense_candidates),
                    ef_search=self.ef_search,
                    model_key=self.model_key,
                    persona=ctx,
                )
        except (psycopg.Error, RetrievalError):
            self._pool.drop(ctx)
            raise
        self.fallbacks += fell_back
        return rrf_fuse([to_chunks(dense_rows), to_chunks(kw_rows)], self.rrf_k, k)

    def close(self) -> None:
        self._pool.close()


def make_hybrid(
    model_key: str,
    *,
    thresholds_path: Path = DEFAULT_THRESHOLDS_PATH,
    roles_path: Path = DEFAULT_ROLES_PATH,
    target: DbTarget | None = None,
) -> HybridRetriever:
    """Hybrid retriever for a registry model, wired to the live store and fastembed."""
    from opsatlas.embed.fastembed_impl import FastEmbedder
    from opsatlas.embed.registry import get_spec

    spec = get_spec(model_key)
    store = load_store_config(thresholds_path)
    rcfg = load_retrieval_config(thresholds_path)
    if spec.dim != store.embedding_dim:
        raise RetrievalError(f"{spec.key} dim {spec.dim} != store.embedding_dim {store.embedding_dim}")
    db = target or DbTarget.from_env()

    def connect(p: PersonaContext) -> psycopg.Connection[Any]:
        return open_persona_session(p, target=db, statement_timeout_ms=store.statement_timeout_ms)

    embedder = FastEmbedder(spec, batch_size=load_embed_config(thresholds_path).batch_size)
    return HybridRetriever(
        embedder,
        personas=load_persona_contexts(roles_path),
        connect=connect,
        ef_search=store.hnsw_ef_search,
        rrf_k=rcfg.rrf_k,
        dense_candidates=rcfg.dense_candidates,
        keyword_candidates=rcfg.keyword_candidates,
    )


def arctic_hybrid() -> HybridRetriever:
    return make_hybrid("arctic-embed-s")


def all_minilm_hybrid() -> HybridRetriever:
    return make_hybrid("all-minilm-l6-v2")


def bge_small_hybrid() -> HybridRetriever:
    return make_hybrid("bge-small-en-v1.5")
