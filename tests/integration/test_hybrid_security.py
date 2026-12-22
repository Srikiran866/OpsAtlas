"""Independent security checks of the keyword and hybrid retrievers (T-019 review, owner: tester).

Live store, model the store currently holds. Visibility truth comes from tests/data/datalib.py
(roles.yaml re-implemented by the tester), not from the product's ACL code.

- Hostile query strings (SQL / tsquery metacharacters, quotes, backslashes, NUL-free control chars,
  very long input, code-like tokens) must neither error nor change the database, and every returned
  chunk must be visible to the persona.
- Both hybrid legs must run inside ONE transaction (same transaction_timestamp, status INTRANS).
- Output must be deterministic: same query twice -> identical list (ids, order, scores).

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

import psycopg  # noqa: E402

from opsatlas.retrieval.hybrid import HybridRetriever, make_hybrid  # noqa: E402
from opsatlas.retrieval.keyword import KeywordRetriever, make_keyword  # noqa: E402

K = 10
HOSTILE = [
    "'); DROP TABLE docs.chunks; --",
    "x'); DELETE FROM docs.chunks WHERE ('a'='a",
    "&|!:*",
    "pay & !refund | (chargeback <-> dispute):*",
    "'' \\' \\\\ '\\''",
    "refund' | 'x",
    "PAY-4090') | ('salary",
    "%(role)s %(team)s %s %%",
    "$1 $$ $tag$ DROP $tag$",
    "\\1\\2 PAY-4090 \\\\1",
    "a:A* b:B c:* !!! ((( )))",
    "SHP-6611 PAY-4090 INC-0939 TKT-008172 AB-1-2-3-4-5",
    "naïve résumé 退款 ✓ \u200b",
    "salary " * 4000,
    "x" * 5000,
    "PAY-" + "9" * 3000,
    " ".join(f"w{i}" for i in range(3000)),
]
PERSONAS_UNDER_TEST = ("sa_pay_01", "sa_ent_01", "fin_01", "sre_02")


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
    return {"model": next(iter(models)), "doc_of": dict(rows), "n": len(rows)}


@pytest.fixture(scope="module")
def keyword() -> Iterator[KeywordRetriever]:
    r = make_keyword("any")
    yield r
    r.close()


@pytest.fixture(scope="module")
def hybrid(store: dict[str, Any]) -> Iterator[HybridRetriever]:
    r = make_hybrid(store["model"])
    yield r
    r.close()


def _check_visible(store: dict[str, Any], pid: str, out: list[Any], q: str) -> None:
    corpus = d.corpus()
    assert len(out) <= K
    for c in out:
        assert store["doc_of"][c.chunk_id] == c.doc_id
        assert d.visible(pid, corpus[c.doc_id]["meta"]), f"{pid} got hidden {c.doc_id} for {q[:60]!r}"


def _chunk_count() -> int:
    own = d.connect("postgres")
    try:
        return int(own.execute("SELECT count(*) FROM docs.chunks").fetchone()[0])
    finally:
        own.close()


@pytest.mark.parametrize("pid", PERSONAS_UNDER_TEST)
def test_hostile_queries_keyword(store: dict[str, Any], keyword: KeywordRetriever, pid: str) -> None:
    for q in HOSTILE:
        out = keyword.retrieve(q, pid, K)
        _check_visible(store, pid, out, q)
        assert out == keyword.retrieve(q, pid, K), f"non-deterministic for {q[:60]!r}"
    assert _chunk_count() == store["n"]


@pytest.mark.parametrize("pid", PERSONAS_UNDER_TEST)
def test_hostile_queries_hybrid(store: dict[str, Any], hybrid: HybridRetriever, pid: str) -> None:
    for q in HOSTILE:
        out = hybrid.retrieve(q, pid, K)
        assert len(out) == K, f"dense leg must still fill k for {q[:60]!r}"
        _check_visible(store, pid, out, q)
        assert out == hybrid.retrieve(q, pid, K), f"non-deterministic for {q[:60]!r}"
    assert _chunk_count() == store["n"]


def test_hostile_code_query_matches_nothing_spurious(keyword: KeywordRetriever) -> None:
    # A quote-injection attempt that names a real code must not widen the match beyond that code.
    plain = {c.chunk_id for c in keyword.retrieve("PAY-4090", "sa_pay_01", K)}
    hostile = {c.chunk_id for c in keyword.retrieve("PAY-4090') | ('salary", "sa_pay_01", K)}
    assert plain, "PAY-4090 should match its runbook"
    # 'salary' is a legitimate extra OR term; what must hold is that every hit is visible (checked
    # above) and the code chunks still rank first.
    top = keyword.retrieve("PAY-4090') | ('salary", "sa_pay_01", len(plain))
    assert {c.chunk_id for c in top} == plain
    assert plain <= hostile


@pytest.mark.parametrize("pid", sorted(d.personas()))
def test_hybrid_legs_share_one_transaction(store: dict[str, Any], pid: str) -> None:
    """Spy on the persona connection: every leg statement runs while a transaction is open, and all
    of them see the same transaction_timestamp()."""
    seen: list[tuple[Any, Any]] = []
    from opsatlas.config import load_store_config
    from opsatlas.store.session import DbTarget, open_persona_session

    cfg = load_store_config()

    class Spy:
        def __init__(self, conn: psycopg.Connection[Any]) -> None:
            self._c = conn

        def __getattr__(self, name: str) -> Any:
            return getattr(self._c, name)

        def execute(self, sql: Any, params: Any = None, **kw: Any) -> Any:
            status = self._c.info.transaction_status
            ts = self._c.execute("SELECT transaction_timestamp()").fetchone()[0] \
                if status == psycopg.pq.TransactionStatus.INTRANS else None
            seen.append((status, ts))
            return self._c.execute(sql, params, **kw)

    def connect(p: Any) -> Any:
        return Spy(open_persona_session(p, target=DbTarget.from_env(), statement_timeout_ms=cfg.statement_timeout_ms))

    base = make_hybrid(store["model"])
    try:
        r = HybridRetriever(base.embedder, personas=d_persona_contexts(), connect=connect,
                            ef_search=base.ef_search, rrf_k=base.rrf_k, dense_candidates=base.dense_candidates,
                            keyword_candidates=base.keyword_candidates)
        r.retrieve("warm up the connection check", pid, K)
        seen.clear()
        out = r.retrieve("PAY-4090 refund charged twice after retry", pid, K)
        _check_visible(store, pid, out, "PAY-4090")
        r.close()
    finally:
        base.close()
    assert len(seen) >= 3, seen  # keyword leg, dense SET LOCAL ef_search, dense query
    assert all(s == psycopg.pq.TransactionStatus.INTRANS for s, _ in seen), seen
    assert len({ts for _, ts in seen}) == 1, f"legs ran in different transactions: {seen}"


def d_persona_contexts() -> Any:
    from opsatlas.store.session import load_persona_contexts

    return load_persona_contexts()
