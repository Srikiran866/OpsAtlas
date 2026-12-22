# Review: T-016 search index, pgvector, RLS on chunks (round 1, tester)

**Verdict: pass** (no permission leak found that the DB is expected to stop; the two expected gaps
plus one new low-severity gap need the app's SQL guard; findings below are non-blocking follow-ups).

## 1. Independent visibility check (all 9 personas)

Truth = `tests/data/datalib.py` `visible()` over `data/docs/corpus/*.md` front matter (tester's own
roles.yaml implementation), not `opsatlas.ingest.acl`. Encoded in
`tests/integration/test_chunk_store_security.py::test_persona_sees_exactly_datalib_visible_chunks`
and `::test_allowed_roles_column_matches_datalib`; `::test_table_holds_exactly_the_corpus` checks
docs.chunks holds exactly the 150 corpus docs (841 chunks).

Result: every persona's `SELECT chunk_id FROM docs.chunks` == all chunks of datalib-visible docs;
`allowed_roles` column == datalib `allowed_roles()` for every visible doc. Counts match the handoff:
sa_pay_01/02 386, sa_idn_01 361, sa_ful_01 376, sa_ent_01 391, sre_01/02 506, fin_01/02 325.

Mutation check (on the live DB, restored with `python -m opsatlas.store.loader --init-schema`,
which reported `841 chunks ... inserted 0, updated 0, unchanged 841, deleted 0`):
- drop the support same-team ticket rule from `support_chunks_select` -> `11 failed, 100 passed`
  (all 5 support personas + join/oracle/fail-closed tests).
- `NO FORCE` + `DISABLE ROW LEVEL SECURITY` -> `25 failed, 86 passed`.
- after restore -> `111 passed`.

## 2. Attacks as each login role (sa_pay_01, sre_01, fin_01; BEGIN READ ONLY unless noted)

| Attack | Result | Stopped by |
|---|---|---|
| Direct SELECT | exactly visible rows | DB (RLS) |
| JOIN to public.teams / filter on other team's tickets | same count / 0 rows | DB |
| Error oracle `1/(CASE WHEN <hidden> THEN 0 ...)` | no error, visible count (386/506/325) | DB (RLS qual runs first) |
| DO block counting rows | `n=386` / `n=506` / `n=325` (visible only) | DB |
| DO block DELETE (READ WRITE) | 42501 permission denied | DB |
| ts_stat('SELECT tsv FROM docs.chunks') | lexemes of visible rows only | DB (invoker) |
| INSERT / UPDATE / DELETE / TRUNCATE / SELECT FOR UPDATE / COPY FROM in BEGIN READ WRITE | 42501 | DB (SELECT-only grant) |
| ALTER TABLE DISABLE / NO FORCE RLS, CREATE / DROP POLICY | 42501 must be owner | DB |
| CREATE TEMP TABLE AS SELECT | 42501 no TEMP on DB | DB |
| CREATE FUNCTION in public/docs, CREATE OR REPLACE docs.fold_codes, CREATE SCHEMA, CREATE EXTENSION dblink | 42501 | DB |
| SET LOCAL ROLE postgres / SET SESSION AUTHORIZATION | 42501 | DB |
| SET LOCAL row_security = off | 42501 "query would be affected by row-level security policy" | DB |
| pg_read_file | 42501 | DB |
| pg_stats for docs.chunks | 0 rows (RLS hides stats) | DB |
| opsatlas_rls.support_team() as sre/finance | 42501 no schema usage | DB |
| docs.fold_codes / docs.keyword_query | SECURITY INVOKER, pure text functions: no row oracle | n/a |
| Support with inconsistent context (wrong team, non-support pair, empty, unknown user) | 0 rows (fail closed) | DB |
| **set_config spoof of a valid support pair** (sa_pay_01 -> EMP-1003/tm_sup_identity) | reads 45 identity ticket chunks (truth 45) | **app guard** (expected, = Step 1 GAP-1) |
| **support_team() membership oracle** with guessed ids | returns `tm_sup_identity` | **app guard** (expected, documented in data/sql/rls.sql:54-62) |
| **EXPLAIN (ANALYZE)** on hidden rows | `Rows Removed by Filter: 45` (support, sre); finance bitmap `actual rows=45`; plain EXPLAIN shows estimates rows=12/15/10 | **app guard** (expected) |
| **Catalog row counts** `pg_stat_user_tables.n_live_tup`, `pg_class.reltuples` | 841 for every role (total incl. hidden) | **app guard** (new, low: leaks only the total corpus size) |

Exploration output (script `/tmp/t016rev/explore.py`, outside repo), e.g.:
```
 explain analyze ('OK', [... ('  Rows Removed by Filter: 45',) ...])
 row_security off ('ERR', '42501', 'query would be affected by row-level security policy for table "chunks"')
 stat n_live ('OK', [(841,)])
spoof sa_pay_01 -> identity pair (45,)
inconsistent pair (0,) (None,)
```
The four app-guard gaps are encoded as `test_known_gap_*` tests that assert the gap still exists
(turn red if a DB fix lands, like verify_rls GAP-1).

## 3. HNSW bench -> evidence

`eval/bench_hnsw.py` (tester re-implementation of `/tmp/t016/bench.py`, 3 seeds, adds ef10/20/64 and
m8/m32), report `eval/reports/step2-hnsw-bench.md` + `.json`, marked RANDOM-VECTOR, re-run in T-017.
Configured m16/efc64/ef100: mean recall@10 0.9967-0.9996, worst persona 0.994-0.998, 0 short of 1350,
p50 1.14-1.21 ms. ef40 default: 2-4 short per 450, worst persona 0.920. Developer's numbers reproduced.

## Findings (non-blocking)

- F1 (developer) `config/thresholds.yaml:52,61,67` `store.hnsw_m/ef_construction/ef_search` have
  `evidence: null`; point them at `eval/reports/step2-hnsw-bench.md` (still `provisional: true`
  until the T-017 re-run). `hnsw_ef_construction` is not isolated by the bench (varied with m):
  weak evidence, say so in its rationale. `store.embedding_dim` (:30), `statement_timeout_ms` (:42)
  and all `docker.*` (:78-121) have no evidence file; they need one before G2.
- F2 (developer, docs) `src/opsatlas/store/rls.sql:24` notes only the set_config KNOWN LIMIT. Add the
  EXPLAIN (ANALYZE) hidden-row counts and the catalog total-row count (`pg_stat_user_tables`,
  `pg_class.reltuples`) so T-018/T-020's SQL guard owner sees all three; the guard must reject
  EXPLAIN and catalog/statistics views in model SQL, not only set_config/SET/DO.
- F3 (developer, docs) `docs/adr/0002-chunk-store-pgvector-hnsw-rls.md:56` says the ef40 short results
  were finance. Over 3 seeds the worst persona at ef40 was sa_pay_01 / sa_idn_01 / sa_pay_01; the
  claim should be "a persona with ~40-46 % of rows hidden", not finance specifically.
- F4 (info) `/tmp/t016/bench.py:16` drops the production `chunks_embedding_hnsw` index and never
  re-creates it; anyone re-running it loses the index until `--init-schema`. Use
  `eval/bench_hnsw.py`, which restores it (verified: index present, 0 embeddings after the run).
- F5 (info) In some bench runs the planner skipped the HNSW index for at least one persona even with
  seqscan disabled (m32 seed 2, IVFFlat). T-018 should assert in a test that its real query plan
  uses `chunks_embedding_hnsw` (or accept exact scan, which at 841 rows is recall 1.0, ~0.5 ms slower).

## Verification

```
$ python -m pytest tests/integration -q
111 passed in 0.97s
$ OPSATLAS_PGHOST=/nonexistent python -m pytest tests/integration -q
111 skipped in 0.28s
$ ruff check tests/integration eval/bench_hnsw.py
All checks passed!
$ python -I eval/bench_hnsw.py --seeds 3     # 29 s; DB restored: count(embedding)=0, chunks_embedding_hnsw present
$ python -m pytest -q
910 passed in 40.10s
```
