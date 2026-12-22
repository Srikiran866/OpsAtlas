from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest

from opsatlas.config import StoreConfig
from opsatlas.embed import load
from opsatlas.embed.base import EmbedError
from opsatlas.embed.load import (
    StoredChunk,
    check_model_dim,
    embed_chunks,
    fetch_chunks,
    token_report,
    write_embeddings,
)
from opsatlas.embed.registry import get_spec

from .fake_embed import FakeEmbedder, fake_vector


class Result:
    def __init__(self, rows: list[tuple[Any, ...]]) -> None:
        self.rows = rows

    def fetchone(self) -> tuple[Any, ...] | None:
        return self.rows[0] if self.rows else None

    def fetchall(self) -> list[tuple[Any, ...]]:
        return self.rows


class Cursor:
    def __init__(self, conn: "FakeConn") -> None:
        self.conn = conn

    def executemany(self, sql: str, params: list[tuple[Any, ...]]) -> None:
        self.conn.many.append((sql, params))


class FakeConn:
    def __init__(self, rows: list[tuple[Any, ...]] | None = None, stored: int | None = None) -> None:
        self.rows = rows or []
        self.stored = stored
        self.calls: list[tuple[str, Any]] = []
        self.many: list[tuple[str, list[tuple[Any, ...]]]] = []

    def execute(self, sql: str, params: Any = None) -> Result:
        self.calls.append((sql, params))
        if sql.startswith("SELECT count(*)"):
            n = self.stored if self.stored is not None else sum(len(p) for _, p in self.many)
            return Result([(n,)])
        return Result(self.rows)

    @contextmanager
    def cursor(self) -> Iterator[Cursor]:
        yield Cursor(self)


CHUNKS = [StoredChunk("a" * 16, "D-1", "S1", "short text"), StoredChunk("b" * 16, "D-2", "S2", "a much longer text")]


def _cfg(dim: int) -> StoreConfig:
    return StoreConfig(
        embedding_dim=dim, statement_timeout_ms=1, hnsw_m=16, hnsw_ef_construction=64, hnsw_ef_search=100
    )


def test_check_model_dim() -> None:
    check_model_dim(get_spec("arctic-embed-s"), _cfg(384))
    with pytest.raises(EmbedError, match=r"re-create docs\.chunks"):
        check_model_dim(get_spec("arctic-embed-s"), _cfg(768))


def test_fetch_chunks_locks_rows_in_doc_order() -> None:
    conn = FakeConn(rows=[("id1", "D-1", "S", "t")])
    assert fetch_chunks(conn) == [StoredChunk("id1", "D-1", "S", "t")]  # type: ignore[arg-type]
    sql = conn.calls[0][0]
    assert "ORDER BY doc_id, seq" in sql and sql.endswith("FOR UPDATE")


def test_write_embeddings_sets_vector_and_model() -> None:
    conn = FakeConn()
    n = write_embeddings(conn, "m1", ["x", "y"], [[1.0, 0.0], [0.0, 1.0]])  # type: ignore[arg-type]
    assert n == 2
    sql, params = conn.many[0]
    assert "SET embedding = %s::vector, embedding_model = %s WHERE chunk_id = %s" in sql
    assert params == [("[1.0,0.0]", "m1", "x"), ("[0.0,1.0]", "m1", "y")]
    assert conn.calls[-1][1] == ("m1",)


def test_write_embeddings_length_mismatch() -> None:
    with pytest.raises(EmbedError, match="2 chunk ids but 1 vectors"):
        write_embeddings(FakeConn(), "m", ["x", "y"], [[1.0]])  # type: ignore[arg-type]


def test_write_embeddings_row_count_mismatch() -> None:
    with pytest.raises(EmbedError, match="expected 2 rows"):
        write_embeddings(FakeConn(stored=1), "m", ["x", "y"], [[1.0], [1.0]])  # type: ignore[arg-type]


def test_token_report_flags_truncation() -> None:
    rep = token_report(CHUNKS, lambda t: len(t.split()) + 2, max_tokens=5, top=1)
    assert rep.longest == 6 and rep.truncated == 1
    assert [x.doc_id for x in rep.top] == ["D-2"] and rep.top[0].truncated


def test_token_report_boundary_and_empty() -> None:
    rep = token_report(CHUNKS, lambda t: 5, max_tokens=5)
    assert rep.truncated == 0  # exactly max is not truncated
    assert [x.chunk_id for x in rep.top] == ["a" * 16, "b" * 16]  # ties by chunk id
    assert token_report([], len, 5).longest == 0


def test_embed_chunks_uses_passage_side() -> None:
    fake = FakeEmbedder()
    vecs, secs = embed_chunks(fake, CHUNKS)
    assert vecs[0] == fake_vector("passage: short text")
    assert fake.calls == [("passages", ["short text", "a much longer text"])]
    assert secs >= 0


def test_peak_rss_positive() -> None:
    assert load.peak_rss_mb() > 0


def test_main_rejects_unknown_model(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        load.main(["--model", "nope"])
    assert "invalid choice" in capsys.readouterr().err


class VacConn:
    def __init__(self, status: Any) -> None:
        import psycopg

        self.autocommit = False
        self.calls: list[tuple[str, bool]] = []

        class Info:
            transaction_status = status

        self.info = Info()
        self._pq = psycopg.pq

    def execute(self, sql: str) -> None:
        self.calls.append((sql, self.autocommit))


def test_vacuum_analyze_runs_outside_transaction() -> None:
    import psycopg

    conn = VacConn(psycopg.pq.TransactionStatus.IDLE)
    load.vacuum_analyze(conn)  # type: ignore[arg-type]
    assert conn.calls == [("VACUUM (ANALYZE) docs.chunks", True)]


def test_vacuum_analyze_refuses_open_transaction() -> None:
    import psycopg

    conn = VacConn(psycopg.pq.TransactionStatus.INTRANS)
    with pytest.raises(EmbedError, match="committed connection"):
        load.vacuum_analyze(conn)  # type: ignore[arg-type]
    assert conn.calls == [] and conn.autocommit is False
