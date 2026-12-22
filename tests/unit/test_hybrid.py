from collections.abc import Iterator
from contextlib import contextmanager
from fractions import Fraction
from typing import Any

import psycopg
import pytest

from opsatlas.embed.base import to_pgvector
from opsatlas.retrieval import hybrid
from opsatlas.retrieval.common import RetrievalError, RetrievedChunk
from opsatlas.retrieval.dense import COVERAGE_SQL, DENSE_EXACT_SQL, DENSE_SQL
from opsatlas.retrieval.hybrid import HybridRetriever, rrf_fuse
from opsatlas.retrieval.keyword import KEYWORD_SQL
from opsatlas.store.session import PersonaContext

from .fake_embed import FakeEmbedder, fake_vector

SA = PersonaContext("sa_pay_01", "EMP-1001", "support_agent", "tm_sup_payments", "opsatlas_support")
PERSONAS = {SA.persona_id: SA}


def C(cid: str) -> RetrievedChunk:  # noqa: N802 - short name keeps the RRF tables readable
    return RetrievedChunk(cid, f"D-{cid}", f"S-{cid}", 0.0)


# ----------------------------------------------------------------------------- rrf_fuse


def test_rrf_hand_computed_k1() -> None:
    # rrf_k = 1: x = 1/(1+1) = 0.5; y = 1/(1+2) + 1/(1+1) = 5/6; z = 1/(1+2) = 1/3
    out = rrf_fuse([[C("x"), C("y")], [C("y"), C("z")]], rrf_k=1, top=10)
    assert [c.chunk_id for c in out] == ["y", "x", "z"]
    assert [c.score for c in out] == pytest.approx([5 / 6, 0.5, 1 / 3])
    assert (out[0].doc_id, out[0].section) == ("D-y", "S-y")


def test_rrf_hand_computed_k60_with_ties() -> None:
    # dense [a, b, c], keyword [c, d, a], rrf_k 60:
    #   a = 1/61 + 1/63 = 124/3843;  c = 1/63 + 1/61 = 124/3843 (tie; best rank 1 each -> chunk_id a < c)
    #   b = 1/62;  d = 1/62 (tie; best rank 2 each -> chunk_id b < d)
    out = rrf_fuse([[C("a"), C("b"), C("c")], [C("c"), C("d"), C("a")]], rrf_k=60, top=10)
    assert [c.chunk_id for c in out] == ["a", "c", "b", "d"]
    assert out[0].score == float(Fraction(124, 3843))
    assert out[0].score == out[1].score
    assert out[2].score == out[3].score == 1 / 62


def test_rrf_tie_broken_by_best_rank_before_chunk_id() -> None:
    # equal sums, different best ranks:
    # rrf_k=1: p ranks (2, 2) -> 1/3 + 1/3 = 2/3; q ranks (1, 5) -> 1/2 + 1/6 = 2/3
    legs = [[C("q"), C("p")], [C("f1"), C("p"), C("f2"), C("f3"), C("q")]]
    out = rrf_fuse(legs, rrf_k=1, top=10)
    ids = [c.chunk_id for c in out]
    assert ids.index("q") < ids.index("p")  # same 2/3, q has best rank 1 although "p" < "q"


def test_rrf_exact_fractions_no_float_order_effects() -> None:
    a = rrf_fuse([[C("m"), C("n")], [C("n"), C("m")]], rrf_k=60, top=2)
    b = rrf_fuse([[C("n"), C("m")], [C("m"), C("n")]], rrf_k=60, top=2)
    assert [c.chunk_id for c in a] == [c.chunk_id for c in b] == ["m", "n"]


def test_rrf_is_deterministic_regardless_of_leg_order() -> None:
    legs = [[C("a"), C("b"), C("c")], [C("c"), C("d"), C("a")]]
    assert rrf_fuse(legs, 60, 4) == rrf_fuse(list(reversed(legs)), 60, 4)


def test_rrf_duplicate_in_one_leg_counts_once_at_best_rank() -> None:
    out = rrf_fuse([[C("a"), C("a"), C("b")]], rrf_k=1, top=10)
    assert [(c.chunk_id, c.score) for c in out] == [("a", 0.5), ("b", pytest.approx(1 / 4))]


def test_rrf_top_and_empty() -> None:
    assert rrf_fuse([[C("a"), C("b")], []], rrf_k=60, top=1) == [RetrievedChunk("a", "D-a", "S-a", 1 / 61)]
    assert rrf_fuse([[], []], rrf_k=60, top=5) == []
    assert rrf_fuse([], rrf_k=60, top=5) == []
    assert rrf_fuse([[C("a")]], rrf_k=60, top=0) == []


def test_rrf_keeps_metadata_of_first_leg() -> None:
    first = RetrievedChunk("a", "D-1", "Sec", 0.9)
    second = RetrievedChunk("a", "D-1", "Sec", 7.0)
    (out,) = rrf_fuse([[first], [second]], rrf_k=60, top=1)
    assert (out.doc_id, out.section) == ("D-1", "Sec")


@pytest.mark.parametrize(("rrf_k", "top"), [(0, 5), (-1, 5), (60, -1)])
def test_rrf_bad_args(rrf_k: int, top: int) -> None:
    with pytest.raises(RetrievalError):
        rrf_fuse([[C("a")]], rrf_k=rrf_k, top=top)


# ----------------------------------------------------------------------------- HybridRetriever


class Result:
    def __init__(self, rows: list[tuple[Any, ...]]) -> None:
        self.rows = rows

    def fetchone(self) -> tuple[Any, ...] | None:
        return self.rows[0] if self.rows else None

    def fetchall(self) -> list[tuple[Any, ...]]:
        return self.rows


class FakeConn:
    def __init__(self) -> None:
        self.coverage: tuple[int, int] = (10, 10)
        self.dense_rows: list[tuple[Any, ...]] = [("c1", "D-1", "S", 0.9), ("c2", "D-2", "T", 0.8)]
        self.kw_rows: list[tuple[Any, ...]] = [("c3", "D-3", "U", 2.0), ("c1", "D-1", "S", 1.0)]
        self.calls: list[tuple[str, Any, int]] = []
        self.closed = False
        self.tx = 0
        self.in_tx = False
        self.fail = False

    @contextmanager
    def transaction(self) -> Iterator[None]:
        nested = self.in_tx
        if not nested:
            self.tx += 1
        self.in_tx = True
        try:
            yield
        finally:
            self.in_tx = nested

    def execute(self, sql: str, params: Any = None) -> Result:
        assert self.in_tx, "every statement must run inside a transaction"
        self.calls.append((sql, params, self.tx))
        if self.fail and sql in KEYWORD_SQL.values():
            raise psycopg.OperationalError("boom")
        if sql == COVERAGE_SQL:
            return Result([self.coverage])
        if sql in (DENSE_SQL, DENSE_EXACT_SQL):
            return Result(self.dense_rows)
        if sql in KEYWORD_SQL.values():
            return Result(self.kw_rows)
        return Result([("x",)])

    def close(self) -> None:
        self.closed = True


def _hybrid(conn: FakeConn, **kw: Any) -> tuple[HybridRetriever, list[PersonaContext]]:
    opened: list[PersonaContext] = []

    def connect(p: PersonaContext) -> Any:
        opened.append(p)
        return conn

    args: dict[str, Any] = {"ef_search": 100, "rrf_k": 60, "dense_candidates": 50, "keyword_candidates": 30}
    args.update(kw)
    return HybridRetriever(FakeEmbedder(), personas=PERSONAS, connect=connect, **args), opened


def test_both_legs_in_one_transaction_keyword_first_with_acl() -> None:
    conn = FakeConn()
    r, _ = _hybrid(conn)
    out = r.retrieve("refund PAY-4090", "sa_pay_01", 3)
    search = [(s, p, tx) for s, p, tx in conn.calls if s != COVERAGE_SQL]
    assert len({tx for _, _, tx in search}) == 1  # one persona transaction for both legs
    sqls = [s for s, _, _ in search]
    assert sqls[0] == KEYWORD_SQL["any"]
    assert "hnsw.ef_search" in sqls[1] and sqls[2] == DENSE_SQL  # dense after keyword (SET LOCAL)
    kw_params, dense_params = search[0][1], search[2][1]
    for p in (kw_params, dense_params):
        assert p["role"] == "support_agent" and p["team"] == "tm_sup_payments"
    assert kw_params["q"] == "refund PAY-4090" and kw_params["k"] == 30
    assert dense_params["k"] == 50 and dense_params["model"] == "fake-4"
    assert dense_params["q"] == to_pgvector(fake_vector("query: refund PAY-4090"))
    # c1: dense 1 + keyword 2 -> 1/61 + 1/62; c3: keyword 1 -> 1/61; c2: dense 2 -> 1/62
    assert [c.chunk_id for c in out] == ["c1", "c3", "c2"]
    assert out[0].score == pytest.approx(1 / 61 + 1 / 62)
    assert r.name == "hybrid-fake-4"


def test_k_above_depth_raises_depth() -> None:
    conn = FakeConn()
    r, _ = _hybrid(conn, dense_candidates=5, keyword_candidates=5)
    r.retrieve("q", "sa_pay_01", 8)
    ks = [p["k"] for s, p, _ in conn.calls if s in (DENSE_SQL, DENSE_EXACT_SQL, KEYWORD_SQL["any"])]
    assert ks and set(ks) == {8}


def test_coverage_checked_on_open_and_fails_closed() -> None:
    conn = FakeConn()
    conn.coverage = (3, 10)
    r, _ = _hybrid(conn)
    with pytest.raises(RetrievalError, match=r"opsatlas\.embed\.load --model fake-4"):
        r.retrieve("q", "sa_pay_01", 3)
    assert conn.closed
    assert not any(s in (DENSE_SQL, DENSE_EXACT_SQL) or s in KEYWORD_SQL.values() for s, _, _ in conn.calls)


def test_model_reloaded_mid_run_raises_not_empty() -> None:
    """T-017 review F1: dense leg short even after the exact scan -> coverage re-check -> error."""
    conn = FakeConn()
    r, opened = _hybrid(conn)
    r.retrieve("q", "sa_pay_01", 3)
    conn.coverage, conn.dense_rows = (0, 10), []
    with pytest.raises(RetrievalError, match="0 of 10"):
        r.retrieve("q", "sa_pay_01", 3)
    assert conn.closed  # dropped; the next query reconnects and re-checks
    assert len(opened) == 1


def test_db_error_drops_connection() -> None:
    conn = FakeConn()
    r, opened = _hybrid(conn)
    r.retrieve("q", "sa_pay_01", 3)
    conn.fail = True
    with pytest.raises(psycopg.OperationalError):
        r.retrieve("q", "sa_pay_01", 3)
    conn.closed, conn.fail = False, False
    r.retrieve("q", "sa_pay_01", 3)
    assert opened == [SA, SA]


def test_blank_query_unknown_persona_bad_k() -> None:
    conn = FakeConn()
    r, opened = _hybrid(conn)
    assert r.retrieve("  ", "sa_pay_01", 3) == []
    with pytest.raises(RetrievalError, match="unknown persona"):
        r.retrieve("q", "intruder", 3)
    for k in (0, 101):
        with pytest.raises(RetrievalError, match="k must be"):
            r.retrieve("q", "sa_pay_01", k)
    assert opened == []


def test_fallback_counted() -> None:
    conn = FakeConn()
    r, _ = _hybrid(conn)
    r.retrieve("q", "sa_pay_01", 3)  # dense returns 2 < 50 -> exact scan; 2 < 50 -> coverage ok (10/10)
    assert (r.queries, r.fallbacks) == (1, 1)


@pytest.mark.parametrize(
    "kw",
    [
        {"ef_search": 0},
        {"dense_candidates": 101},
        {"dense_candidates": 0},
        {"keyword_candidates": 0},
        {"rrf_k": 0},
    ],
)
def test_constructor_validation(kw: dict[str, int]) -> None:
    with pytest.raises(RetrievalError):
        _hybrid(FakeConn(), **kw)


def test_close() -> None:
    conn = FakeConn()
    r, _ = _hybrid(conn)
    r.retrieve("q", "sa_pay_01", 3)
    r.close()
    assert conn.closed


def test_satisfies_eval_protocol_and_factories_exist() -> None:
    from eval.retriever_protocol import Retriever

    r, _ = _hybrid(FakeConn())
    assert isinstance(r, Retriever)
    for fn in ("arctic_hybrid", "all_minilm_hybrid", "bge_small_hybrid"):
        assert callable(getattr(hybrid, fn))


def test_make_hybrid_rejects_dim_mismatch(tmp_path: Any) -> None:
    from .conftest import THRESHOLDS

    p = tmp_path / "t.yaml"
    p.write_text(THRESHOLDS.read_text().replace("    value: 384", "    value: 768", 1))
    with pytest.raises(RetrievalError, match=r"dim 384 != store\.embedding_dim 768"):
        hybrid.make_hybrid("arctic-embed-s", thresholds_path=p)


# ----------------------------------------------------------------------------- live store


def test_live_hybrid_results_visible_and_fused(rules: Any) -> None:
    """Whatever registry model is loaded, with a fake query embedder of that model (no download):
    every fused chunk is visible under roles.yaml for all personas; codes reach the top."""
    from opsatlas.config import load_retrieval_config, load_store_config
    from opsatlas.embed.registry import MODELS
    from opsatlas.ingest.acl import DocAttrs, visible
    from opsatlas.store.session import DbTarget, load_persona_contexts, open_persona_session

    from .conftest import ROLES, THRESHOLDS

    target = DbTarget.from_env()
    try:
        owner = psycopg.connect(
            host=target.host,
            port=target.port,
            dbname=target.dbname,
            user=target.env_user or "postgres",
            connect_timeout=3,
        )
    except psycopg.OperationalError as exc:
        pytest.skip(f"Postgres unreachable: {exc}")
    with owner:
        models = [r[0] for r in owner.execute("SELECT DISTINCT embedding_model FROM docs.chunks")]
        if len(models) != 1 or models[0] not in MODELS:
            pytest.skip(f"store not loaded with exactly one registry model: {models}")
        docs = {
            r[0]: DocAttrs(r[1], r[2], r[3], r[4])
            for r in owner.execute("SELECT chunk_id, doc_id, doc_type, sensitivity, owner_team FROM docs.chunks")
        }
    store, rcfg = load_store_config(THRESHOLDS), load_retrieval_config(THRESHOLDS)
    personas = load_persona_contexts(ROLES)
    r = HybridRetriever(
        FakeEmbedder(MODELS[models[0]]),
        personas=personas,
        connect=lambda p: open_persona_session(p, target=target, statement_timeout_ms=store.statement_timeout_ms),
        ef_search=store.hnsw_ef_search,
        rrf_k=rcfg.rrf_k,
        dense_candidates=rcfg.dense_candidates,
        keyword_candidates=rcfg.keyword_candidates,
    )
    try:
        for pid in sorted(personas):
            rp = next(x for x in rules.personas if x.persona_id == pid)
            for q in ("refund delayed payout", "SSO login fails", "PAY-4090", "cloud cost by service"):
                out = r.retrieve(q, pid, 10)
                assert len(out) == 10, (pid, q)
                assert all(visible(rp, docs[c.chunk_id], rules) for c in out), (pid, q)
                assert out == r.retrieve(q, pid, 10)  # deterministic
        # Fake (hash) query vectors make the dense leg noise, so only the keyword leg is meaningful:
        # the chunks containing the code that an SRE may see (RB-014, FAQ-004) must survive fusion.
        top = {c.doc_id for c in r.retrieve("PAY-4090", "sre_01", 10)}
        assert {"RB-014", "FAQ-004"} <= top
    finally:
        r.close()


# ----------------------------------------------------------------------------- T-020: F5, F6, text, accessor


class TextConn(FakeConn):
    def __init__(self) -> None:
        super().__init__()
        self.texts = {"c1": "text one", "c2": "text two"}  # c3 deliberately missing: dropped (fail closed)

    def execute(self, sql: str, params: Any = None) -> Result:
        if sql == hybrid.TEXT_SQL:
            assert self.in_tx
            self.calls.append((sql, params, self.tx))
            return Result([(i, self.texts[i]) for i in params["ids"] if i in self.texts])
        return super().execute(sql, params)


def test_keyword_candidates_upper_bound_is_keyword_max_k() -> None:
    from opsatlas.retrieval.keyword import MAX_K

    _hybrid(FakeConn(), keyword_candidates=MAX_K)
    with pytest.raises(RetrievalError, match=f"keyword_candidates must be in 1..{MAX_K}"):
        _hybrid(FakeConn(), keyword_candidates=MAX_K + 1)


def test_retrieve_with_text_same_transaction_acl_and_drops_unreadable() -> None:
    conn = TextConn()
    r, _ = _hybrid(conn)
    out = r.retrieve_with_text("refund", "sa_pay_01", 3)
    assert [(c.chunk_id, t) for c, t in out] == [("c1", "text one"), ("c2", "text two")]  # fused c1, c3, c2
    search = [(s, p, tx) for s, p, tx in conn.calls if s != COVERAGE_SQL]
    assert len({tx for _, _, tx in search}) == 1
    assert search[-1][0] == hybrid.TEXT_SQL
    p = search[-1][1]
    assert p["ids"] == ["c1", "c3", "c2"] and p["role"] == "support_agent" and p["team"] == "tm_sup_payments"
    assert "allowed_roles @> ARRAY[%(role)s]" in hybrid.TEXT_SQL
    assert [c for c, _ in out] == [c for c in r.retrieve("refund", "sa_pay_01", 3) if c.chunk_id != "c3"]


def test_retrieve_does_not_read_text_and_blank_has_none() -> None:
    conn = TextConn()
    r, _ = _hybrid(conn)
    r.retrieve("refund", "sa_pay_01", 3)
    assert r.retrieve_with_text(" ", "sa_pay_01", 3) == []
    assert not any(s == hybrid.TEXT_SQL for s, _, _ in conn.calls)


def test_retrieve_with_text_empty_fusion_skips_text_query() -> None:
    conn = TextConn()
    conn.dense_rows, conn.kw_rows = [], []  # coverage 10/10: a persona whose legs both find nothing
    r, _ = _hybrid(conn)
    assert r.retrieve_with_text("q", "sa_pay_01", 3) == []
    assert not any(s == hybrid.TEXT_SQL for s, _, _ in conn.calls)


def test_hybrid_query_cap_applies_to_both_legs_and_conns_accessor() -> None:
    conn = FakeConn()
    r, _ = _hybrid(conn, max_query_chars=3)
    r.retrieve("refund", "sa_pay_01", 3)
    kw = next(p for s, p, _ in conn.calls if s == KEYWORD_SQL["any"])
    dn = next(p for s, p, _ in conn.calls if s == DENSE_SQL)
    assert kw["q"] == "ref" and dn["q"] == to_pgvector(fake_vector("query: ref"))
    assert r.truncated_queries == 1
    assert list(r.conns) == ["sa_pay_01"]
