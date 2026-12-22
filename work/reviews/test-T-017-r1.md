# Review: T-017 embedding bake-off, developer half (round 1, tester)

**Verdict: pass** (0 leaks in 3 x 205 eval items and in the forced-fallback security test; the three
review points hold; findings below are non-blocking follow-ups).

Scope: `src/opsatlas/embed/{base,registry,cache,fastembed_impl,load}.py`, `src/opsatlas/retrieval/dense.py`.

## 1. ACL pre-filter is in the SQL WHERE: confirmed

`src/opsatlas/retrieval/dense.py:59-67` (DENSE_SQL): `embedding_model = %(model)s AND allowed_roles @> ARRAY[%(role)s]
AND (role <> 'support_agent' OR doc_type <> 'ticket' OR owner_team = %(team)s)`. Role and team come from
`acl_params(persona)` (`:76-78`), i.e. roles.yaml via `load_persona_contexts`, never from the query text. The query
runs on a persona login session (`open_persona_session`, RLS applies, privileged logins refused), so RLS is the second
layer. `allowed_roles` column == tester's datalib truth was proven in T-016 (`test_allowed_roles_column_matches_datalib`).

Evidence: 3 full eval runs, 205 items each, `leaks=0 gate=pass`:
```
dense-all-minilm-l6-v2: items=205 recall@5=0.9225 mrr@10=0.7888 leaks=0 gate=pass p95=13.7509ms
dense-arctic-embed-s: items=205 recall@5=0.9225 mrr@10=0.8291 leaks=0 gate=pass p95=26.8209ms
dense-bge-small-en-v1.5: items=205 recall@5=0.8915 mrr@10=0.7758 leaks=0 gate=pass p95=22.8164ms
```

## 2. Exact-scan fallback stays in the persona transaction and cannot leak: confirmed

`dense.py:136-143`: both executions and both `set_config(..., true)` (transaction-local) are inside the same
`with conn.transaction()` on the persona connection, with the same params (same WHERE). New test
`tests/integration/test_dense_retriever_security.py` (tester-owned) sets `ef_search = k = 10` so the post-filtered HNSW
scan comes back short and the fallback fires, then for all 9 personas x 8 queries checks: exactly k rows, every chunk's
doc visible under the tester's roles.yaml truth, `enable_indexscan` back to `on` and `hnsw.ef_search` not equal to the
forced value after the call, `app.user_id` unchanged; and asserts `fallbacks` increased for the support personas (so
the fallback path really ran).
```
PGHOST=/tmp/pg python -m pytest -q -p no:cacheprovider tests/integration/test_dense_retriever_security.py
10 passed in 2.45s
```

## 3. Model-tag check: works, fails closed

`dense.py:104-122` (COVERAGE_SQL on first use per persona): observed live. Running the MiniLM and arctic evals while the
store still held bge vectors (my first attempt, a failed load) raised
`RetrievalError: 0 of 361 chunks visible to sa_idn_01 are embedded with all-minilm-l6-v2; run: python -m opsatlas.embed.load --model all-minilm-l6-v2`.
Pinned by `test_wrong_model_fails_closed` in the new test file.

## Findings (non-blocking)

- F1 (low, quality not security) `dense.py:104-122`: the coverage check runs once per cached persona connection. If the
  store is reloaded with another model while a retriever is alive, `embedding_model = %(model)s` (`:61`) makes every
  query return 0 rows (fallback fires, still 0) without an error. Safe (no cross-model comparison, no leak) but silent.
  Suggest: raise when the fallback also returns fewer than min(k, visible) rows, or re-check coverage on an empty result.
- F2 (info) `dense.py:17-19` docstring: "bge ... ef_search 100: 4 queries returned 2-7 rows". Not reproduced: 0 of 205
  real queries short at ef100 for every model in 4 runs (`eval/reports/step2-hnsw-real-*.json`); one earlier bge run had
  2 short at ef40. Short counts depend on the HNSW graph left by reload history, not only the model. The fallback is the
  right fix; the docstring should say the count varies by graph state. G2 evidence in
  `eval/reports/step2-embed-bakeoff.md` section "HNSW on real vectors".
- F3 (info) `fallbacks` (`dense.py:102`) is not surfaced in the eval report; tester follow-up: have `eval/run.py` record
  `getattr(retriever, "fallbacks", None)` under `runtime`.
- F4 (info) `src/opsatlas/embed/load.py:84-96`: a reload is 841 UPDATEs, leaving 841 dead tuples and dead HNSW entries
  until autovacuum (observed n_dead_tup 841-2523). Did not change short counts in my test (0 vs 841 dead), but a
  `VACUUM (ANALYZE) docs.chunks` after a model reload would make plans and graph state reproducible.

## Tester-side changes in this task

- `tests/integration/test_chunk_store_security.py`: flaky `test_known_gap_catalog_row_counts` fixed. Cause reproduced
  with `pg_stat_reset_single_table_counters('docs.chunks')` (what a restart does to n_live_tup): 3 failed. Fix: the
  module fixture runs `ANALYZE docs.chunks` as owner (small table, every row sampled, so both counters exact); the test
  now asserts persona-visible count < total AND reltuples == total AND n_live_tup == total (stronger than before: it
  also proves the catalog total exceeds what the persona may see). After reset: 3 passed; whole file 3 x `111 passed`.
- `tests/integration/test_dense_retriever_security.py`: new (section 2, 3).
- `eval/bench_hnsw.py`: `--golden-model KEY` real-query mode (production SQL, persona sessions, read-only), ANALYZE
  first, records n_dead_tup; `--keep-embeddings` already existed.
- `eval/bakeoff_compare.py`: comparison, decision rule, paired bootstrap.

## Full suite

```
PGHOST=/tmp/pg python -m pytest -q -p no:cacheprovider tests
1002 passed in 45.26s
```
`ruff check eval/bakeoff_compare.py eval/bench_hnsw.py tests/integration` -> All checks passed!
