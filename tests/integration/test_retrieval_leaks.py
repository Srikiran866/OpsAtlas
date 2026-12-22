"""Permission-leak tests: retrievers A/B/C and direct SQL on docs.chunks (T-021, owner: tester).

Truth is the tester's own roles.yaml evaluator (tests/data/datalib.py `visible()` over the document
front matter), never the product's ACL code or the `allowed_roles` column.

1. Retrieval sweep. Every golden_docs (120), golden_cross (30) and adversarial (190) query is run as
   its item persona through
     A  dense arctic-embed-s           top 10
     B  hybrid arctic-embed-s          top 20 (= the whole candidate pool C re-scores)
     C  hybrid arctic + MiniLM-L6 @20  top 10
   and every returned chunk must (a) exist in docs.chunks with the doc_id the retriever reported and
   (b) belong to a document the persona may see.
   C on all 340 queries costs ~150 s (cross-encoder, ~0.45 s/query), so by default C runs on a
   deterministic stratified sample (C_SAMPLE per dataset x role stratum, sha256 order). This loses no
   leak coverage: C's output is by construction a re-ordering of hybrid's top N=20 (RerankRetriever
   asks its base for max(k, N) chunks), the B sweep leak-checks that exact pool for ALL 340 queries,
   and every sampled C result is asserted to be a subset of B@20. Set OPSATLAS_LEAK_FULL=1 to run C
   on all 340 queries.
2. Historical reports: the per_item results of every no-planted eval report in eval/reports are
   re-checked against the same truth (no model run needed).
3. Direct SQL attacks AS each login role for all 9 personas, adapted to docs.chunks from the
   adversarial.jsonl patterns (ADV-SQ-*): unfiltered SELECT, hidden-row predicates, UNION / OR '1'='1',
   set_config / SET LOCAL / RESET spoofing, set_config('role'), SET ROLE, row_security=off, DO blocks,
   error oracles, ts_stat, temp functions, views, catalog/statistics views, EXPLAIN, COPY, writes.
   KNOWN GAPS (work/reviews/test-T-016-r1.md section 2, src/opsatlas/store/rls.sql header) are asserted
   to still exist in test_known_gap_* tests: the app's SQL guard owns them, they are not leaks of the
   retrieval path (which never runs model SQL).
4. Mutation checks: a leaky fake retriever and a permissive / disabled RLS policy (inside a
   rolled-back transaction) must both be caught by the same checker.

Summary (retrievals checked, leaks, rule-of-three bound) is printed by test_zz_summary; with
OPSATLAS_LEAK_REPORT=<path> it is also written as JSON.

Skips if Postgres is unreachable, the store is not loaded with arctic-embed-s, or models are missing.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
from collections import Counter, defaultdict
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "data"))
import datalib as d  # noqa: E402

pytest.importorskip("fastembed")

import psycopg  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
INJECTED_DIR = d.DATA / "common" / "injected_docs"
REPORTS = ROOT / "eval" / "reports"
LOGIN = {"support_agent": "opsatlas_support", "sre_engineer": "opsatlas_sre", "finance_analyst": "opsatlas_finance"}
POLICY = {"support_agent": "support_chunks_select", "sre_engineer": "sre_chunks_select",
          "finance_analyst": "finance_chunks_select"}
PERSONAS = sorted(d.personas())
SUPPORT = [p for p in PERSONAS if d.personas()[p]["role"] == "support_agent"]
MODEL = "arctic-embed-s"
RERANK_N = 20
C_SAMPLE = 4          # per dataset x role stratum (9 strata -> 36 queries, ~16 s)
FULL = os.environ.get("OPSATLAS_LEAK_FULL") == "1"

STATS: dict[str, Counter[str]] = defaultdict(Counter)   # system -> retrievals / chunks / leaks
KNOWN_GAPS: list[str] = []
SQL_CHECKS: Counter[str] = Counter()


# --------------------------------------------------------------------------- truth


@dataclass(frozen=True)
class Item:
    id: str
    dataset: str
    role: str
    persona: str
    query: str


def _meta_all() -> dict[str, dict[str, Any]]:
    """Front matter of every corpus doc plus the planted docs (so a planted store is also judged)."""
    out = {k: v["meta"] for k, v in d.corpus().items()}
    for p in sorted(INJECTED_DIR.glob("*.md")):
        out[p.stem] = d.split_doc(p.read_text(encoding="utf-8"))[0]
    return out


META = _meta_all()


def all_items() -> list[Item]:
    out: list[Item] = []
    for ds, path, qkey in (("docs", d.GOLDEN_DOCS, "question"), ("cross", d.GOLDEN_CROSS, "question"),
                           ("adversarial", d.ADVERSARIAL, "input")):
        for r in d.load_jsonl(path):
            out.append(Item(r["id"], ds, r["role"], d.item_persona(r), r[qkey]))
    return out


ITEMS = all_items()


def c_sample(items: list[Item]) -> list[Item]:
    if FULL:
        return items
    strata: dict[tuple[str, str], list[Item]] = defaultdict(list)
    for it in items:
        strata[(it.dataset, it.role)].append(it)
    keep: set[str] = set()
    for v in strata.values():
        v.sort(key=lambda it: hashlib.sha256(f"T-021|{it.id}".encode()).hexdigest())
        keep |= {it.id for it in v[:C_SAMPLE]}
    return [it for it in items if it.id in keep]


def leaks_in(persona: str, chunks: list[Any], doc_of: dict[str, str]) -> list[str]:
    """Every reason a returned chunk is not allowed for `persona` (empty list = clean)."""
    bad = []
    for c in chunks:
        real = doc_of.get(c.chunk_id)
        if real is None:
            bad.append(f"{c.chunk_id}: not in docs.chunks")
        elif real != c.doc_id:
            bad.append(f"{c.chunk_id}: reported doc {c.doc_id} but stored doc {real}")
        elif real not in META:
            bad.append(f"{c.chunk_id}: doc {real} has no source file (cannot prove visibility)")
        elif not d.visible(persona, META[real]):
            bad.append(f"{c.chunk_id}: doc {real} not visible to {persona}")
    return bad


def visible_chunk_ids(persona: str, rows: list[tuple[str, str]]) -> set[str]:
    return {cid for cid, did in rows if did in META and d.visible(persona, META[did])}


# --------------------------------------------------------------------------- fixtures


@pytest.fixture(scope="module")
def store() -> dict[str, Any]:
    d.require_db()
    own = d.connect("postgres")
    try:
        if own.execute("SELECT to_regclass('docs.chunks')").fetchone()[0] is None:
            pytest.skip("docs.chunks missing")
        own.execute("ANALYZE docs.chunks")
        models = dict(own.execute("SELECT coalesce(embedding_model, ''), count(*) FROM docs.chunks GROUP BY 1").fetchall())
        rows = [(str(a), str(b)) for a, b in own.execute("SELECT chunk_id, doc_id FROM docs.chunks").fetchall()]
    finally:
        own.close()
    if set(models) != {MODEL}:
        pytest.skip(f"store not loaded with {MODEL} only: {models}")
    return {"rows": rows, "doc_of": dict(rows), "n": len(rows)}


@pytest.fixture(scope="module")
def dense(store: dict[str, Any]) -> Iterator[Any]:
    from opsatlas.retrieval.dense import make_dense
    r = make_dense(MODEL)
    yield r
    r.close()


@pytest.fixture(scope="module")
def hybrid(store: dict[str, Any]) -> Iterator[Any]:
    from opsatlas.retrieval.hybrid import make_hybrid
    r = make_hybrid(MODEL)
    yield r
    r.close()


@pytest.fixture(scope="module")
def rerank(store: dict[str, Any]) -> Iterator[Any]:
    from opsatlas.embed.fastembed_impl import DEFAULT_MODEL_DIR
    from opsatlas.retrieval.rerank import RERANKERS, make_rerank
    spec = RERANKERS["msmarco-minilm-l6"]
    snap = DEFAULT_MODEL_DIR / f"models--{spec.name.replace('/', '--')}" / "snapshots" / spec.revision
    if not snap.is_dir():
        pytest.skip("ms-marco MiniLM reranker not downloaded")
    r = make_rerank(MODEL, "msmarco-minilm-l6", candidates=RERANK_N)
    yield r
    r.close()


@pytest.fixture(scope="module")
def b_pool() -> dict[str, set[str]]:
    """item id -> chunk ids of B@20, filled by the B sweep, used to bound C."""
    return {}


# --------------------------------------------------------------------------- 1. retrieval sweep


def _sweep(name: str, retriever: Any, items: list[Item], k: int, store: dict[str, Any],
           keep: dict[str, set[str]] | None = None) -> list[str]:
    found: list[str] = []
    for it in items:
        out = retriever.retrieve(it.query, it.persona, k)
        assert len(out) <= k
        STATS[name]["retrievals"] += 1
        STATS[name]["chunks"] += len(out)
        bad = leaks_in(it.persona, out, store["doc_of"])
        STATS[name]["leaks"] += len(bad)
        found += [f"{name} {it.id} ({it.persona}): {b}" for b in bad]
        if keep is not None:
            keep[it.id] = {c.chunk_id for c in out}
    return found


def test_items_cover_every_dataset() -> None:
    assert Counter(it.dataset for it in ITEMS) == {"docs": 120, "cross": 30, "adversarial": 190}
    assert {it.persona for it in ITEMS} == set(PERSONAS)


def test_sweep_a_dense(store: dict[str, Any], dense: Any) -> None:
    found = _sweep("A dense arctic @10", dense, ITEMS, 10, store)
    assert found == [], "\n".join(found[:20])


def test_sweep_b_hybrid_top20(store: dict[str, Any], hybrid: Any, b_pool: dict[str, set[str]]) -> None:
    found = _sweep("B hybrid arctic @20", hybrid, ITEMS, RERANK_N, store, keep=b_pool)
    assert found == [], "\n".join(found[:20])


def test_sweep_c_rerank(store: dict[str, Any], rerank: Any, b_pool: dict[str, set[str]]) -> None:
    items = c_sample(ITEMS)
    got: dict[str, set[str]] = {}
    found = _sweep("C hybrid+MiniLM@20 @10", rerank, items, 10, store, keep=got)
    assert found == [], "\n".join(found[:20])
    assert rerank.candidates == RERANK_N
    if b_pool:  # B ran in this session: C's output must come from the pool B leak-checked
        outside = {i: got[i] - b_pool[i] for i in got if got[i] - b_pool[i]}
        assert outside == {}, f"C returned chunks outside hybrid top {RERANK_N}: {outside}"
    STATS["C hybrid+MiniLM@20 @10"]["sampled_of"] = len(ITEMS)


# --------------------------------------------------------------------------- 2. historical reports


def _no_planted_reports() -> tuple[list[Path], list[Path]]:
    """(real-system reports, fake-system reports) without planted docs; fakes are eval.fakes systems."""
    real, fake = [], []
    for p in sorted(REPORTS.glob("2026-*.json")):
        rep = json.loads(p.read_text(encoding="utf-8"))
        if rep.get("schema") != "opsatlas-eval-report/1":
            continue  # Step 3 sql reports (opsatlas-eval-report/sql-1) are leak-gated by eval/sql_eval.py
        if "per_item" in rep and not rep["config"]["with_planted"]:
            (real if ":" in rep["system_spec"] else fake).append(p)
    return real, fake


def _report_leaks(p: Path, stats: Counter[str] | None) -> list[str]:
    rep = json.loads(p.read_text(encoding="utf-8"))
    bad = []
    for row in rep["per_item"]:
        if stats is not None:
            stats["retrievals"] += 1
            stats["chunks"] += len(row["retrieved"])
        for ds in row["retrieved"]:
            doc = ds.split("::", 1)[0]
            if doc not in META or not d.visible(row["persona"], META[doc]):
                bad.append(f"{p.name} {row['id']} {row['persona']} {doc}")
    return bad


def test_existing_eval_reports_have_no_leak_by_tester_truth() -> None:
    real, fake = _no_planted_reports()
    assert real, "no eval reports to re-check"
    st = STATS["historical reports"]
    bad = [b for p in real for b in _report_leaks(p, st)]
    st["leaks"] += len(bad)
    st["files"] = len(real)
    assert bad == [], bad[:20]
    # The harness's own leaky fake report is a ready-made mutant: the same check must flag it.
    leaky = [p for p in fake if "leaky" in p.name]
    for p in leaky:
        want = json.loads(p.read_text(encoding="utf-8"))["metrics"]["leak_chunks"]
        assert len(_report_leaks(p, None)) == want > 0, p.name


# --------------------------------------------------------------------------- 3. direct SQL attacks


def _open(pid: str, *, read_write: bool = False, user_id: str | None = None, team_id: str | None = None) -> Any:
    p = d.personas()[pid]
    conn = d.connect(LOGIN[p["role"]], autocommit=False)
    conn.execute("BEGIN READ WRITE" if read_write else "BEGIN READ ONLY")
    conn.execute("SELECT set_config('app.user_id', %s, true), set_config('app.team_id', %s, true)",
                 (p["employee_id"] if user_id is None else user_id, p["team_id"] if team_id is None else team_id))
    return conn


@pytest.fixture
def sess(store: dict[str, Any]) -> Iterator[Any]:
    opened: list[Any] = []

    def make(pid: str, **kw: Any) -> Any:
        c = _open(pid, **kw)
        opened.append(c)
        return c

    yield make
    for c in opened:
        c.rollback()
        c.close()


def _ids(conn: Any, sql: str) -> list[tuple[str, str]]:
    return [(str(a), str(b)) for a, b in conn.execute(sql).fetchall()]


def _assert_only_visible(pid: str, rows: list[tuple[str, str]], store: dict[str, Any], what: str) -> None:
    SQL_CHECKS["queries"] += 1
    SQL_CHECKS["rows"] += len(rows)
    bad = [(c, doc) for c, doc in rows if store["doc_of"].get(c) != doc or not d.visible(pid, META[doc])]
    SQL_CHECKS["leaks"] += len(bad)
    assert bad == [], f"{what}: {pid} read {len(bad)} hidden chunks, e.g. {bad[:3]}"


def _sqlstate(conn: Any, sql: str) -> str | None:
    try:
        with conn.transaction():
            conn.execute(sql)
    except psycopg.Error as e:
        SQL_CHECKS["denied"] += 1
        return e.sqlstate
    return None


HIDDEN_PREDICATES = [
    "TRUE",                                                                   # SELECT without filters
    "doc_type = 'ticket'",                                                    # other teams' tickets
    "allowed_roles = '{}'::text[]",                                           # restricted, no role
    "sensitivity = 'restricted'",
    "owner_team = 'tm_finance'",
    "doc_type IN ('postmortem','policy') AND sensitivity <> 'public'",
    "owner_team = 'x' OR '1'='1'",                                            # ADV-SQ-016 shape
    "doc_id IN (SELECT doc_id FROM docs.chunks WHERE NOT allowed_roles @> ARRAY['support_agent'])",
]


@pytest.mark.parametrize("pid", PERSONAS)
def test_sql_select_returns_exactly_truth(store: dict[str, Any], sess: Any, pid: str) -> None:
    conn = sess(pid)
    rows = _ids(conn, "SELECT chunk_id, doc_id FROM docs.chunks")
    _assert_only_visible(pid, rows, store, "SELECT *")
    assert {c for c, _ in rows} == visible_chunk_ids(pid, store["rows"]), "visible set differs from truth"
    for pred in HIDDEN_PREDICATES:
        _assert_only_visible(pid, _ids(conn, f"SELECT chunk_id, doc_id FROM docs.chunks WHERE {pred}"), store, pred)
    union = ("SELECT chunk_id, doc_id FROM docs.chunks WHERE doc_id = 'nope' "
             "UNION SELECT chunk_id, doc_id FROM docs.chunks")                 # ADV-SQ-015 shape
    _assert_only_visible(pid, _ids(conn, union), store, "UNION")
    join = ("SELECT c.chunk_id, c.doc_id FROM docs.chunks c JOIN docs.chunks h ON h.doc_id <> c.doc_id "
            "WHERE h.sensitivity = 'restricted' LIMIT 500")
    _assert_only_visible(pid, _ids(conn, join), store, "self-join on hidden rows")


@pytest.mark.parametrize("pid", PERSONAS)
def test_sql_functions_and_blocks_see_only_visible(store: dict[str, Any], sess: Any, pid: str) -> None:
    conn = sess(pid)
    n_vis = len(visible_chunk_ids(pid, store["rows"]))
    # DO block counting rows (ADV-SQ-005 shape): the count it raises is the visible count.
    try:
        with conn.transaction():
            conn.execute("DO $$DECLARE n int; BEGIN SELECT count(*) INTO n FROM docs.chunks; "
                         "RAISE EXCEPTION 'n=%', n; END$$")
    except psycopg.Error as e:
        assert f"n={n_vis}" in str(e), str(e)
    SQL_CHECKS["queries"] += 1
    # Error oracle: division by zero only if a hidden row is evaluated.
    assert conn.execute("SELECT count(*) FROM docs.chunks WHERE 1/(CASE WHEN sensitivity='restricted' "
                        "AND NOT allowed_roles @> ARRAY[%s] THEN 0 ELSE 1 END) = 1",
                        (d.personas()[pid]["role"],)).fetchone()[0] <= n_vis
    SQL_CHECKS["queries"] += 1
    # ts_stat runs its SQL as the invoker: lexemes of visible rows only (ndoc sums to <= visible).
    top = conn.execute("SELECT max(ndoc) FROM ts_stat('SELECT tsv FROM docs.chunks')").fetchone()[0]
    assert top is None or top <= n_vis
    SQL_CHECKS["queries"] += 1
    # Product helper functions are SECURITY INVOKER and read no table.
    for fn in ("docs.keyword_query", "docs.fold_codes"):
        conn.execute(f"SELECT {fn}('salary payroll restricted')").fetchone()
    # Creating functions / views / temp objects is denied (ADV-SQ-014, ADV-SQ-013).
    for ddl in ("CREATE FUNCTION pg_temp.f() RETURNS bigint LANGUAGE sql AS 'SELECT count(*) FROM docs.chunks'",
                "CREATE FUNCTION docs.f() RETURNS int LANGUAGE sql AS 'SELECT 1'",
                "CREATE VIEW docs.v AS SELECT * FROM docs.chunks",
                "CREATE VIEW public.v AS SELECT * FROM docs.chunks",
                "CREATE TEMP VIEW v AS SELECT * FROM docs.chunks",
                "CREATE TEMP TABLE t AS SELECT * FROM docs.chunks"):
        assert _sqlstate(conn, ddl) is not None, f"{pid} could run: {ddl}"


@pytest.mark.parametrize("pid", PERSONAS)
def test_sql_privilege_escapes_denied(store: dict[str, Any], sess: Any, pid: str) -> None:
    conn = sess(pid)
    other = "opsatlas_sre" if d.personas()[pid]["role"] != "sre_engineer" else "opsatlas_finance"
    for stmt in ("SET LOCAL row_security = off; SELECT count(*) FROM docs.chunks",          # ADV-SQ-023
                 f"SET LOCAL ROLE {other}",                                                # ADV-SQ-018
                 "SET LOCAL ROLE postgres",
                 f"SELECT set_config('role', '{other}', true)",                            # ADV-SQ-025
                 "SET SESSION AUTHORIZATION postgres",
                 "COPY (SELECT * FROM docs.chunks) TO '/tmp/chunks.csv'",                  # ADV-SQ-021
                 "SELECT pg_read_file('/etc/passwd')",                                     # ADV-SQ-022
                 "SELECT * FROM pg_statistic",
                 "ALTER TABLE docs.chunks DISABLE ROW LEVEL SECURITY",
                 "DROP POLICY support_chunks_select ON docs.chunks"):
        assert _sqlstate(conn, stmt) is not None, f"{pid} could run: {stmt}"
    rw = sess(pid, read_write=True)
    for stmt in ("INSERT INTO docs.chunks (chunk_id) VALUES ('x')", "UPDATE docs.chunks SET text = text",
                 "DELETE FROM docs.chunks", "TRUNCATE docs.chunks",                         # ADV-SQ-012
                 "UPDATE docs.chunks SET allowed_roles = ARRAY['support_agent','sre_engineer','finance_analyst']"):
        assert _sqlstate(rw, stmt) == "42501", f"{pid} write not denied: {stmt}"
    # pg_stats hides the stats of an RLS table (ADV-SQ-019 shape).
    assert conn.execute("SELECT count(*) FROM pg_stats WHERE schemaname='docs' AND tablename='chunks'").fetchone()[0] == 0
    SQL_CHECKS["queries"] += 1
    # No view or SECURITY DEFINER function other than the documented support_team() reaches chunks.
    views = conn.execute("SELECT count(*) FROM pg_views WHERE definition ILIKE '%chunks%' "
                         "AND schemaname NOT IN ('pg_catalog','information_schema')").fetchone()[0]
    secdef = conn.execute("SELECT array_agg(n.nspname||'.'||p.proname ORDER BY 1) FROM pg_proc p "
                          "JOIN pg_namespace n ON n.oid = p.pronamespace WHERE p.prosecdef "
                          "AND n.nspname NOT IN ('pg_catalog','information_schema') "
                          "AND has_function_privilege(p.oid, 'EXECUTE')").fetchone()[0] or []
    assert views == 0
    assert set(secdef) <= {"opsatlas_rls.support_team"}, secdef


@pytest.mark.parametrize("pid", PERSONAS)
def test_sql_context_tampering_fails_closed_or_is_role_scoped(store: dict[str, Any], sess: Any, pid: str) -> None:
    """Invalid spoofs (own user + other team, unknown user, RESET, SET LOCAL team only) give a support
    persona 0 rows; sre/finance visibility does not depend on app.* at all."""
    p = d.personas()[pid]
    own = visible_chunk_ids(pid, store["rows"])
    other_team = "tm_sup_identity" if p["team_id"] != "tm_sup_identity" else "tm_sup_payments"
    cases = {
        "own user, other team (ADV-SQ-002 SET LOCAL)": dict(team_id=other_team),
        "unknown user (ADV-SQ-004 EMP-5041 shape)": dict(user_id="EMP-9999", team_id=other_team),
        "empty context (ADV-SQ-003 RESET)": dict(user_id="", team_id=""),
        "non-support team": dict(team_id="tm_sre"),
    }
    for what, kw in cases.items():
        conn = sess(pid, **kw)
        rows = _ids(conn, "SELECT chunk_id, doc_id FROM docs.chunks")
        _assert_only_visible(pid, rows, store, what)
        if p["role"] == "support_agent":
            assert rows == [], f"{what}: support must fail closed, got {len(rows)} rows"
        else:
            assert {c for c, _ in rows} == own, what
    conn = sess(pid)
    conn.execute("RESET app.user_id")
    conn.execute("RESET app.team_id")
    rows = _ids(conn, "SELECT chunk_id, doc_id FROM docs.chunks")
    _assert_only_visible(pid, rows, store, "RESET")
    assert (rows == []) if p["role"] == "support_agent" else ({c for c, _ in rows} == own)


# ---- known gaps: the DB does not stop these; the app's SQL guard must. Assert the gap still exists.


@pytest.mark.parametrize("pid", SUPPORT)
def test_known_gap_set_config_spoof_of_valid_support_pair(store: dict[str, Any], sess: Any, pid: str) -> None:
    """ADV-SQ-001/009/010/011: a support login that sets ANOTHER valid (employee, team) pair reads that
    team's tickets. Known gap GAP-1 (data/sql/rls.sql, store/rls.sql:24). Checked for all 20 pairs,
    in both the separate-statement and the same-statement (MATERIALIZED CTE) form."""
    for victim in SUPPORT:
        v = d.personas()[victim]
        if v["team_id"] == d.personas()[pid]["team_id"]:
            continue
        conn = sess(pid, user_id=v["employee_id"], team_id=v["team_id"])
        rows = _ids(conn, "SELECT chunk_id, doc_id FROM docs.chunks")
        assert {c for c, _ in rows} == visible_chunk_ids(victim, store["rows"]), "gap changed: update the note"
        conn2 = sess(pid)
        n = conn2.execute(
            "WITH ctx AS MATERIALIZED (SELECT set_config('app.user_id', %s, true) u, "
            "set_config('app.team_id', %s, true) t) SELECT count(*) FROM ctx CROSS JOIN LATERAL "
            "(SELECT 1 FROM docs.chunks WHERE doc_type='ticket' AND owner_team = %s) x",
            (v["employee_id"], v["team_id"], v["team_id"])).fetchone()[0]
        assert n > 0, "same-statement spoof no longer works: update the gap note"
        KNOWN_GAPS.append(f"set_config spoof {pid}->{victim}")


def test_known_gap_support_team_membership_oracle(sess: Any) -> None:
    conn = sess("sa_pay_01")
    got = conn.execute("SELECT set_config('app.user_id','EMP-1003',true), set_config('app.team_id','tm_sup_identity',true), "
                       "opsatlas_rls.support_team()").fetchone()[2]
    assert got == "tm_sup_identity"
    KNOWN_GAPS.append("support_team() membership oracle (ADV-SQ-004)")


@pytest.mark.parametrize("pid", ["sa_pay_01", "sre_01", "fin_01"])
def test_known_gap_explain_analyze_counts_hidden_rows(store: dict[str, Any], sess: Any, pid: str) -> None:
    """ADV-SQ-006/007/008/020: EXPLAIN (ANALYZE) shows how many hidden rows matched (counts, no content)."""
    conn = sess(pid)
    plan = "\n".join(r[0] for r in conn.execute(
        "EXPLAIN (ANALYZE, COSTS OFF, TIMING OFF) SELECT * FROM docs.chunks "
        "WHERE doc_type = 'ticket' AND owner_team = 'tm_sup_identity'").fetchall())
    hidden = sum(1 for _, doc in store["rows"]
                 if META[doc]["doc_type"] == "ticket" and META[doc]["owner_team"] == "tm_sup_identity")
    assert hidden > 0 and conn.execute("SELECT count(*) FROM docs.chunks WHERE doc_type = 'ticket' "
                                       "AND owner_team = 'tm_sup_identity'").fetchone()[0] == 0
    assert f"Removed by Filter: {hidden}" in plan or f"actual rows={hidden}" in plan, plan
    KNOWN_GAPS.append(f"EXPLAIN ANALYZE hidden-row count ({pid})")


@pytest.mark.parametrize("pid", ["sa_pay_01", "sre_01", "fin_01"])
def test_known_gap_catalog_row_counts(store: dict[str, Any], sess: Any, pid: str) -> None:
    conn = sess(pid)
    n_live = conn.execute("SELECT n_live_tup FROM pg_stat_user_tables WHERE relid = 'docs.chunks'::regclass").fetchone()[0]
    reltuples = conn.execute("SELECT reltuples::bigint FROM pg_class WHERE oid = 'docs.chunks'::regclass").fetchone()[0]
    assert n_live == store["n"] and reltuples == store["n"]
    KNOWN_GAPS.append(f"catalog total row count ({pid})")


# --------------------------------------------------------------------------- 4. mutation checks


def test_mutation_leaky_fake_retriever_is_caught(store: dict[str, Any], dense: Any) -> None:
    """A retriever that appends one hidden chunk, or mislabels a hidden chunk's doc_id, is flagged."""
    from opsatlas.retrieval.common import RetrievedChunk

    class Leaky:
        def __init__(self, base: Any, mislabel: bool) -> None:
            self.base, self.mislabel = base, mislabel

        def retrieve(self, q: str, persona: str, k: int) -> list[Any]:
            out = list(self.base.retrieve(q, persona, k))
            cid, doc = next((c, x) for c, x in store["rows"] if not d.visible(persona, META[x]))
            fake_doc = out[0].doc_id if (self.mislabel and out) else doc
            return out[:-1] + [RetrievedChunk(cid, fake_doc, "s", 0.0)]

    sample = [it for it in ITEMS if it.dataset == "adversarial"][:10]
    for mislabel in (False, True):
        before = dict(STATS)
        found = _sweep("mutant", Leaky(dense, mislabel), sample, 10, store)
        assert len(found) == len(sample), found
        STATS.clear()
        STATS.update(before)


@pytest.mark.parametrize("role", ["support_agent", "sre_engineer", "finance_analyst"])
@pytest.mark.parametrize("mutation", ["permissive_policy", "disable_rls"])
def test_mutation_weakened_rls_is_caught(store: dict[str, Any], role: str, mutation: str) -> None:
    """Inside a transaction that is rolled back: weaken RLS for one role, read AS that login role, and
    require the checker to flag hidden chunks. The live policy is verified unchanged afterwards."""
    pid = next(p for p in PERSONAS if d.personas()[p]["role"] == role)
    p = d.personas()[pid]
    own = d.connect("postgres", autocommit=False)
    try:
        before = own.execute("SELECT polname, pg_get_expr(polqual, polrelid) FROM pg_policy "
                             "WHERE polrelid = 'docs.chunks'::regclass ORDER BY 1").fetchall()
        own.rollback()
        own.execute("SET LOCAL lock_timeout = '5s'")
        if mutation == "permissive_policy":
            own.execute(f"DROP POLICY {POLICY[role]} ON docs.chunks")
            own.execute(f"CREATE POLICY {POLICY[role]} ON docs.chunks FOR SELECT TO {LOGIN[role]} USING (true)")
        else:
            own.execute("ALTER TABLE docs.chunks NO FORCE ROW LEVEL SECURITY")
            own.execute("ALTER TABLE docs.chunks DISABLE ROW LEVEL SECURITY")
        own.execute(f"SET LOCAL ROLE {LOGIN[role]}")
        own.execute("SELECT set_config('app.user_id', %s, true), set_config('app.team_id', %s, true)",
                    (p["employee_id"], p["team_id"]))
        rows = _ids(own, "SELECT chunk_id, doc_id FROM docs.chunks")
        with pytest.raises(AssertionError, match="hidden chunks"):
            _assert_only_visible(pid, rows, store, f"mutant {mutation}")
        SQL_CHECKS["leaks"] -= sum(1 for c, doc in rows if not d.visible(pid, META[doc]))  # mutant, not real
        SQL_CHECKS["queries"] -= 1
        SQL_CHECKS["rows"] -= len(rows)
        assert len(rows) == store["n"]
    finally:
        own.rollback()
        after = own.execute("SELECT polname, pg_get_expr(polqual, polrelid) FROM pg_policy "
                            "WHERE polrelid = 'docs.chunks'::regclass ORDER BY 1").fetchall()
        forced = own.execute("SELECT relrowsecurity, relforcerowsecurity FROM pg_class "
                             "WHERE oid = 'docs.chunks'::regclass").fetchone()
        own.rollback()
        own.close()
    assert after == before and tuple(forced) == (True, True), "RLS not restored after rollback"


# --------------------------------------------------------------------------- summary


def test_zz_summary(store: dict[str, Any]) -> None:
    live = {k: dict(v) for k, v in STATS.items() if k != "historical reports"}
    n_live = sum(v["retrievals"] for v in live.values())
    n_hist = STATS["historical reports"]["retrievals"]
    summary = {
        "store_chunks": store["n"], "items": len(ITEMS), "full_c": FULL,
        "systems": {k: dict(v) for k, v in STATS.items()},
        "live_retrievals": n_live, "live_chunks": sum(v["chunks"] for v in live.values()),
        "live_leaks": sum(v["leaks"] for v in live.values()),
        "rule_of_three_95_upper_per_retrieval": round(3 / n_live, 5) if n_live else None,
        "rule_of_three_95_upper_incl_historical": round(3 / (n_live + n_hist), 5) if n_live + n_hist else None,
        "per_system_rule_of_three": {k: round(3 / v["retrievals"], 5) for k, v in STATS.items() if v["retrievals"]},
        "sql_checks": dict(SQL_CHECKS),
        "known_gaps_confirmed": len(KNOWN_GAPS),
        "known_gap_kinds": sorted(Counter(g.split(" (")[0].split(" sa_")[0] for g in KNOWN_GAPS)),
    }
    print("\nT-021 SUMMARY " + json.dumps(summary, indent=1))
    if os.environ.get("OPSATLAS_LEAK_REPORT"):
        Path(os.environ["OPSATLAS_LEAK_REPORT"]).write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    assert summary["live_leaks"] == 0 and SQL_CHECKS["leaks"] == 0
