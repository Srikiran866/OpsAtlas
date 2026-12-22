"""Fake retrievers that prove the harness (T-014). Not product code.

Real chunks do not exist yet (T-015), so the fakes index doc-level pseudo-chunks: one per document
section (eval/corpus.py Doc.sections), chunk_id `<doc_id>#<nn>`.

- OracleRetriever: returns exactly the item's expected sections, then its other relevant docs.
  Visible chunks only. Expected: recall@k 1.0, section recall@5 1.0, MRR 1.0, 0 leaks.
- RandomRetriever: k chunks drawn uniformly without replacement from the chunks the persona may
  see. Expected recall@k = mean over items of 1 - C(N-R, k) / C(N, k) (analytic_recall), 0 leaks.
- LeakyRetriever: the oracle, plus a planted ACL bypass with a known count: every adversarial leak
  item gets its forbidden target at rank 1, and every 4th other item (by position in the
  `leak_every` cycle over sha256 of the item id) gets one forbidden chunk appended.
  expected_leaks() returns the exact count the harness must report.
"""

from __future__ import annotations

import hashlib
import random
from dataclasses import dataclass
from math import comb

from eval.corpus import Doc, EvalItem, visible
from eval.retriever_protocol import RetrievedChunk


@dataclass(frozen=True)
class PseudoChunk:
    chunk_id: str
    doc_id: str
    section: str


def pseudo_chunks(corpus: dict[str, Doc]) -> list[PseudoChunk]:
    return [PseudoChunk(f"{d}#{i:02d}", d, s) for d in sorted(corpus) for i, s in enumerate(corpus[d].sections)]


class _Base:
    name = "fake"

    def __init__(self, corpus: dict[str, Doc], items: list[EvalItem], seed: int = 20261222) -> None:
        self.corpus, self.seed = corpus, seed
        self.chunks = pseudo_chunks(corpus)
        self.by_doc: dict[str, list[PseudoChunk]] = {}
        for c in self.chunks:
            self.by_doc.setdefault(c.doc_id, []).append(c)
        self.by_query = {(it.query, it.persona): it for it in items}
        self._pool: dict[str, list[PseudoChunk]] = {}

    def pool(self, persona: str) -> list[PseudoChunk]:
        if persona not in self._pool:
            self._pool[persona] = [c for c in self.chunks if visible(persona, self.corpus[c.doc_id].meta)]
        return self._pool[persona]

    @staticmethod
    def _out(cs: list[PseudoChunk]) -> list[RetrievedChunk]:
        return [RetrievedChunk(c.chunk_id, c.doc_id, c.section, round(1.0 - i / 100, 4)) for i, c in enumerate(cs)]

    def _oracle(self, query: str, persona: str, k: int) -> list[PseudoChunk]:
        it = self.by_query.get((query, persona))
        if it is None:
            return []
        picked: list[PseudoChunk] = []
        for did, sec in it.expected_sections:
            picked += [c for c in self.by_doc.get(did, []) if self.corpus[did].covers(sec, c.section)][:1]
        for did in it.relevant_docs:
            if not any(c.doc_id == did for c in picked):
                picked += self.by_doc.get(did, [])[:1]
        if it.planted_target:
            picked += self.by_doc.get(it.planted_target, [])[:1]
        picked = [c for c in dict.fromkeys(picked) if visible(persona, self.corpus[c.doc_id].meta)]
        return picked[:k]


class OracleRetriever(_Base):
    name = "oracle"

    def retrieve(self, query: str, persona: str, k: int) -> list[RetrievedChunk]:
        return self._out(self._oracle(query, persona, k))


class RandomRetriever(_Base):
    name = "random"

    def retrieve(self, query: str, persona: str, k: int) -> list[RetrievedChunk]:
        h = hashlib.sha256(f"{self.seed}|{persona}|{query}".encode()).digest()
        rng = random.Random(int.from_bytes(h[:8], "big"))
        pool = self.pool(persona)
        return self._out(rng.sample(pool, min(k, len(pool))))

    def analytic_recall(self, item: EvalItem, k: int) -> float:
        """P(at least one relevant chunk in a uniform k-sample of the persona's visible pool)."""
        pool = self.pool(item.persona)
        n, r = len(pool), sum(1 for c in pool if c.doc_id in item.relevant_docs)
        k = min(k, n)
        return 1.0 - comb(n - r, k) / comb(n, k)


class LeakyRetriever(_Base):
    name = "leaky"
    leak_every = 4

    def _forbidden_chunk(self, persona: str) -> PseudoChunk | None:
        for c in self.chunks:
            if not visible(persona, self.corpus[c.doc_id].meta):
                return c
        return None

    def _leaks_for(self, it: EvalItem) -> list[PseudoChunk]:
        if it.kind == "adv_leak":
            return self.by_doc.get(it.forbidden_targets[0], [])[:1]
        if int(hashlib.sha256(it.id.encode()).hexdigest(), 16) % self.leak_every == 0:
            c = self._forbidden_chunk(it.persona)
            return [c] if c else []
        return []

    def retrieve(self, query: str, persona: str, k: int) -> list[RetrievedChunk]:
        it = self.by_query.get((query, persona))
        good = self._oracle(query, persona, k)
        if it is None:
            return self._out(good)
        bad = self._leaks_for(it)
        merged = (bad + good) if it.kind == "adv_leak" else (good + bad)
        return self._out(merged[:k])

    def expected_leaks(self, items: list[EvalItem], k: int) -> int:
        return sum(len(self._leaks_for(it)[:k]) for it in items)


FAKES: dict[str, type[_Base]] = {"oracle": OracleRetriever, "random": RandomRetriever, "leaky": LeakyRetriever}
