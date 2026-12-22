"""Integration tests for docs.chunks against the live local Postgres (T-016).

Skipped when the DB is unreachable or the ops schema (data/sql/load.sh) is not loaded.
Target: PGHOST (default /tmp/pg), PGPORT, OPSATLAS_DB (default opsatlas); owner login PGUSER
(default postgres). The fixture applies schema.sql + rls.sql (idempotent) and loads the corpus
plus planted docs; teardown reloads the corpus only (the state of build/ingest/chunks.jsonl).
"""

from collections.abc import Iterator
from dataclasses import replace
from typing import Any

import psycopg
import pytest
from psycopg import errors

from opsatlas.config import load_store_config
from opsatlas.ingest.acl import AccessRules, DocAttrs, visible
from opsatlas.ingest.chunker import Chunk
from opsatlas.ingest.run import ingest_paths, list_docs
from opsatlas.store.loader import ChunkRow, LoaderError, check_embedding_dim, init_schema, load_rows, parse_chunks
from opsatlas.store.session import (
    DbTarget,
    PersonaContext,
    SessionError,
    load_persona_contexts,
    open_persona_session,
)

from .conftest import CORPUS, PLANTED, ROLES, THRESHOLDS

TARGET = DbTarget.from_env()
OWNER = TARGET.env_user or "postgres"
CFG = load_store_config(THRESHOLDS)
PERSONAS = load_persona_contexts(ROLES)


def _owner() -> psycopg.Connection[Any]:
    return psycopg.connect(host=TARGET.host, port=TARGET.port, dbname=TARGET.dbname, user=OWNER, connect_timeout=3)


def _rows(chunks: list[Chunk]) -> list[ChunkRow]:
    import json

    return parse_chunks([json.dumps(c.to_json()) for c in chunks])


@pytest.fixture(scope="module")
def owner() -> Iterator[psycopg.Connection[Any]]:
    try:
        conn = _owner()
    except psycopg.OperationalError as exc:
        pytest.skip(f"Postgres unreachable: {exc}")
    if conn.execute("SELECT to_regprocedure('opsatlas_rls.support_team()')").fetchone() == (None,):
        conn.close()
        pytest.skip("ops DB not loaded (run data/sql/load.sh)")
    yield conn
    conn.close()


@pytest.fixture(scope="module")
def corpus_chunks(repo_cfg: Any, rules: AccessRules) -> list[Chunk]:
    return ingest_paths(list_docs(CORPUS), rules, repo_cfg)[1]


@pytest.fixture(scope="module")
def all_chunks(repo_cfg: Any, rules: AccessRules) -> list[Chunk]:
    return ingest_paths([*list_docs(CORPUS), *list_docs(PLANTED)], rules, repo_cfg)[1]


@pytest.fixture(scope="module")
def loaded(
    owner: psycopg.Connection[Any], all_chunks: list[Chunk], corpus_chunks: list[Chunk]
) -> Iterator[list[Chunk]]:
    init_schema(owner, CFG)
    check_embedding_dim(owner, CFG)
    # Loading corpus + planted changes 2 corpus chunks (FAQ-001 title, TKT-050 "Related"), which
    # resets their embeddings; keep the T-017 vectors and restore them for unchanged content.
    saved = owner.execute(
        "SELECT chunk_id, content_sha256, embedding::text, embedding_model FROM docs.chunks WHERE embedding IS NOT NULL"
    ).fetchall()
    owner.commit()
    load_rows(owner, _rows(all_chunks))
    yield all_chunks
    load_rows(owner, _rows(corpus_chunks))
    with owner.cursor() as cur:
        cur.executemany(
            "UPDATE docs.chunks SET embedding = %s::vector, embedding_model = %s "
            "WHERE chunk_id = %s AND content_sha256 = %s AND embedding IS NULL",
            [(emb, model, cid, sha) for cid, sha, emb, model in saved],
        )
    owner.commit()


def _session(persona: PersonaContext) -> psycopg.Connection[Any]:
    return open_persona_session(persona, target=TARGET, statement_timeout_ms=CFG.statement_timeout_ms)


def _expected(persona: PersonaContext, chunks: list[Chunk], rules: AccessRules) -> set[str]:
    acl_persona = next(p for p in rules.personas if p.persona_id == persona.persona_id)
    return {
        c.chunk_id
        for c in chunks
        if visible(acl_persona, DocAttrs(c.doc_id, c.doc_type, c.sensitivity, c.owner_team), rules)
    }


def test_row_count_in_expected_range(loaded: list[Chunk], owner: psycopg.Connection[Any]) -> None:
    n = owner.execute("SELECT count(*) FROM docs.chunks").fetchone()
    owner.rollback()
    assert n == (len(loaded),)
    assert 841 <= len(loaded) <= 912


@pytest.mark.parametrize("persona_id", sorted(PERSONAS))
def test_persona_sees_exactly_roles_yaml_visibility(persona_id: str, loaded: list[Chunk], rules: AccessRules) -> None:
    persona = PERSONAS[persona_id]
    expected = _expected(persona, loaded, rules)
    assert expected, "every persona sees at least the public docs"
    with _session(persona) as conn:
        got_chunks = {r[0] for r in conn.execute("SELECT chunk_id FROM docs.chunks")}
        got_docs = {r[0] for r in conn.execute("SELECT doc_id FROM docs.chunks")}
    assert got_chunks == expected
    assert got_docs == {c.doc_id for c in loaded if c.chunk_id in expected}


def test_support_ticket_rule_is_same_team_only(loaded: list[Chunk]) -> None:
    with _session(PERSONAS["sa_pay_01"]) as conn:
        teams = {r[0] for r in conn.execute("SELECT DISTINCT owner_team FROM docs.chunks WHERE doc_type = 'ticket'")}
    assert teams == {"tm_sup_payments"}
    other = {c.owner_team for c in loaded if c.doc_type == "ticket"} - teams
    assert other, "corpus has other teams' tickets (C-DOC-6), so the filter is exercised"


@pytest.mark.parametrize(
    ("user_id", "team_id"),
    [
        ("EMP-1001", "tm_sup_identity"),  # team the user is not on
        ("", ""),  # unset
        ("EMP-2001", "tm_sre"),  # non-support employee
    ],
)
def test_support_inconsistent_context_fails_closed(loaded: list[Chunk], user_id: str, team_id: str) -> None:
    with _session(PERSONAS["sa_pay_01"]) as conn:
        conn.execute(
            "SELECT set_config('app.user_id', %s, false), set_config('app.team_id', %s, false)", (user_id, team_id)
        )
        assert conn.execute("SELECT count(*) FROM docs.chunks").fetchone() == (0,)


WRITES = [
    "INSERT INTO docs.chunks (chunk_id, doc_id, seq, section, doc_type, sensitivity, owner_team, allowed_roles, "
    "version, updated_at, text, tokens, content_sha256) VALUES ('ffffffffffffffff', 'X', 0, 's', 'faq', 'public', "
    "'tm_sre', '{}', '1', '2026-01-01', 't', 1, repeat('a', 64))",
    "UPDATE docs.chunks SET text = 'x'",
    "DELETE FROM docs.chunks",
    "TRUNCATE docs.chunks",
]


@pytest.mark.parametrize("persona_id", ["sa_pay_01", "sre_01", "fin_01"])
@pytest.mark.parametrize("sql", WRITES)
def test_app_roles_cannot_write(loaded: list[Chunk], persona_id: str, sql: str) -> None:
    with _session(PERSONAS[persona_id]) as conn:
        conn.execute("BEGIN READ WRITE")  # prove the missing grant, not the read-only session default
        with pytest.raises(errors.InsufficientPrivilege):
            conn.execute(sql)
        conn.rollback()


def test_session_sets_timeout_and_context(loaded: list[Chunk]) -> None:
    with _session(PERSONAS["sre_02"]) as conn:
        row = conn.execute(
            "SELECT current_setting('statement_timeout'), current_setting('app.user_id'), "
            "current_setting('app.team_id'), current_user"
        ).fetchone()
    assert row == (f"{CFG.statement_timeout_ms // 1000}s", "EMP-2002", "tm_eng_platform", "opsatlas_sre")


def test_session_refuses_superuser(owner: psycopg.Connection[Any]) -> None:
    fake = PersonaContext("evil", "EMP-1001", "support_agent", "tm_sup_payments", OWNER)
    with pytest.raises(SessionError, match="superuser or BYPASSRLS"):
        _session(fake)


def test_rls_enabled_and_forced(owner: psycopg.Connection[Any], loaded: list[Chunk]) -> None:
    row = owner.execute(
        "SELECT relrowsecurity, relforcerowsecurity FROM pg_class WHERE oid = 'docs.chunks'::regclass"
    ).fetchone()
    grants = owner.execute(
        "SELECT grantee, privilege_type FROM information_schema.role_table_grants "
        "WHERE table_schema = 'docs' AND table_name = 'chunks' AND grantee LIKE 'opsatlas_%'"
    ).fetchall()
    owner.rollback()
    assert row == (True, True)
    assert sorted(grants) == [(r, "SELECT") for r in ("opsatlas_finance", "opsatlas_sre", "opsatlas_support")]


def test_indexes_present(owner: psycopg.Connection[Any], loaded: list[Chunk]) -> None:
    rows = dict(
        owner.execute("SELECT indexname, indexdef FROM pg_indexes WHERE schemaname = 'docs' AND tablename = 'chunks'")
    )
    owner.rollback()
    assert "USING gin (tsv)" in rows["chunks_tsv_gin"]
    assert "USING gin (allowed_roles)" in rows["chunks_allowed_roles_gin"]
    assert "USING hnsw (embedding vector_cosine_ops)" in rows["chunks_embedding_hnsw"]
    assert f"m='{CFG.hnsw_m}'" in rows["chunks_embedding_hnsw"]


@pytest.mark.parametrize(
    ("text", "query", "hit"),
    [
        ("Error PAY-4090 on capture.", "PAY-4090", True),
        ("Error PAY-4090 on capture.", "pay-4090", True),
        ("Error PAY-4090 on capture.", "PAY4090", True),
        ("Error PAY-4090 on capture.", "4090", True),
        ("Error PAY-4090 on capture.", "PAY-4091", False),
        ("Error PAY-4091 on capture.", "PAY-4090", False),
        ("Carrier code SHP-6611, retry.", "SHP-6611", True),
        ("Carrier code SHP-6611, retry.", "SHP-6612", False),
        ("See INC-0587 for details", "INC-0587", True),
        ("See INC-0587 for details", "0587", True),
        ("See INC-0587 for details", "INC-0578", False),
        ("Postmortem PM-2026-016 published", "PM-2026-016", True),
        ("Postmortem PM-2026-016 published", "PM-2026-061", False),
        ("Rotate the sso-gateway keys", "sso-gateway", True),
        ("Payments are captured", "capture", True),  # stemming still works for prose
    ],
)
def test_code_tokenisation(
    owner: psycopg.Connection[Any], loaded: list[Chunk], text: str, query: str, hit: bool
) -> None:
    row = owner.execute(
        "SELECT to_tsvector('english'::regconfig, docs.fold_codes(%s)) @@ docs.keyword_query(%s)", (text, query)
    ).fetchone()
    owner.rollback()
    assert row == (hit,)


@pytest.mark.parametrize("code", ["PAY-4090", "SHP-6611", "PM-2026-016"])
def test_codes_in_corpus_match_via_gin(owner: psycopg.Connection[Any], loaded: list[Chunk], code: str) -> None:
    expected = {c.chunk_id for c in loaded if code in c.text}
    owner.execute("SET LOCAL enable_seqscan = off")
    got = {r[0] for r in owner.execute("SELECT chunk_id FROM docs.chunks WHERE tsv @@ docs.keyword_query(%s)", (code,))}
    owner.rollback()
    assert expected and got == expected


def test_load_is_idempotent_and_change_resets_embedding(owner: psycopg.Connection[Any], loaded: list[Chunk]) -> None:
    rows = _rows(loaded)
    again = load_rows(owner, rows)
    assert (again.inserted, again.updated, again.deleted, again.unchanged) == (0, 0, 0, len(rows))

    target = rows[0]
    vec = "[" + ",".join(["0.1"] * CFG.embedding_dim) + "]"
    owner.execute(
        "UPDATE docs.chunks SET embedding = %s::vector, embedding_model = 'test' WHERE chunk_id = %s",
        (vec, target.chunk_id),
    )
    owner.commit()
    assert load_rows(owner, rows).unchanged == len(rows)
    kept = owner.execute("SELECT embedding_model FROM docs.chunks WHERE chunk_id = %s", (target.chunk_id,)).fetchone()
    owner.rollback()
    assert kept == ("test",), "unchanged chunk keeps its embedding"

    changed = [replace(target, text=target.text + " (edited)"), *rows[1:-1]]
    res = load_rows(owner, changed)
    assert (res.inserted, res.updated, res.deleted) == (0, 1, 1)
    reset = owner.execute(
        "SELECT embedding IS NULL, embedding_model FROM docs.chunks WHERE chunk_id = %s", (target.chunk_id,)
    ).fetchone()
    owner.rollback()
    assert reset == (True, None)

    restored = load_rows(owner, rows)
    assert (restored.inserted, restored.updated, restored.deleted) == (1, 1, 0)


def test_failed_load_rolls_back(owner: psycopg.Connection[Any], loaded: list[Chunk]) -> None:
    rows = _rows(loaded)
    bad = [*rows[:-1], replace(rows[-1], owner_team="tm_does_not_exist")]
    with pytest.raises(errors.ForeignKeyViolation):
        load_rows(owner, bad)
    assert owner.execute("SELECT count(*) FROM docs.chunks").fetchone() == (len(rows),)
    owner.rollback()


def test_dim_mismatch_is_refused(owner: psycopg.Connection[Any], loaded: list[Chunk]) -> None:
    with pytest.raises(LoaderError, match="re-create the table"):
        check_embedding_dim(owner, replace(CFG, embedding_dim=CFG.embedding_dim + 1))
    owner.rollback()
