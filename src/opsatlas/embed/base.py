"""Embedder interface and the per-model spec (T-017).

An ``Embedder`` turns passages (chunk texts) and queries into L2-normalised float vectors.
Query and passage sides are separate calls because models differ in the prefix (instruction)
they expect on each side; the implementation applies the prefixes from ``ModelSpec``.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

Vector = list[float]


class EmbedError(RuntimeError):
    """Raised when a model is unknown, returns the wrong shape, or a vector is unusable."""


@dataclass(frozen=True)
class ModelSpec:
    """A pinned embedding model and its input conventions.

    ``key`` is the short id used in code, the DB column ``embedding_model`` and the cache key.
    ``name`` is the exact fastembed model name. ``max_tokens`` is the length the runtime
    truncates to (tokenizer tokens incl. special tokens).
    """

    key: str
    name: str
    source: str
    dim: int
    max_tokens: int
    query_prefix: str
    passage_prefix: str
    pooling: str
    license: str

    def __post_init__(self) -> None:
        if not self.key or not self.name:
            raise EmbedError("model key and name must be non-empty")
        if self.dim <= 0:
            raise EmbedError(f"{self.key}: dim must be > 0, got {self.dim}")
        if self.max_tokens <= 0:
            raise EmbedError(f"{self.key}: max_tokens must be > 0, got {self.max_tokens}")

    def query_text(self, text: str) -> str:
        return f"{self.query_prefix}{text}"

    def passage_text(self, text: str) -> str:
        return f"{self.passage_prefix}{text}"


@runtime_checkable
class Embedder(Protocol):
    @property
    def spec(self) -> ModelSpec: ...

    def embed_passages(self, texts: Sequence[str]) -> list[Vector]:
        """One normalised vector per text (the passage prefix is applied by the embedder)."""
        ...

    def embed_queries(self, texts: Sequence[str]) -> list[Vector]:
        """One normalised vector per query (the query prefix is applied by the embedder)."""
        ...


def l2_normalise(vec: Sequence[float], *, where: str = "vector") -> Vector:
    """Unit-length copy of ``vec``; fails on NaN/inf or a zero vector (cosine is undefined)."""
    out = [float(x) for x in vec]
    if not all(math.isfinite(x) for x in out):
        raise EmbedError(f"{where}: non-finite value")
    norm = math.sqrt(sum(x * x for x in out))
    if norm == 0.0:
        raise EmbedError(f"{where}: zero vector")
    return [x / norm for x in out]


def check_vectors(vectors: Sequence[Sequence[float]], n: int, dim: int, where: str) -> list[Vector]:
    """Validate count and dim, and normalise every vector."""
    if len(vectors) != n:
        raise EmbedError(f"{where}: expected {n} vectors, got {len(vectors)}")
    out: list[Vector] = []
    for i, v in enumerate(vectors):
        if len(v) != dim:
            raise EmbedError(f"{where}[{i}]: expected dim {dim}, got {len(v)}")
        out.append(l2_normalise(v, where=f"{where}[{i}]"))
    return out


def to_pgvector(vec: Sequence[float]) -> str:
    """pgvector text literal, e.g. ``[0.1,0.2]`` (repr keeps full float precision)."""
    return "[" + ",".join(repr(float(x)) for x in vec) + "]"
