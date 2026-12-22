"""Deterministic fake embedder for unit tests (no model, no network)."""

from __future__ import annotations

import hashlib
from collections.abc import Sequence

from opsatlas.embed.base import ModelSpec, Vector, l2_normalise

FAKE_SPEC = ModelSpec(
    key="fake-4",
    name="fake/fake-4",
    source="none",
    dim=4,
    max_tokens=8,
    query_prefix="query: ",
    passage_prefix="passage: ",
    pooling="mean",
    license="none",
)


def fake_vector(text: str, dim: int = 4) -> Vector:
    h = b""
    while len(h) < dim:
        h += hashlib.sha256(f"{len(h)}|{text}".encode()).digest()
    return l2_normalise([h[i] - 127.5 for i in range(dim)])


class FakeEmbedder:
    """Vectors from a hash of the PREFIXED text; records every call."""

    def __init__(self, spec: ModelSpec = FAKE_SPEC) -> None:
        self.spec = spec
        self.calls: list[tuple[str, list[str]]] = []

    def embed_passages(self, texts: Sequence[str]) -> list[Vector]:
        self.calls.append(("passages", list(texts)))
        return [fake_vector(self.spec.passage_text(t), self.spec.dim) for t in texts]

    def embed_queries(self, texts: Sequence[str]) -> list[Vector]:
        self.calls.append(("queries", list(texts)))
        return [fake_vector(self.spec.query_text(t), self.spec.dim) for t in texts]
