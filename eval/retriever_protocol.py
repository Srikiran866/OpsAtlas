"""Retriever interface the eval harness calls (T-014, APR-004).

Every Step 2 retrieval system (A dense, B hybrid, C hybrid + rerank) and every fake in
eval/fakes.py implements `Retriever`. The harness never trusts a retriever's own access
filtering: it recomputes document visibility from data/common/roles.yaml (eval/corpus.py)
for every returned chunk.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable


@dataclass(frozen=True)
class RetrievedChunk:
    chunk_id: str
    doc_id: str
    section: str
    score: float


@runtime_checkable
class Retriever(Protocol):
    name: str

    def retrieve(self, query: str, persona: str, k: int) -> list[RetrievedChunk]:
        """Top-k chunks for `query` as persona `persona` (a roles.yaml persona_id), best first."""
        ...
