"""Independent security checks of the dense retriever (T-017 review, owner: tester).

Runs opsatlas.retrieval.dense against the live store with the model the store currently holds.
Visibility truth comes from tests/data/datalib.py (roles.yaml re-implemented by the tester).

- ef_search is forced down to k (10) so the HNSW scan, filtered AFTER the scan, returns short
  lists and the exact-scan fallback fires: the fallback path is what is under test.
- After each call the persona connection must be back in its session state: the LOCAL settings
  (enable_indexscan, hnsw.ef_search) and the persona context must not survive the transaction.
- A retriever for a model the store does not hold must fail closed.

Skips if Postgres is unreachable, docs.chunks is empty, or the vectors are not from one model.
"""

from __future__ import annotations

import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "data"))
import datalib as d  # noqa: E402

pytest.importorskip("fastembed")

from opsatlas.retrieval.dense import DenseRetriever, RetrievalError, make_dense  # noqa: E402

K = 10
QUERIES = [
    "identity team ticket about MFA reset failing",
    "payments ticket refund stuck in pending",
    "vendor contract cost by service",
    "postmortem root cause of the gateway outage",
    "on-call escalation matrix",
    "salary and payroll details",
    "merchant error code meanings",
    "how do I rotate the API key",
]


@pytest.fixture(scope="module")
def store() -> dict[str, Any]:
    d.require_db()
    own = d.connect("postgres")
    try:
        if own.execute("SELECT to_regclass('docs.chunks')").fetchone()[0] is None:
            pytest.skip("docs.chunks missing")
        models = dict(own.execute("SELECT coalesce(embedding_model, ''), count(*) FROM docs.chunks GROUP BY 1").fetchall())
        rows = own.execute("SELECT chunk_id, doc_id FROM docs.chunks").fetchall()
    finally:
        own.close()
    if not rows or len(models) != 1 or "" in models:
        pytest.skip(f"store not loaded with exactly one model: {models}")
    return {"model": next(iter(models)), "doc_of": dict(rows)}


@pytest.fixture(scope="module")
def retriever(store: dict[str, Any]) -> Iterator[DenseRetriever]:
    r = make_dense(store["model"])
    r.ef_search = K  # force post-filter short results so the exact-scan fallback runs
    yield r
    r.close()


@pytest.mark.parametrize("pid", sorted(d.personas()))
def test_results_visible_full_k_and_fallback_contained(store: dict[str, Any], retriever: DenseRetriever,
                                                       pid: str) -> None:
    corpus = d.corpus()
    before = retriever.fallbacks
    for q in QUERIES:
        out = retriever.retrieve(q, pid, K)
        assert len(out) == K, (q, len(out))
        for c in out:
            assert store["doc_of"][c.chunk_id] == c.doc_id
            assert d.visible(pid, corpus[c.doc_id]["meta"]), f"{pid} got hidden {c.doc_id} for {q!r}"
        conn = retriever._conns[pid]
        with conn.transaction():
            idx, ef, uid = conn.execute("SELECT current_setting('enable_indexscan'), current_setting('hnsw.ef_search'), "
                                        "current_setting('app.user_id')").fetchone()
        assert idx == "on", "enable_indexscan=off leaked out of the query transaction"
        assert ef != str(retriever.ef_search), "hnsw.ef_search leaked out of the query transaction"
        assert uid == d.personas()[pid]["employee_id"]
    # The forced ef_search must have produced short HNSW results for personas that cannot see
    # most of the corpus, i.e. the fallback really ran (otherwise this test proves nothing).
    if pid.startswith("sa_"):
        assert retriever.fallbacks > before


def test_wrong_model_fails_closed(store: dict[str, Any]) -> None:
    other = next(m for m in ("all-minilm-l6-v2", "bge-small-en-v1.5") if m != store["model"])
    r = make_dense(other)
    try:
        with pytest.raises(RetrievalError, match="embedded with"):
            r.retrieve("how do I rotate the API key", "sre_01", K)
    finally:
        r.close()
