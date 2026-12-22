"""Retrieval version C: hybrid (RRF) + a CPU cross-encoder that re-orders the top N (T-020, ADR 0005).

    OPSATLAS_RERANK_N=30 python -m eval.run --system opsatlas.retrieval.rerank:arctic_hybrid_msmarco \\
        --datasets docs,cross,adversarial

Per query:
1. the hybrid retriever (``opsatlas.retrieval.hybrid``) returns the top ``max(N, k)`` fused chunks
   with their text, all read on the persona's login session (RLS) in one transaction with the
   roles.yaml ACL pre-filter in SQL;
2. a cross-encoder scores (query, chunk text) for the first N and sorts them by that score; chunks
   below N (only when k > N) keep their hybrid order after them;
3. the first k are returned.

The reranker only re-orders what the hybrid retriever returned: it cannot add a chunk, so it cannot
add a leak (``rerank_order`` is a permutation of its input; unit-tested with arbitrary scores).
Ties (equal scores, or NaN, which sorts last) keep the hybrid order, which is itself deterministic.

N comes from ``rerank.candidates`` in config/thresholds.yaml; the env var ``OPSATLAS_RERANK_N``
overrides it for eval sweeps, and the factory argument ``candidates`` overrides both.

Models (fastembed 0.10.0 ``TextCrossEncoder``, ONNX on CPU, files under ``build/models/fastembed``)
are pinned by Hugging Face snapshot: loading a different snapshot raises ``RetrievalError``.
"""

from __future__ import annotations

import math
import os
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Any, Final, Protocol

from opsatlas.config import DEFAULT_THRESHOLDS_PATH, ConfigError, load_max_query_chars, load_rerank_config
from opsatlas.config import RerankConfig as _RerankConfig
from opsatlas.embed.fastembed_impl import DEFAULT_MODEL_DIR
from opsatlas.ingest.acl import DEFAULT_ROLES_PATH
from opsatlas.retrieval.common import RetrievalError, RetrievedChunk, cap_query
from opsatlas.retrieval.hybrid import make_hybrid
from opsatlas.store.session import DbTarget

N_ENV: Final = "OPSATLAS_RERANK_N"


@dataclass(frozen=True)
class RerankerSpec:
    """A pinned cross-encoder. ``size_mb`` = snapshot size on disk (symlinks resolved), measured."""

    key: str
    name: str
    revision: str
    max_tokens: int
    size_mb: int
    license: str


_SPECS = (
    RerankerSpec(
        key="msmarco-minilm-l6",
        name="Xenova/ms-marco-MiniLM-L-6-v2",
        revision="a09144355adeed5f58c8ed011d209bf8ee5a1fec",
        max_tokens=512,
        size_mb=88,
        license="apache-2.0",
    ),
    RerankerSpec(
        key="bge-reranker-base",
        name="BAAI/bge-reranker-base",
        revision="2cfc18c9415c912f9d8155881c133215df768a70",
        max_tokens=512,
        size_mb=1100,
        license="mit",
    ),
)

RERANKERS: Final = MappingProxyType({s.key: s for s in _SPECS})


def get_reranker_spec(key: str) -> RerankerSpec:
    try:
        return RERANKERS[key]
    except KeyError:
        raise RetrievalError(f"unknown reranker {key!r}; known: {sorted(RERANKERS)}") from None


class CrossEncoder(Protocol):
    """Scores (query, text) pairs; higher = more relevant. One score per text, same order."""

    key: str

    def score(self, query: str, texts: Sequence[str]) -> list[float]: ...


class CandidateSource(Protocol):
    """What the reranker needs from the first stage (``HybridRetriever`` implements it)."""

    name: str
    ef_search: int

    def retrieve_with_text(self, query: str, persona: str, k: int) -> list[tuple[RetrievedChunk, str]]: ...

    def close(self) -> None: ...


class FastCrossEncoder:
    """fastembed ``TextCrossEncoder`` for a pinned spec; loads the model on construction."""

    def __init__(self, spec: RerankerSpec, *, model_dir: Path = DEFAULT_MODEL_DIR, threads: int | None = None) -> None:
        from fastembed.rerank.cross_encoder import TextCrossEncoder

        self.spec = spec
        self.key = spec.key
        self._model: Any = TextCrossEncoder(spec.name, cache_dir=str(model_dir), threads=threads)
        inner: Any = self._model.model
        self.model_path = Path(inner._model_dir)
        if self.model_path.name != spec.revision:
            raise RetrievalError(
                f"{spec.key}: loaded snapshot {self.model_path.name}, pinned {spec.revision} ({self.model_path})"
            )
        tok_max = int(inner.tokenizer.truncation["max_length"])
        if tok_max != spec.max_tokens:
            raise RetrievalError(f"{spec.key}: runtime truncates at {tok_max} tokens, registry says {spec.max_tokens}")

    def score(self, query: str, texts: Sequence[str]) -> list[float]:
        if not texts:
            return []
        return [float(s) for s in self._model.rerank(query, list(texts), batch_size=len(texts))]


def rerank_order(candidates: Sequence[RetrievedChunk], scores: Sequence[float]) -> list[RetrievedChunk]:
    """``candidates`` sorted by ``scores`` desc; returns a permutation of ``candidates``.

    Deterministic: equal scores keep the input order; NaN sorts after every number (input order
    among NaNs). Each returned chunk carries its cross-encoder score. Length mismatch raises.
    """
    if len(scores) != len(candidates):
        raise RetrievalError(f"reranker returned {len(scores)} scores for {len(candidates)} candidates")

    def key(i: int) -> tuple[bool, float, int]:
        s = float(scores[i])
        nan = math.isnan(s)
        return (nan, 0.0 if nan else -s, i)

    order = sorted(range(len(candidates)), key=key)
    return [
        RetrievedChunk(candidates[i].chunk_id, candidates[i].doc_id, candidates[i].section, float(scores[i]))
        for i in order
    ]


class RerankRetriever:
    """Hybrid first stage + cross-encoder over its top ``candidates`` (N)."""

    def __init__(
        self,
        base: CandidateSource,
        encoder: CrossEncoder,
        *,
        candidates: int,
        max_query_chars: int | None = None,
    ) -> None:
        if not 1 <= candidates <= base.ef_search:
            raise RetrievalError(f"candidates must be in 1..{base.ef_search} (first-stage k limit), got {candidates}")
        self.base = base
        self.encoder = encoder
        self.candidates = candidates
        self.max_query_chars = max_query_chars
        self.name = f"{base.name}+rerank-{encoder.key}@{candidates}"
        self.reranked_queries = 0
        self.truncated_queries = 0

    @property
    def queries(self) -> int:
        return int(getattr(self.base, "queries", 0))

    @property
    def fallbacks(self) -> int:
        return int(getattr(self.base, "fallbacks", 0))

    @property
    def conns(self) -> Mapping[str, Any]:
        """The first stage's open persona sessions (read-only); the reranker opens none of its own."""
        conns: Mapping[str, Any] = getattr(self.base, "conns", {})
        return conns

    def retrieve(self, query: str, persona: str, k: int) -> list[RetrievedChunk]:
        if not 1 <= k <= self.base.ef_search:
            raise RetrievalError(f"k must be in 1..{self.base.ef_search}, got {k}")
        query, cut = cap_query(query, self.max_query_chars)
        self.truncated_queries += cut
        pool = self.base.retrieve_with_text(query, persona, max(k, self.candidates))
        head, tail = pool[: self.candidates], pool[self.candidates :]
        if not head:
            return []
        scores = self.encoder.score(query, [text for _, text in head])
        self.reranked_queries += 1
        out = rerank_order([c for c, _ in head], scores) + [c for c, _ in tail]
        return out[:k]

    def close(self) -> None:
        self.base.close()


def resolve_candidates(explicit: int | None, thresholds_path: Path = DEFAULT_THRESHOLDS_PATH) -> int:
    """N: the explicit argument, else env ``OPSATLAS_RERANK_N``, else ``rerank.candidates``."""
    if explicit is not None:
        return _checked_n(explicit, "candidates argument")
    raw = os.environ.get(N_ENV)
    if raw is not None and raw.strip():
        try:
            value = int(raw.strip())
        except ValueError:
            raise RetrievalError(f"{N_ENV} must be an integer, got {raw!r}") from None
        return _checked_n(value, N_ENV)
    return load_rerank_config(thresholds_path).candidates


def _checked_n(value: int, source: str) -> int:
    try:
        return _RerankConfig(value).candidates
    except ConfigError as exc:
        raise RetrievalError(f"{source}: {exc}") from None


def make_rerank(
    model_key: str,
    reranker_key: str,
    *,
    candidates: int | None = None,
    thresholds_path: Path = DEFAULT_THRESHOLDS_PATH,
    roles_path: Path = DEFAULT_ROLES_PATH,
    target: DbTarget | None = None,
) -> RerankRetriever:
    """Hybrid retriever for ``model_key`` + the pinned cross-encoder ``reranker_key``."""
    spec = get_reranker_spec(reranker_key)
    n = resolve_candidates(candidates, thresholds_path)
    base = make_hybrid(model_key, thresholds_path=thresholds_path, roles_path=roles_path, target=target)
    try:
        encoder = FastCrossEncoder(spec)
        return RerankRetriever(base, encoder, candidates=n, max_query_chars=load_max_query_chars(thresholds_path))
    except BaseException:
        base.close()
        raise


def arctic_hybrid_msmarco(candidates: int | None = None) -> RerankRetriever:
    return make_rerank("arctic-embed-s", "msmarco-minilm-l6", candidates=candidates)


def arctic_hybrid_bgerr(candidates: int | None = None) -> RerankRetriever:
    return make_rerank("arctic-embed-s", "bge-reranker-base", candidates=candidates)
