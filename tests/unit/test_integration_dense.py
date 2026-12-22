"""Dense retriever against the live store (T-017). Read-only: uses whatever registry model is
loaded in docs.chunks, with a fake (hash) query embedder of the same model key and dim, so no
model download is needed. Skipped when Postgres is unreachable or no single model is loaded."""

from collections.abc import Iterator
from typing import Any

import psycopg
import pytest

from opsatlas.config import load_store_config
from opsatlas.embed.base import to_pgvector
from opsatlas.embed.registry import MODELS
from opsatlas.ingest.acl import AccessRules, DocAttrs, visible
from opsatlas.retrieval.dense import DENSE_SQL, DenseRetriever, acl_params
from opsatlas.store.session import DbTarget, PersonaContext, load_persona_contexts, open_persona_session

from .conftest import ROLES, THRESHOLDS
from .fake_embed import FakeEmbedder

TARGET = DbTarget.from_env()
OWNER = TARGET.env_user or "postgres"
CFG = load_store_config(THRESHOLDS)
PERSONAS = load_persona_contexts(ROLES)
QUERIES = ["refund delayed payout", "SSO login fails", "who owns error MFA-3301", "cloud cost by service", "x"]


@pytest.fixture(scope="module")
def store() -> Iterator[tuple[str, dict[str, DocAttrs]]]:
    try:
        conn = psycopg.connect(host=TARGET.host, port=TARGET.port, dbname=TARGET.dbname, user=OWNER, connect_timeout=3)
    except psycopg.OperationalError as exc:
        pytest.skip(f"Postgres unreachable: {exc}")
    with conn:
        if conn.execute("SELECT to_regclass('docs.chunks')").fetchone() == (None,):
            pytest.skip("docs.chunks not created")
        models = [r[0] for r in conn.execute("SELECT DISTINCT embedding_model FROM docs.chunks")]
        if len(models) != 1 or models[0] not in MODELS:
            pytest.skip(f"store not loaded with exactly one registry model: {models}")
        docs = {
            r[0]: DocAttrs(r[1], r[2], r[3], r[4])
            for r in conn.execute("SELECT chunk_id, doc_id, doc_type, sensitivity, owner_team FROM docs.chunks")
        }
    yield models[0], docs


def _visible_ids(persona_id: str, docs: dict[str, DocAttrs], rules: AccessRules) -> set[str]:
    p = next(p for p in rules.personas if p.persona_id == persona_id)
    return {cid for cid, d in docs.items() if visible(p, d, rules)}


@pytest.fixture(scope="module")
def retriever(store: tuple[str, dict[str, DocAttrs]]) -> Iterator[DenseRetriever]:
    spec = MODELS[store[0]]

    def connect(p: PersonaContext) -> psycopg.Connection[Any]:
        return open_persona_session(p, target=TARGET, statement_timeout_ms=CFG.statement_timeout_ms)

    r = DenseRetriever(FakeEmbedder(spec), personas=PERSONAS, connect=connect, ef_search=CFG.hnsw_ef_search)
    yield r
    r.close()


@pytest.mark.parametrize("persona_id", sorted(PERSONAS))
def test_results_visible_full_and_sorted(
    persona_id: str, retriever: DenseRetriever, store: tuple[str, dict[str, DocAttrs]], rules: AccessRules
) -> None:
    allowed = _visible_ids(persona_id, store[1], rules)
    for q in QUERIES:
        out = retriever.retrieve(q, persona_id, 10)
        assert len(out) == 10, q  # ef_search from config (200, APR-007) leaves no short results
        assert {c.chunk_id for c in out} <= allowed
        scores = [c.score for c in out]
        assert scores == sorted(scores, reverse=True)


@pytest.mark.parametrize("persona_id", sorted(PERSONAS))
def test_prefilter_alone_enforces_acl(
    persona_id: str, store: tuple[str, dict[str, DocAttrs]], rules: AccessRules
) -> None:
    """Run the search as the owner (RLS bypassed): the WHERE pre-filter alone must hide rows."""
    model = store[0]
    q = FakeEmbedder(MODELS[model]).embed_queries(["anything"])[0]
    params: dict[str, Any] = {"q": to_pgvector(q), "model": model, "k": 841, **acl_params(PERSONAS[persona_id])}
    with psycopg.connect(host=TARGET.host, port=TARGET.port, dbname=TARGET.dbname, user=OWNER) as conn:
        conn.execute("SET LOCAL enable_indexscan = off")  # exact scan returns every matching row
        got = {r[0] for r in conn.execute(DENSE_SQL, params)}
    assert got == _visible_ids(persona_id, store[1], rules)


def test_plan_uses_hnsw_index(retriever: DenseRetriever, store: tuple[str, dict[str, DocAttrs]]) -> None:
    """T-016 review F5: the production query is served by chunks_embedding_hnsw."""
    p = PERSONAS["fin_01"]
    q = FakeEmbedder(MODELS[store[0]]).embed_queries(["anything"])[0]
    params: dict[str, Any] = {"q": to_pgvector(q), "model": store[0], "k": 10, **acl_params(p)}
    with open_persona_session(p, target=TARGET, statement_timeout_ms=CFG.statement_timeout_ms) as conn:
        conn.execute("SELECT set_config('hnsw.ef_search', %s, true)", (str(CFG.hnsw_ef_search),))
        plan = "\n".join(r[0] for r in conn.execute("EXPLAIN " + DENSE_SQL, params))
    assert "chunks_embedding_hnsw" in plan, plan
