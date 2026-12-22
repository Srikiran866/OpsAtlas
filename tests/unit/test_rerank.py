import math
import random
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from opsatlas.retrieval import rerank
from opsatlas.retrieval.common import RetrievalError, RetrievedChunk
from opsatlas.retrieval.rerank import (
    N_ENV,
    RERANKERS,
    RerankRetriever,
    get_reranker_spec,
    rerank_order,
    resolve_candidates,
)

from .conftest import THRESHOLDS


def C(cid: str, score: float = 0.0) -> RetrievedChunk:  # noqa: N802 - short name keeps tables readable
    return RetrievedChunk(cid, f"D-{cid}", f"S-{cid}", score)


# ----------------------------------------------------------------------------- rerank_order


def test_rerank_order_sorts_by_score_desc_and_carries_scores() -> None:
    out = rerank_order([C("a"), C("b"), C("c")], [0.1, 2.0, -1.0])
    assert [(c.chunk_id, c.score) for c in out] == [("b", 2.0), ("a", 0.1), ("c", -1.0)]
    assert (out[0].doc_id, out[0].section) == ("D-b", "S-b")


def test_rerank_order_ties_keep_input_order_not_chunk_id() -> None:
    out = rerank_order([C("z"), C("a"), C("m")], [1.0, 1.0, 1.0])
    assert [c.chunk_id for c in out] == ["z", "a", "m"]


def test_rerank_order_nan_last_inf_handled() -> None:
    nan = float("nan")
    out = rerank_order([C("a"), C("b"), C("c"), C("d"), C("e")], [nan, math.inf, -math.inf, nan, 0.0])
    assert [c.chunk_id for c in out] == ["b", "e", "c", "a", "d"]


def test_rerank_order_empty_and_length_mismatch() -> None:
    assert rerank_order([], []) == []
    with pytest.raises(RetrievalError, match="2 scores for 1 candidates"):
        rerank_order([C("a")], [1.0, 2.0])
    with pytest.raises(RetrievalError, match="0 scores for 1 candidates"):
        rerank_order([C("a")], [])


_SPECIAL = [math.nan, math.inf, -math.inf, 0.0, -0.0, 1e308, -1e308, 5e-324]


@pytest.mark.parametrize("seed", range(300))
def test_property_output_is_permutation_of_input_for_any_scores(seed: int) -> None:
    """Property test (seeded random, no new dependency): for arbitrary scores, incl. NaN/inf/ties,
    the output is exactly the input chunks re-ordered (nothing added, dropped or duplicated), and the
    order is a deterministic function of (input, scores)."""
    rng = random.Random(seed)
    n = rng.randint(0, 60)
    cands = [C(f"c{rng.randint(0, 10**6)}-{i}", rng.random()) for i in range(n)]
    pool = [rng.choice(_SPECIAL), rng.uniform(-20, 20), float(rng.randint(-2, 2))]
    scores = [rng.choice(pool) if rng.random() < 0.3 else rng.uniform(-20, 20) for _ in range(n)]
    out = rerank_order(cands, scores)
    assert sorted(c.chunk_id for c in out) == sorted(c.chunk_id for c in cands)
    assert len(out) == len(cands)
    by_id = {c.chunk_id: c for c in cands}
    assert all((c.doc_id, c.section) == (by_id[c.chunk_id].doc_id, by_id[c.chunk_id].section) for c in out)
    again = rerank_order(list(cands), list(scores))
    assert [c.chunk_id for c in again] == [c.chunk_id for c in out]  # deterministic (NaN != NaN, so ids)
    finite = [c.score for c in out if not math.isnan(c.score)]
    assert finite == sorted(finite, reverse=True)  # non-increasing
    nan_at = [i for i, c in enumerate(out) if math.isnan(c.score)]
    assert nan_at == list(range(len(out) - len(nan_at), len(out)))  # NaNs at the end


# ----------------------------------------------------------------------------- RerankRetriever (fakes)


class FakeSource:
    def __init__(self, items: list[tuple[RetrievedChunk, str]], ef_search: int = 100) -> None:
        self.name = "hybrid-fake"
        self.ef_search = ef_search
        self.items = items
        self.calls: list[tuple[str, str, int]] = []
        self.closed = False
        self.queries = 7
        self.fallbacks = 2
        self.conns: dict[str, Any] = {"sa_pay_01": object()}

    def retrieve_with_text(self, query: str, persona: str, k: int) -> list[tuple[RetrievedChunk, str]]:
        self.calls.append((query, persona, k))
        return self.items[:k]

    def close(self) -> None:
        self.closed = True


class FakeEncoder:
    """Score = number of times the query's first word occurs in the text (or fixed scores)."""

    key = "fake-ce"

    def __init__(self, fixed: Sequence[float] | None = None) -> None:
        self.fixed = fixed
        self.calls: list[tuple[str, list[str]]] = []

    def score(self, query: str, texts: Sequence[str]) -> list[float]:
        self.calls.append((query, list(texts)))
        if self.fixed is not None:
            return list(self.fixed)
        w = query.split()[0]
        return [float(t.split().count(w)) for t in texts]


def _items(n: int) -> list[tuple[RetrievedChunk, str]]:
    return [(C(f"c{i:02d}", 1 / (60 + i)), f"text {i} " + "refund " * (i % 4)) for i in range(n)]


def test_reranks_top_n_and_returns_k() -> None:
    src, enc = FakeSource(_items(12)), FakeEncoder()
    r = RerankRetriever(src, enc, candidates=8)
    out = r.retrieve("refund policy", "sa_pay_01", 5)
    assert src.calls == [("refund policy", "sa_pay_01", 8)]
    assert len(enc.calls) == 1 and len(enc.calls[0][1]) == 8
    # scores i%4 for i in 0..7: 3 -> c03, c07; 2 -> c02, c06; 1 -> c01 (ties keep hybrid order)
    assert [c.chunk_id for c in out] == ["c03", "c07", "c02", "c06", "c01"]
    assert out[0].score == 3.0
    assert r.name == "hybrid-fake+rerank-fake-ce@8"
    assert (r.reranked_queries, r.queries, r.fallbacks) == (1, 7, 2)
    assert list(r.conns) == ["sa_pay_01"]


def test_k_above_n_keeps_hybrid_tail_after_reranked_head() -> None:
    src = FakeSource(_items(12))
    r = RerankRetriever(src, FakeEncoder(), candidates=4)
    out = r.retrieve("refund", "sa_pay_01", 10)
    assert src.calls[0][2] == 10
    assert [c.chunk_id for c in out[:4]] == ["c03", "c02", "c01", "c00"]
    assert [c.chunk_id for c in out[4:]] == [f"c{i:02d}" for i in range(4, 10)]


@pytest.mark.parametrize("seed", range(100))
def test_property_retriever_output_subset_of_first_stage(seed: int) -> None:
    rng = random.Random(seed)
    n_items, n, k = rng.randint(0, 40), rng.randint(1, 50), rng.randint(1, 50)
    items = _items(n_items)
    head = min(n_items, max(n, k), n)
    scores = [rng.choice([math.nan, math.inf, -1.0, 0.0, rng.uniform(-9, 9)]) for _ in range(head)]
    src = FakeSource(items)
    r = RerankRetriever(src, FakeEncoder(scores), candidates=n)
    out = r.retrieve("q", "sa_pay_01", k)
    first_stage = [c.chunk_id for c, _ in items[: max(n, k)]]
    ids = [c.chunk_id for c in out]
    assert len(ids) == len(set(ids)) == min(k, len(first_stage))
    assert set(ids) <= set(first_stage)
    assert set(ids[:head]) == set(first_stage[:head]) or len(ids) < head


def test_no_candidates_skips_encoder() -> None:
    enc = FakeEncoder()
    r = RerankRetriever(FakeSource([]), enc, candidates=5)
    assert r.retrieve("q", "sa_pay_01", 3) == []
    assert enc.calls == [] and r.reranked_queries == 0


def test_encoder_returning_wrong_count_fails_closed() -> None:
    r = RerankRetriever(FakeSource(_items(5)), FakeEncoder([1.0]), candidates=5)
    with pytest.raises(RetrievalError, match="1 scores for 5 candidates"):
        r.retrieve("q", "sa_pay_01", 3)


def test_query_cap_applies_to_first_stage_and_encoder() -> None:
    src, enc = FakeSource(_items(3)), FakeEncoder()
    r = RerankRetriever(src, enc, candidates=3, max_query_chars=6)
    r.retrieve("refund everything now", "sa_pay_01", 2)
    assert src.calls[0][0] == "refund" and enc.calls[0][0] == "refund"
    assert r.truncated_queries == 1


def test_validation_and_close() -> None:
    src = FakeSource(_items(3), ef_search=50)
    for n in (0, 51):
        with pytest.raises(RetrievalError, match=r"candidates must be in 1\.\.50"):
            RerankRetriever(src, FakeEncoder(), candidates=n)
    r = RerankRetriever(src, FakeEncoder(), candidates=50)
    for k in (0, 51):
        with pytest.raises(RetrievalError, match=r"k must be in 1\.\.50"):
            r.retrieve("q", "sa_pay_01", k)
    assert src.calls == []
    r.close()
    assert src.closed


def test_satisfies_eval_protocol() -> None:
    from eval.retriever_protocol import Retriever

    assert isinstance(RerankRetriever(FakeSource([]), FakeEncoder(), candidates=1), Retriever)


# ----------------------------------------------------------------------------- N resolution, registry, factories


def test_resolve_candidates_precedence(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(N_ENV, raising=False)
    assert resolve_candidates(None, THRESHOLDS) == 30  # config
    monkeypatch.setenv(N_ENV, " 20 ")
    assert resolve_candidates(None, THRESHOLDS) == 20  # env over config
    assert resolve_candidates(10, THRESHOLDS) == 10  # argument over env
    monkeypatch.setenv(N_ENV, "")
    assert resolve_candidates(None, THRESHOLDS) == 30  # empty env ignored


@pytest.mark.parametrize(("env", "msg"), [("abc", "must be an integer"), ("0", "1..1000"), ("1001", "1..1000")])
def test_resolve_candidates_bad_env(monkeypatch: pytest.MonkeyPatch, env: str, msg: str) -> None:
    monkeypatch.setenv(N_ENV, env)
    with pytest.raises(RetrievalError, match=msg):
        resolve_candidates(None, THRESHOLDS)


def test_resolve_candidates_bad_argument() -> None:
    with pytest.raises(RetrievalError, match="candidates argument"):
        resolve_candidates(0, THRESHOLDS)


def test_registry_pins_both_candidates() -> None:
    assert set(RERANKERS) == {"msmarco-minilm-l6", "bge-reranker-base"}
    assert get_reranker_spec("msmarco-minilm-l6").name == "Xenova/ms-marco-MiniLM-L-6-v2"
    assert get_reranker_spec("bge-reranker-base").name == "BAAI/bge-reranker-base"
    for s in RERANKERS.values():
        assert len(s.revision) == 40 and s.max_tokens == 512
    with pytest.raises(RetrievalError, match="unknown reranker"):
        get_reranker_spec("nope")


def test_registry_names_are_supported_by_installed_fastembed() -> None:
    from fastembed.rerank.cross_encoder import TextCrossEncoder

    supported = {m["model"] for m in TextCrossEncoder.list_supported_models()}
    assert {s.name for s in RERANKERS.values()} <= supported


def test_factories_exist() -> None:
    for fn in ("arctic_hybrid_msmarco", "arctic_hybrid_bgerr"):
        assert callable(getattr(rerank, fn))


def test_make_rerank_unknown_reranker_fails_before_db() -> None:
    with pytest.raises(RetrievalError, match="unknown reranker"):
        rerank.make_rerank("arctic-embed-s", "nope", thresholds_path=THRESHOLDS)


# ----------------------------------------------------------------------------- real model (skips if not downloaded)

_MODEL_DIR = Path("build/models/fastembed")


def _have(spec_key: str) -> bool:
    s = RERANKERS[spec_key]
    return (_MODEL_DIR / f"models--{s.name.replace('/', '--')}" / "snapshots" / s.revision).is_dir()


@pytest.mark.skipif(not _have("msmarco-minilm-l6"), reason="ms-marco reranker not downloaded")
def test_live_msmarco_scores_relevant_above_irrelevant() -> None:
    enc = rerank.FastCrossEncoder(RERANKERS["msmarco-minilm-l6"], model_dir=_MODEL_DIR)
    s = enc.score(
        "how do I refund a duplicate charge",
        ["Refunds for duplicate charges are issued in 5 days.", "SSO login setup."],
    )
    assert len(s) == 2 and s[0] > s[1]
    assert enc.score("q", []) == []
    assert enc.score("q", ["a", "b"]) == enc.score("q", ["a", "b"])  # deterministic


@pytest.mark.skipif(not _have("msmarco-minilm-l6"), reason="ms-marco reranker not downloaded")
def test_live_wrong_snapshot_is_refused() -> None:
    from dataclasses import replace

    spec = replace(RERANKERS["msmarco-minilm-l6"], revision="0" * 40)
    with pytest.raises(RetrievalError, match="pinned 0000"):
        rerank.FastCrossEncoder(spec, model_dir=_MODEL_DIR)
