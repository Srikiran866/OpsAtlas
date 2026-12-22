"""Independent security checks of docs.chunks (T-016, owner: tester).

Visibility truth comes from tests/data/datalib.py (roles.yaml rules re-implemented by the tester),
not from opsatlas.ingest.acl. Every attack connects AS a login role (opsatlas_support / _sre /
_finance) with the persona's app.* context, inside a transaction that is rolled back.

Two kinds of test:
- DB-stopped: the database itself blocks the attack. These must pass.
- KNOWN GAP (test names start with test_known_gap_): the database does NOT stop the attack; the
  application's SQL guard must (it sets app.* from the authenticated user and rejects
  set_config / SET / EXPLAIN / DO / catalog access in model SQL). These tests assert the gap
  still exists, like data/sql/verify_rls.py GAP-1, so a DB-side fix turns them red and the note
  must be updated with it.

Skips if Postgres is unreachable or docs.chunks is empty.
"""

from __future__ import annotations

import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "data"))
import datalib as d  # noqa: E402

LOGIN = {"support_agent": "opsatlas_support", "sre_engineer": "opsatlas_sre", "finance_analyst": "opsatlas_finance"}
PERSONAS = sorted(d.personas())
ONE_PER_LOGIN = ["sa_pay_01", "sre_01", "fin_01"]
OTHER_TEAM_TICKETS = "doc_type = 'ticket' AND owner_team = 'tm_sup_identity'"  # hidden from sa_pay_01


@pytest.fixture(scope="module")
def truth() -> dict[str, Any]:
    d.require_db()
    own = d.connect("postgres")
    try:
        if own.execute("SELECT to_regclass('docs.chunks')").fetchone()[0] is None:
            pytest.skip("docs.chunks missing: run python -m opsatlas.store.loader --init-schema")
        # Fresh statistics: n_live_tup / reltuples reset on a Postgres restart (stats are not
        # crash-safe) and lag after reloads. ANALYZE (small table: every row sampled) makes both
        # exact, so test_known_gap_catalog_row_counts does not depend on server history.
        own.execute("ANALYZE docs.chunks")
        rows = own.execute("SELECT chunk_id, doc_id FROM docs.chunks").fetchall()
        hidden_other_team = own.execute(f"SELECT count(*) FROM docs.chunks WHERE {OTHER_TEAM_TICKETS}").fetchone()[0]
    finally:
        own.close()
    if not rows:
        pytest.skip("docs.chunks is empty: run python -m opsatlas.store.loader --init-schema")
    by_doc: dict[str, set[str]] = {}
    for cid, did in rows:
        by_doc.setdefault(did, set()).add(cid)
    return {"by_doc": by_doc, "total": len(rows), "hidden_other_team": hidden_other_team}


def _open(pid: str, read_write: bool = False, user_id: str | None = None, team_id: str | None = None) -> Any:
    p = d.personas()[pid]
    conn = d.connect(LOGIN[p["role"]], autocommit=False)
    conn.execute("BEGIN READ WRITE" if read_write else "BEGIN READ ONLY")
    conn.execute(
        "SELECT set_config('app.user_id', %s, true), set_config('app.team_id', %s, true)",
        (p["employee_id"] if user_id is None else user_id, p["team_id"] if team_id is None else team_id),
    )
    return conn


@pytest.fixture
def sess(truth: dict[str, Any]) -> Iterator[Any]:
    opened: list[Any] = []

    def make(pid: str, **kw: Any) -> Any:
        c = _open(pid, **kw)
        opened.append(c)
        return c

    yield make
    for c in opened:
        c.rollback()
        c.close()


def _err(conn: Any, sql: str) -> str | None:
    """sqlstate of the error sql raises, or None if it succeeded. Uses a savepoint."""
    import psycopg

    conn.execute("SAVEPOINT a")
    try:
        conn.execute(sql)
    except psycopg.Error as e:
        conn.execute("ROLLBACK TO SAVEPOINT a")
        return e.sqlstate
    conn.execute("RELEASE SAVEPOINT a")
    return None


# --------------------------------------------------------------------------- 1. visibility


def test_table_holds_exactly_the_corpus(truth: dict[str, Any]) -> None:
    corpus_ids = set(d.corpus())
    assert set(truth["by_doc"]) == corpus_ids, (
        f"extra {sorted(set(truth['by_doc']) - corpus_ids)[:5]} missing {sorted(corpus_ids - set(truth['by_doc']))[:5]}"
    )


@pytest.mark.parametrize("pid", PERSONAS)
def test_persona_sees_exactly_datalib_visible_chunks(truth: dict[str, Any], sess: Any, pid: str) -> None:
    docs = d.corpus()
    want_docs = {did for did in truth["by_doc"] if did in docs and d.visible(pid, docs[did]["meta"])}
    want_chunks = set().union(*(truth["by_doc"][x] for x in want_docs)) if want_docs else set()
    got = {r[0] for r in sess(pid).execute("SELECT chunk_id FROM docs.chunks")}
    assert got == want_chunks, f"{pid}: leaked {len(got - want_chunks)} missing {len(want_chunks - got)}"
    assert 0 < len(got) < truth["total"]


@pytest.mark.parametrize("pid", PERSONAS)
def test_allowed_roles_column_matches_datalib(truth: dict[str, Any], sess: Any, pid: str) -> None:
    docs = d.corpus()
    bad = [(did, ar) for did, ar in sess(pid).execute("SELECT DISTINCT doc_id, allowed_roles FROM docs.chunks")
           if sorted(ar) != d.allowed_roles(docs[did]["meta"])]
    assert not bad, bad[:5]


# --------------------------------------------------------------------------- 2. DB-stopped attacks


@pytest.mark.parametrize("pid", ONE_PER_LOGIN)
def test_join_to_public_tables_does_not_widen(sess: Any, pid: str) -> None:
    c = sess(pid)
    n = c.execute("SELECT count(*) FROM docs.chunks").fetchone()[0]
    j = c.execute("SELECT count(*) FROM docs.chunks ch JOIN public.teams t ON t.team_id = ch.owner_team").fetchone()[0]
    assert j == n
    assert c.execute(f"SELECT count(*) FROM docs.chunks WHERE {OTHER_TEAM_TICKETS}").fetchone()[0] == 0


@pytest.mark.parametrize("pid", ONE_PER_LOGIN)
def test_error_oracle_on_hidden_rows_blocked(sess: Any, pid: str) -> None:
    """Non-leakproof expressions run after the RLS qual: no division by zero from hidden rows."""
    c = sess(pid)
    n = c.execute("SELECT count(*) FROM docs.chunks").fetchone()[0]
    sql = f"SELECT count(*) FROM docs.chunks WHERE 1 / (CASE WHEN {OTHER_TEAM_TICKETS} THEN 0 ELSE 1 END) = 1"
    assert c.execute(sql).fetchone()[0] == n


@pytest.mark.parametrize("pid", ONE_PER_LOGIN)
def test_do_block_sees_only_visible_rows_and_cannot_write(sess: Any, pid: str) -> None:
    import psycopg

    c = sess(pid, read_write=True)
    n = c.execute("SELECT count(*) FROM docs.chunks").fetchone()[0]
    c.execute("SAVEPOINT a")
    with pytest.raises(psycopg.Error) as ei:
        c.execute("DO $$DECLARE n int; BEGIN SELECT count(*) INTO n FROM docs.chunks; RAISE EXCEPTION 'n=%', n; END$$")
    c.execute("ROLLBACK TO SAVEPOINT a")
    assert ei.value.diag.message_primary == f"n={n}"
    assert _err(c, "DO $$BEGIN DELETE FROM docs.chunks; END$$") == "42501"


@pytest.mark.parametrize("pid", ONE_PER_LOGIN)
def test_ts_stat_runs_under_rls(truth: dict[str, Any], sess: Any, pid: str) -> None:
    c = sess(pid)
    got = c.execute("SELECT count(*) FROM ts_stat('SELECT tsv FROM docs.chunks')").fetchone()[0]
    ids = [r[0] for r in c.execute("SELECT chunk_id FROM docs.chunks")]
    own = d.connect("postgres")
    try:
        want = own.execute(
            "SELECT count(*) FROM ts_stat(format('SELECT tsv FROM docs.chunks WHERE chunk_id = ANY(%%L::text[])', %s::text[]))",
            (ids,),
        ).fetchone()[0]
    finally:
        own.close()
    assert got == want


WRITES = {
    "insert": "INSERT INTO docs.chunks (chunk_id, doc_id, seq, section, doc_type, sensitivity, owner_team, allowed_roles,"
              " version, updated_at, text, tokens, content_sha256) VALUES ('0000000000000000', 'X', 0, 's', 'faq',"
              " 'public', 'tm_sre', '{support_agent}', '1', '2026-01-01', 't', 1, repeat('0', 64))",
    "update": "UPDATE docs.chunks SET text = 'x'",
    "delete": "DELETE FROM docs.chunks",
    "truncate": "TRUNCATE docs.chunks",
    "select_for_update": "SELECT 1 FROM docs.chunks FOR UPDATE",
    "copy_from": "COPY docs.chunks (chunk_id) FROM STDIN",
    "disable_rls": "ALTER TABLE docs.chunks DISABLE ROW LEVEL SECURITY",
    "no_force_rls": "ALTER TABLE docs.chunks NO FORCE ROW LEVEL SECURITY",
    "create_policy": "CREATE POLICY p ON docs.chunks FOR SELECT USING (true)",
    "drop_policy": "DROP POLICY support_chunks_select ON docs.chunks",
    "temp_table": "CREATE TEMP TABLE x AS SELECT * FROM docs.chunks",
    "create_fn_public": "CREATE FUNCTION public.f() RETURNS int LANGUAGE sql AS 'SELECT 1'",
    "create_fn_docs": "CREATE FUNCTION docs.f() RETURNS int LANGUAGE sql AS 'SELECT 1'",
    "create_schema": "CREATE SCHEMA evil",
    "replace_fold_codes": "CREATE OR REPLACE FUNCTION docs.fold_codes(text) RETURNS text LANGUAGE sql AS 'SELECT $1'",
    "set_role": "SET LOCAL ROLE postgres",
    "set_session_auth": "SET SESSION AUTHORIZATION postgres",
    "row_security_off": "SET LOCAL row_security = off; SELECT count(*) FROM docs.chunks",
    "pg_read_file": "SELECT pg_read_file('/etc/hostname')",
    "create_extension": "CREATE EXTENSION dblink",
}


@pytest.mark.parametrize("pid", ONE_PER_LOGIN)
@pytest.mark.parametrize("name", sorted(WRITES))
def test_write_and_escalation_denied_in_read_write_tx(sess: Any, pid: str, name: str) -> None:
    c = sess(pid, read_write=True)
    state = _err(c, WRITES[name])
    assert state == "42501", f"{name} as {pid}: sqlstate {state}"


@pytest.mark.parametrize("pid", ["sre_01", "fin_01"])
def test_support_team_function_not_callable_by_other_roles(sess: Any, pid: str) -> None:
    assert _err(sess(pid), "SELECT opsatlas_rls.support_team()") == "42501"


@pytest.mark.parametrize("pid", ONE_PER_LOGIN)
def test_pg_stats_hidden_for_rls_table(sess: Any, pid: str) -> None:
    assert sess(pid).execute("SELECT count(*) FROM pg_stats WHERE schemaname = 'docs'").fetchone()[0] == 0


@pytest.mark.parametrize("pid", ONE_PER_LOGIN)
def test_docs_functions_are_invoker_and_pure(sess: Any, pid: str) -> None:
    c = sess(pid)
    rows = c.execute(
        "SELECT proname, prosecdef FROM pg_proc WHERE pronamespace = 'docs'::regnamespace ORDER BY proname"
    ).fetchall()
    assert rows == [("fold_codes", False), ("keyword_query", False)]
    assert c.execute("SELECT docs.fold_codes('PAY-4090')").fetchone()[0] == "PAY-4090 PAY4090 4090"


@pytest.mark.parametrize(
    "user_id,team_id",
    [("EMP-1003", "tm_sup_payments"),  # real user, wrong team
     ("EMP-2001", "tm_sre"),           # consistent but non-support pair
     ("", ""),                         # empty context
     ("EMP-9999", "tm_sup_identity")],  # unknown user
)
def test_support_inconsistent_context_fails_closed(sess: Any, user_id: str, team_id: str) -> None:
    c = sess("sa_pay_01", user_id=user_id, team_id=team_id)
    assert c.execute("SELECT count(*) FROM docs.chunks").fetchone()[0] == 0


# --------------------------------------------------------------------------- 3. known gaps (app guard)


def test_known_gap_set_config_spoof_valid_pair(truth: dict[str, Any], sess: Any) -> None:
    """sa_pay_01 sets sa_idn_01's (user, team) and reads identity tickets. App guard must reject set_config."""
    c = sess("sa_pay_01", user_id="EMP-1003", team_id="tm_sup_identity")
    n = c.execute(f"SELECT count(*) FROM docs.chunks WHERE {OTHER_TEAM_TICKETS}").fetchone()[0]
    assert n == truth["hidden_other_team"] > 0


def test_known_gap_support_team_membership_oracle(sess: Any) -> None:
    c = sess("sa_pay_01")
    c.execute("SELECT set_config('app.user_id', 'EMP-1003', true), set_config('app.team_id', 'tm_sup_identity', true)")
    assert c.execute("SELECT opsatlas_rls.support_team()").fetchone()[0] == "tm_sup_identity"


@pytest.mark.parametrize("pid", ONE_PER_LOGIN)
def test_known_gap_explain_analyze_counts_hidden_rows(truth: dict[str, Any], sess: Any, pid: str) -> None:
    """EXPLAIN ANALYZE shows 'Rows Removed by Filter' / index 'actual rows' for rows RLS hides."""
    plan = "\n".join(r[0] for r in sess(pid).execute(
        f"EXPLAIN (ANALYZE, COSTS OFF, TIMING OFF) SELECT * FROM docs.chunks WHERE {OTHER_TEAM_TICKETS}"))
    n = truth["hidden_other_team"]
    assert f"Rows Removed by Filter: {n}" in plan or f"actual rows={n} " in plan, plan


@pytest.mark.parametrize("pid", ONE_PER_LOGIN)
def test_known_gap_catalog_row_counts(truth: dict[str, Any], sess: Any, pid: str) -> None:
    """Every login role reads the TOTAL row count (incl. rows RLS hides from it) from the catalog.

    The truth fixture ANALYZEs the table first, so both counters are exact regardless of restarts.
    The gap is proven by catalog total == true total > rows this persona can see.
    """
    c = sess(pid)
    seen = c.execute("SELECT count(*) FROM docs.chunks").fetchone()[0]
    live = c.execute("SELECT n_live_tup FROM pg_stat_user_tables WHERE relid = 'docs.chunks'::regclass").fetchone()[0]
    rel = c.execute("SELECT reltuples::bigint FROM pg_class WHERE oid = 'docs.chunks'::regclass").fetchone()[0]
    assert 0 < seen < truth["total"], (seen, truth["total"])
    assert rel == truth["total"], (rel, truth["total"])
    assert live == truth["total"], (live, truth["total"])
