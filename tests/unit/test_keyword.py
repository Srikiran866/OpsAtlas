"""Keyword (FTS) retriever: SQL shape and retriever behaviour with a fake connection, then the
real query against the live store (skipped when Postgres is unreachable). Read-only."""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import psycopg
import pytest

from opsatlas.config import load_store_config
from opsatlas.ingest.acl import AccessRules, DocAttrs, visible
from opsatlas.retrieval import keyword
from opsatlas.retrieval.common import RetrievalError, RetrievedChunk, acl_params
from opsatlas.retrieval.keyword import KEYWORD_SQL, KeywordRetriever, make_keyword
from opsatlas.store.session import DbTarget, PersonaContext, load_persona_contexts, open_persona_session

from .conftest import ROLES, THRESHOLDS

SA = PersonaContext("sa_pay_01", "EMP-1001", "support_agent", "tm_sup_payments", "opsatlas_support")


# ----------------------------------------------------------------------------- SQL shape


@pytest.mark.parametrize("mode", ["any", "all"])
def test_sql_prefilter_and_order(mode: str) -> None:
    sql = " ".join(KEYWORD_SQL[mode].split())  # type: ignore[index]
    assert "allowed_roles @> ARRAY[%(role)s]::text[]" in sql
    assert "(%(role)s <> 'support_agent' OR doc_type <> 'ticket' OR owner_team = %(team)s)" in sql
    assert "ts_rank_cd(c.tsv, kq.tsq)" in sql
    assert "c.tsv @@ kq.tsq" in sql and "kq.tsq IS NOT NULL" in sql
    assert sql.endswith("ORDER BY code_hits DESC, rank DESC, chunk_id LIMIT %(k)s")


def test_any_mode_uses_fold_pattern_and_all_mode_uses_keyword_query() -> None:
    assert keyword.CODE_RE in KEYWORD_SQL["any"]
    assert "regexp_replace(%(q)s" in KEYWORD_SQL["any"] and "'\\1\\2\\3\\4'" in KEYWORD_SQL["any"]
    assert "docs.keyword_query(%(q)s)" in KEYWORD_SQL["all"]
    assert "__" not in KEYWORD_SQL["any"] + KEYWORD_SQL["all"]  # every placeholder substituted


# ----------------------------------------------------------------------------- retriever (fake conn)


class FakeConn:
    def __init__(self) -> None:
        self.calls: list[tuple[str, Any]] = []
        self.closed = False
        self.in_tx = False
        self.fail = False

    @contextmanager
    def transaction(self) -> Iterator[None]:
        self.in_tx = True
        try:
            yield
        finally:
            self.in_tx = False

    def execute(self, sql: str, params: Any = None) -> Any:
        assert self.in_tx
        self.calls.append((sql, params))
        if self.fail:
            raise psycopg.OperationalError("boom")

        class R:
            def fetchall(self) -> list[tuple[Any, ...]]:
                return [("c1", "D-1", "S", 1.2), ("c2", "D-2", "T", 0.3)]

        return R()

    def close(self) -> None:
        self.closed = True


def _kw(conn: FakeConn, match: Any = "any") -> tuple[KeywordRetriever, list[PersonaContext]]:
    opened: list[PersonaContext] = []

    def connect(p: PersonaContext) -> Any:
        opened.append(p)
        return conn

    return KeywordRetriever(personas={SA.persona_id: SA}, connect=connect, match=match), opened


def test_retrieve_passes_acl_from_persona_and_query_verbatim() -> None:
    conn = FakeConn()
    r, _ = _kw(conn)
    out = r.retrieve("PAY-4090 refund", "sa_pay_01", 7)
    assert out == [RetrievedChunk("c1", "D-1", "S", 1.2), RetrievedChunk("c2", "D-2", "T", 0.3)]
    ((sql, params),) = conn.calls
    assert sql == KEYWORD_SQL["any"]
    assert params == {"q": "PAY-4090 refund", "k": 7, "role": "support_agent", "team": "tm_sup_payments"}
    assert r.name == "keyword-fts" and r.queries == 1


def test_all_mode_name_and_sql() -> None:
    conn = FakeConn()
    r, _ = _kw(conn, "all")
    r.retrieve("q", "sa_pay_01", 1)
    assert conn.calls[0][0] == KEYWORD_SQL["all"] and r.name == "keyword-fts-all"


def test_bad_match_mode() -> None:
    with pytest.raises(RetrievalError, match="match must be"):
        _kw(FakeConn(), "phrase")


def test_blank_unknown_bad_k() -> None:
    r, opened = _kw(FakeConn())
    assert r.retrieve(" \n", "sa_pay_01", 3) == []
    with pytest.raises(RetrievalError, match="unknown persona"):
        r.retrieve("q", "nobody", 3)
    for k in (0, keyword.MAX_K + 1):
        with pytest.raises(RetrievalError, match="k must be"):
            r.retrieve("q", "sa_pay_01", k)
    assert opened == []


def test_db_error_drops_connection_and_close() -> None:
    conn = FakeConn()
    r, opened = _kw(conn)
    conn.fail = True
    with pytest.raises(psycopg.OperationalError):
        r.retrieve("q", "sa_pay_01", 3)
    assert conn.closed
    conn.fail, conn.closed = False, False
    r.retrieve("q", "sa_pay_01", 3)
    assert opened == [SA, SA]
    r.close()
    assert conn.closed


def test_satisfies_eval_protocol_and_factories() -> None:
    from eval.retriever_protocol import Retriever

    r, _ = _kw(FakeConn())
    assert isinstance(r, Retriever)
    assert callable(keyword.arctic_keyword) and callable(keyword.keyword_all)


def test_make_keyword_bad_mode() -> None:
    with pytest.raises(RetrievalError):
        make_keyword("nope", thresholds_path=THRESHOLDS, roles_path=ROLES)  # type: ignore[arg-type]


# ----------------------------------------------------------------------------- live store

TARGET = DbTarget.from_env()
OWNER = TARGET.env_user or "postgres"
CFG = load_store_config(THRESHOLDS)
PERSONAS = load_persona_contexts(ROLES)


@pytest.fixture(scope="module")
def owner() -> Iterator[psycopg.Connection[Any]]:
    try:
        conn = psycopg.connect(
            host=TARGET.host, port=TARGET.port, dbname=TARGET.dbname, user=OWNER, connect_timeout=3, autocommit=True
        )
    except psycopg.OperationalError as exc:
        pytest.skip(f"Postgres unreachable: {exc}")
    with conn:
        if conn.execute("SELECT to_regclass('docs.chunks')").fetchone() == (None,):
            pytest.skip("docs.chunks not created")
        if conn.execute("SELECT count(*) FROM docs.chunks").fetchone() == (0,):
            pytest.skip("docs.chunks empty")
        yield conn


@pytest.fixture(scope="module")
def docs(owner: psycopg.Connection[Any]) -> dict[str, DocAttrs]:
    rows = owner.execute("SELECT chunk_id, doc_id, doc_type, sensitivity, owner_team FROM docs.chunks")
    return {r[0]: DocAttrs(r[1], r[2], r[3], r[4]) for r in rows}


def _run(conn: psycopg.Connection[Any], q: str, p: PersonaContext, k: int = 1000, mode: str = "any") -> list[Any]:
    with conn.transaction():
        return conn.execute(KEYWORD_SQL[mode], {"q": q, "k": k, **acl_params(p)}).fetchall()  # type: ignore[index]


def _code_truth(owner: psycopg.Connection[Any], code: str) -> set[str]:
    """Chunks whose raw text contains the code as a whole word (case-insensitive)."""
    rows = owner.execute("SELECT chunk_id FROM docs.chunks WHERE text ~* %s", (rf"\m{code}\M",))
    return {r[0] for r in rows}


CODES = ["PAY-4090", "SHP-6611"]


@pytest.mark.parametrize("code", CODES)
@pytest.mark.parametrize("persona_id", ["sa_pay_01", "sre_01", "fin_01"])
def test_code_matches_exactly_the_chunks_containing_it(
    code: str, persona_id: str, owner: psycopg.Connection[Any], docs: dict[str, DocAttrs], rules: AccessRules
) -> None:
    if persona_id not in PERSONAS:
        pytest.skip(f"{persona_id} not in roles.yaml")
    p = PERSONAS[persona_id]
    rp = next(x for x in rules.personas if x.persona_id == persona_id)
    truth = {cid for cid in _code_truth(owner, code) if visible(rp, docs[cid], rules)}
    assert truth or persona_id == "fin_01", f"fixture: {code} should be visible to {persona_id}"
    for variant in (code, code.lower(), f"what does {code} mean?"):
        rows = _run(owner, variant, p)
        code_rows = {r[0] for r in rows if r[3] >= 1.0}  # score >= 1 <=> chunk contains a query code
        assert code_rows == truth, variant
        assert {r[0] for r in rows[: len(truth)]} == truth, variant  # code chunks ranked first
    # The joined form is one lexeme ('pay4090'): it matches exactly the same chunks, but is not
    # detected as a code (only CODE-123 is), so no code-first boost.
    assert {r[0] for r in _run(owner, code.replace("-", ""), p)} == truth


def test_unknown_code_and_neighbour_code_match_nothing(owner: psycopg.Connection[Any]) -> None:
    p = PERSONAS["sre_01"]
    assert _code_truth(owner, "PAY-4091") == set()
    assert _run(owner, "PAY-4091", p) == []  # 'pay' fragment must not OR-match payment chunks


@pytest.mark.parametrize("q", ["", "   ", "the of and a", "?!", "'", "\\", "it's a back\\slash 'quote' & | ! <->"])
def test_odd_queries_do_not_error(q: str, owner: psycopg.Connection[Any]) -> None:
    rows = _run(owner, q, PERSONAS["sre_01"], k=5)
    assert len(rows) <= 5


@pytest.mark.parametrize("persona_id", sorted(PERSONAS))
def test_prefilter_alone_enforces_acl(
    persona_id: str, owner: psycopg.Connection[Any], docs: dict[str, DocAttrs], rules: AccessRules
) -> None:
    """As the owner (RLS bypassed) the WHERE pre-filter alone must hide every invisible chunk."""
    rp = next(x for x in rules.personas if x.persona_id == persona_id)
    allowed = {cid for cid, d in docs.items() if visible(rp, d, rules)}
    for q in ("refund payout delayed", "PAY-4090 SHP-6611", "incident root cause latency", "cloud cost"):
        got = {r[0] for r in _run(owner, q, PERSONAS[persona_id])}
        assert got and got <= allowed, q


def test_ordering_deterministic_and_scores_sorted(owner: psycopg.Connection[Any]) -> None:
    p = PERSONAS["sre_01"]
    a = _run(owner, "payment refund failed retry", p, k=50)
    b = _run(owner, "payment refund failed retry", p, k=50)
    assert a == b and len(a) == 50
    keys = [(-r[3], r[0]) for r in a]
    assert keys == sorted(keys)


def test_retriever_on_persona_session_and_all_mode_is_stricter() -> None:
    try:
        r = make_keyword("any", thresholds_path=THRESHOLDS, roles_path=ROLES, target=TARGET)
        out = r.retrieve("What does PAY-4090 mean for a refund?", "sre_01", 10)
    except psycopg.OperationalError as exc:
        pytest.skip(f"Postgres unreachable: {exc}")
    r.close()
    assert out and out[0].score >= 1.0
    strict = make_keyword("all", thresholds_path=THRESHOLDS, roles_path=ROLES, target=TARGET)
    assert strict.retrieve("What does PAY-4090 mean for a refund?", "sre_01", 10) == []  # AND starves
    assert strict.retrieve("PAY-4090", "sre_01", 10)
    strict.close()


def test_persona_session_matches_owner_prefilter(owner: psycopg.Connection[Any]) -> None:
    """RLS + pre-filter on the persona login returns the same rows as the pre-filter alone."""
    for pid in ("sa_pay_01", "fin_01"):
        p = PERSONAS[pid]
        with open_persona_session(p, target=TARGET, statement_timeout_ms=CFG.statement_timeout_ms) as conn:
            got = _run(conn, "refund payout PAY-4090", p)
        assert got == _run(owner, "refund payout PAY-4090", p)


# ----------------------------------------------------------------------------- T-020: query cap, accessor


def test_long_query_truncated_to_cap_and_counted() -> None:
    conn = FakeConn()
    r = KeywordRetriever(personas={SA.persona_id: SA}, connect=lambda p: conn, max_query_chars=5)  # type: ignore[arg-type, return-value]
    r.retrieve("refund policy", "sa_pay_01", 3)
    r.retrieve("short", "sa_pay_01", 3)
    assert [p["q"] for _, p in conn.calls] == ["refun", "short"]
    assert (r.queries, r.truncated_queries) == (2, 1)
    assert list(r.conns) == ["sa_pay_01"]


def test_make_keyword_reads_query_cap_from_config() -> None:
    from opsatlas.config import load_max_query_chars

    r = make_keyword("any", thresholds_path=THRESHOLDS)
    assert r.max_query_chars == load_max_query_chars(THRESHOLDS)
    r.close()
