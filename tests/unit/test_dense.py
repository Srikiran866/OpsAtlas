from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import psycopg
import pytest

from opsatlas.embed.base import to_pgvector
from opsatlas.retrieval import dense
from opsatlas.retrieval.dense import (
    COVERAGE_SQL,
    DENSE_EXACT_SQL,
    DENSE_SQL,
    DenseRetriever,
    RetrievalError,
    RetrievedChunk,
    acl_params,
)
from opsatlas.store.session import PersonaContext

from .fake_embed import FakeEmbedder, fake_vector

SA = PersonaContext("sa_pay_01", "EMP-1001", "support_agent", "tm_sup_payments", "opsatlas_support")
FIN = PersonaContext("fin_01", "EMP-3001", "finance_analyst", "tm_finance", "opsatlas_finance")
PERSONAS = {p.persona_id: p for p in (SA, FIN)}


class Result:
    def __init__(self, rows: list[tuple[Any, ...]]) -> None:
        self.rows = rows

    def fetchone(self) -> tuple[Any, ...] | None:
        return self.rows[0] if self.rows else None

    def fetchall(self) -> list[tuple[Any, ...]]:
        return self.rows


class FakeConn:
    def __init__(self, coverage: tuple[int, int] = (10, 10), rows: list[tuple[Any, ...]] | None = None) -> None:
        self.coverage = coverage
        self.rows = rows if rows is not None else [("c1", "D-1", "S", 0.9), ("c2", "D-2", "T", 0.5)]
        self.calls: list[tuple[str, Any]] = []
        self.closed = False
        self.in_tx = False
        self.tx_count = 0
        self.fail_search = False

    @contextmanager
    def transaction(self) -> Iterator[None]:
        self.in_tx = True
        self.tx_count += 1
        try:
            yield
        finally:
            self.in_tx = False

    def execute(self, sql: str, params: Any = None) -> Result:
        assert self.in_tx, "every statement must run inside a transaction"
        self.calls.append((sql, params))
        if sql == COVERAGE_SQL:
            return Result([self.coverage])
        if sql in (DENSE_SQL, DENSE_EXACT_SQL):
            if self.fail_search:
                raise psycopg.OperationalError("boom")
            return Result(self.rows)
        return Result([("100",)])

    def close(self) -> None:
        self.closed = True


def _retriever(conn: FakeConn, ef: int = 100) -> tuple[DenseRetriever, list[PersonaContext]]:
    opened: list[PersonaContext] = []

    def connect(p: PersonaContext) -> Any:
        opened.append(p)
        return conn

    return DenseRetriever(FakeEmbedder(), personas=PERSONAS, connect=connect, ef_search=ef), opened


def test_retrieve_returns_chunks_in_order() -> None:
    r, _ = _retriever(FakeConn())
    out = r.retrieve("refund delay", "sa_pay_01", 10)
    assert out == [RetrievedChunk("c1", "D-1", "S", 0.9), RetrievedChunk("c2", "D-2", "T", 0.5)]
    assert r.name == "dense-fake-4"


def test_retrieve_sets_ef_search_locally_then_searches_with_acl() -> None:
    conn = FakeConn()
    r, _ = _retriever(conn, ef=77)
    r.retrieve("q", "sa_pay_01", 2)
    ef_call, search = conn.calls[-2], conn.calls[-1]
    assert "set_config('hnsw.ef_search', %s, true)" in ef_call[0]  # is_local = true -> SET LOCAL
    assert ef_call[1] == ("77",)
    assert search[0] == DENSE_SQL
    params = search[1]
    assert params["role"] == "support_agent" and params["team"] == "tm_sup_payments"
    assert params["model"] == "fake-4" and params["k"] == 2
    assert params["q"] == to_pgvector(fake_vector("query: q"))  # query prefix applied


def test_sql_prefilter_shape() -> None:
    sql = " ".join(DENSE_SQL.split())
    assert "allowed_roles @> ARRAY[%(role)s]::text[]" in sql
    assert "(%(role)s <> 'support_agent' OR doc_type <> 'ticket' OR owner_team = %(team)s)" in sql
    assert "embedding_model = %(model)s" in sql
    assert "ORDER BY embedding <=> %(q)s::vector LIMIT %(k)s" in sql
    assert dense.SUPPORT_ROLE == "support_agent"


def test_acl_params_from_persona_not_query() -> None:
    assert acl_params(FIN) == {"role": "finance_analyst", "team": "tm_finance"}


def test_connection_reused_per_persona_and_coverage_checked_once() -> None:
    conn = FakeConn()
    r, opened = _retriever(conn)
    r.retrieve("a", "sa_pay_01", 2)
    r.retrieve("b", "sa_pay_01", 2)
    assert opened == [SA]
    assert sum(c[0] == COVERAGE_SQL for c in conn.calls) == 1
    assert conn.calls[0] == (COVERAGE_SQL, ("fake-4",))
    r.retrieve("c", "fin_01", 2)
    assert opened == [SA, FIN]


@pytest.mark.parametrize("coverage", [(5, 10), (0, 0), (0, 10)])
def test_store_not_loaded_with_model_fails_closed(coverage: tuple[int, int]) -> None:
    conn = FakeConn(coverage=coverage)
    r, _ = _retriever(conn)
    with pytest.raises(RetrievalError, match=r"opsatlas\.embed\.load --model fake-4"):
        r.retrieve("q", "sa_pay_01", 3)
    assert conn.closed
    assert not any(c[0] == DENSE_SQL for c in conn.calls)


@pytest.mark.parametrize("k", [0, -1, 101])
def test_bad_k(k: int) -> None:
    r, _ = _retriever(FakeConn())
    with pytest.raises(RetrievalError, match="k must be"):
        r.retrieve("q", "sa_pay_01", k)


def test_k_equal_ef_search_ok() -> None:
    r, _ = _retriever(FakeConn(), ef=10)
    assert r.retrieve("q", "sa_pay_01", 10)


def test_unknown_persona() -> None:
    r, opened = _retriever(FakeConn())
    with pytest.raises(RetrievalError, match="unknown persona"):
        r.retrieve("q", "intruder", 3)
    assert opened == []


def test_blank_query_returns_nothing_without_db_or_model() -> None:
    r, opened = _retriever(FakeConn())
    assert r.retrieve("   ", "sa_pay_01", 3) == []
    assert opened == []
    assert isinstance(r.embedder, FakeEmbedder) and r.embedder.calls == []


def test_db_error_drops_connection() -> None:
    conn = FakeConn()
    r, opened = _retriever(conn)
    r.retrieve("q", "sa_pay_01", 3)
    conn.fail_search = True
    with pytest.raises(psycopg.OperationalError):
        r.retrieve("q", "sa_pay_01", 3)
    assert conn.closed
    conn.closed, conn.fail_search = False, False
    r.retrieve("q", "sa_pay_01", 3)
    assert opened == [SA, SA]  # reconnected


def test_closed_connection_is_replaced() -> None:
    conn = FakeConn()
    r, opened = _retriever(conn)
    r.retrieve("q", "sa_pay_01", 3)
    conn.closed = True
    r.retrieve("q", "sa_pay_01", 3)
    assert opened == [SA, SA]


def test_close() -> None:
    conn = FakeConn()
    r, _ = _retriever(conn)
    r.retrieve("q", "sa_pay_01", 3)
    r.close()
    assert conn.closed


def test_bad_ef_search() -> None:
    with pytest.raises(RetrievalError):
        DenseRetriever(FakeEmbedder(), personas=PERSONAS, connect=lambda p: FakeConn(), ef_search=0)  # type: ignore[arg-type, return-value]


def test_satisfies_eval_protocol() -> None:
    from eval.retriever_protocol import Retriever

    r, _ = _retriever(FakeConn())
    assert isinstance(r, Retriever)


def test_factories_exist_for_each_candidate() -> None:
    from opsatlas.embed.registry import MODELS

    names = {
        "bge-small-en-v1.5": "bge_small_en_v15",
        "all-minilm-l6-v2": "all_minilm_l6_v2",
        "arctic-embed-s": "arctic_embed_s",
    }
    assert set(names) == set(MODELS)
    for fn in names.values():
        assert callable(getattr(dense, fn))


def test_make_dense_rejects_dim_mismatch(tmp_path: Any) -> None:
    from .conftest import THRESHOLDS

    p = tmp_path / "t.yaml"
    p.write_text(THRESHOLDS.read_text().replace("    value: 384", "    value: 768", 1))
    with pytest.raises(RetrievalError, match=r"dim 384 != store\.embedding_dim 768"):
        dense.make_dense("bge-small-en-v1.5", thresholds_path=p)


class ShortConn(FakeConn):
    """HNSW returns fewer than k rows (post-filter starvation); the exact scan returns k."""

    def execute(self, sql: str, params: Any = None) -> Result:
        if sql in (DENSE_SQL, DENSE_EXACT_SQL):
            assert self.in_tx
            self.calls.append((sql, params))
            exact = sql == DENSE_EXACT_SQL
            assert exact == any("enable_indexscan" in c[0] for c in self.calls)
            return Result(self.rows if exact else self.rows[:1])
        return super().execute(sql, params)


def test_short_result_falls_back_to_exact_scan_in_same_transaction() -> None:
    conn = ShortConn()
    r, _ = _retriever(conn)
    out = r.retrieve("q", "sa_pay_01", 2)
    assert [c.chunk_id for c in out] == ["c1", "c2"]
    assert (r.queries, r.fallbacks) == (1, 1)
    sqls = [c[0] for c in conn.calls]
    i = sqls.index("SELECT set_config('enable_indexscan', 'off', true)")  # local to the transaction
    assert sqls[i - 1] == DENSE_SQL and sqls[i + 1] == DENSE_EXACT_SQL  # exact SQL has the chunk_id tie-break
    assert conn.tx_count == 2  # coverage check + one search transaction


def test_full_result_does_not_fall_back() -> None:
    conn = FakeConn()
    r, _ = _retriever(conn)
    r.retrieve("q", "sa_pay_01", 2)
    assert r.fallbacks == 0
    assert not any("enable_indexscan" in c[0] for c in conn.calls)


def test_persona_with_fewer_visible_than_k_returns_what_exists() -> None:
    conn = FakeConn(rows=[("c1", "D-1", "S", 0.9)])
    r, _ = _retriever(conn)
    assert len(r.retrieve("q", "sa_pay_01", 10)) == 1
    assert r.fallbacks == 1


def test_store_reloaded_mid_run_raises_instead_of_empty() -> None:
    """T-017 review F1: after a model reload both scans return 0 rows; re-check coverage and fail."""
    conn = FakeConn()
    r, opened = _retriever(conn)
    assert r.retrieve("q", "sa_pay_01", 2)
    conn.rows, conn.coverage = [], (0, 10)
    with pytest.raises(RetrievalError, match=r"0 of 10 chunks visible to sa_pay_01 are embedded with fake-4"):
        r.retrieve("q", "sa_pay_01", 2)
    assert conn.closed  # dropped: the next query reconnects and runs the open check again
    assert sum(c[0] == COVERAGE_SQL for c in conn.calls) == 2
    assert opened == [SA]


def test_short_exact_scan_with_full_coverage_is_not_an_error() -> None:
    conn = FakeConn(rows=[("c1", "D-1", "S", 0.9)], coverage=(1, 1))
    r, _ = _retriever(conn)
    assert len(r.retrieve("q", "sa_pay_01", 5)) == 1
    assert sum(c[0] == COVERAGE_SQL for c in conn.calls) == 2  # open check + re-check after short exact scan


def test_open_connections_visible_by_persona() -> None:
    conn = FakeConn()
    r, _ = _retriever(conn)
    r.retrieve("q", "sa_pay_01", 2)
    assert list(r.conns) == ["sa_pay_01"] and r.conns["sa_pay_01"] is conn  # type: ignore[comparison-overlap]
    assert r._conns == r.conns  # deprecated alias until the tester's integration test switches
    with pytest.raises(TypeError):
        r.conns["x"] = conn  # type: ignore[index]
    r.close()
    assert dict(r.conns) == {}


# ----------------------------------------------------------------------------- T-020: F4 tie-break, F6 cap


def test_exact_sql_breaks_distance_ties_by_chunk_id_hnsw_sql_does_not() -> None:
    assert " ".join(DENSE_EXACT_SQL.split()).endswith("ORDER BY embedding <=> %(q)s::vector, chunk_id LIMIT %(k)s")
    assert "chunk_id\nLIMIT" not in DENSE_SQL  # a second sort key would stop pgvector using the HNSW index
    assert DENSE_EXACT_SQL.replace(", chunk_id\nLIMIT", "\nLIMIT") == DENSE_SQL


def test_tie_break_orders_equal_scores_by_chunk_id_only() -> None:
    rows: list[tuple[Any, ...]] = [
        ("c9", "D", "S", 0.9),
        ("c3", "D", "S", 0.5),
        ("c1", "D", "S", 0.5),
        ("c2", "D", "S", 0.1),
    ]
    assert [r[0] for r in dense.tie_break(rows)] == ["c9", "c1", "c3", "c2"]
    assert dense.tie_break([]) == []


def test_retrieve_with_tied_rows_is_order_independent() -> None:
    a = FakeConn(rows=[("c2", "D", "S", 0.7), ("c1", "D", "S", 0.7)])
    b = FakeConn(rows=[("c1", "D", "S", 0.7), ("c2", "D", "S", 0.7)])
    ra, _ = _retriever(a)
    rb, _ = _retriever(b)
    assert [c.chunk_id for c in ra.retrieve("q", "sa_pay_01", 2)] == ["c1", "c2"]
    assert ra.retrieve("q", "sa_pay_01", 2) == rb.retrieve("q", "sa_pay_01", 2)


def test_long_query_truncated_before_embedding() -> None:
    conn = FakeConn()
    r = DenseRetriever(FakeEmbedder(), personas=PERSONAS, connect=lambda p: conn, ef_search=100, max_query_chars=4)  # type: ignore[arg-type, return-value]
    r.retrieve("refund", "sa_pay_01", 2)
    p = next(p for s, p in conn.calls if s == DENSE_SQL)
    assert p["q"] == to_pgvector(fake_vector("query: refu"))
    assert r.truncated_queries == 1
    r.retrieve("ref", "sa_pay_01", 2)
    assert (r.queries, r.truncated_queries) == (2, 1)
