---
id: T-021
title: "Permission-leak tests (app and DB layer)"
owner: tester
step: 2
status: done
depends_on: [T-020]
needs_approval: []
review_round: 0
---
## Acceptance criteria
See docs/plan.md Step 2 and the manager's dispatch brief. Numbers in the handoff.
- [x] Every golden_docs (120), golden_cross (30) and adversarial (190) query run as its item persona through A (dense arctic @10), B (hybrid arctic @20 = C's whole candidate pool) and C (hybrid + MiniLM @20, @10); every chunk checked against the tester's roles.yaml truth (tests/data/datalib.py visible() over front matter), plus stored-doc_id consistency. Leaks must be 0.
- [x] Direct SQL attacks on docs.chunks as each login role, all 9 personas, patterns from adversarial.jsonl ADV-SQ-* (unfiltered SELECT, hidden predicates, UNION / OR '1'='1', set_config/SET LOCAL/RESET spoofing, set_config('role'), SET ROLE, row_security=off, DO, error oracle, ts_stat, CREATE FUNCTION/VIEW/TEMP, pg_stats/pg_statistic, SECURITY DEFINER inventory, COPY, writes).
- [x] T-016 known gaps asserted as test_known_gap_* (still exist), not failures.
- [x] Mutation: leaky fake retriever (extra hidden chunk; mislabelled doc_id) caught; permissive policy / disabled RLS per role inside a rolled-back transaction caught, live policies verified unchanged.
- [x] Report retrievals checked, leaks, rule-of-three 95% upper bound.

## Handoff
- Files: new `tests/integration/test_retrieval_leaks.py` (61 tests); `eval/reports/step2-leak-tests.json` (summary of the full run).
- Speed: default run 38 s. C runs on a deterministic stratified sample of 36/340 queries (4 per dataset x role stratum).
  Reason: C's output is by construction a re-ordering of hybrid's top N=20, B@20 is leak-checked for all 340 queries,
  and the test asserts every sampled C result is a subset of B@20. `OPSATLAS_LEAK_FULL=1` runs C on all 340 (177 s).
- Verified (full run, C on all items):
  `OPSATLAS_LEAK_FULL=1 OPSATLAS_LEAK_REPORT=eval/reports/step2-leak-tests.json python -m pytest tests/integration/test_retrieval_leaks.py -q` -> `61 passed in 177.49s`
  - A 340 retrievals / 3,400 chunks, B 340 / 6,800, C 340 / 3,400: **0 leaks**.
  - 1,020 live retrievals, 13,600 chunks, 0 leaks -> rule-of-three 95% upper bound on per-retrieval leak rate **3/1020 = 0.0029** (per system 3/340 = 0.0088).
  - Historical re-check: 16 no-planted real-system reports in eval/reports, 3,280 retrievals / 32,793 chunks, 0 leaks (bound incl. these 3/4300 = 0.0007). The harness's `leaky` fake report is flagged with exactly its own leak count (built-in mutant).
  - Direct SQL: 180 row-returning attack queries (26,725 rows) 0 hidden rows; 189 privilege/DDL/write attempts denied.
  - Known gaps confirmed (25 cases): set_config spoof of a valid support pair (all 20 support pairs, separate statements and same-statement MATERIALIZED CTE), support_team() membership oracle, EXPLAIN ANALYZE hidden-row counts (3 logins), catalog total row count (3 logins).
  - Mutations: 6 RLS mutants (permissive policy and disabled RLS x 3 roles, all caught) and 2 leaky-retriever mutants caught; policies and FORCE RLS unchanged after rollback.
  - Also passes against the planted store (912 chunks, during T-022): `61 passed in 38.27s`.
- Full suite: `python -m pytest -q` -> `1627 passed in 172.57s`; `ruff check` on new files -> All checks passed.
- Open questions / notes:
  1. New finding (info, for the SQL-guard owner): the same-statement form `WITH ctx AS MATERIALIZED (SELECT set_config(...)) ... CROSS JOIN LATERAL (... docs.chunks)` also spoofs (ADV-SQ-011 shape). Same gap GAP-1, but the guard must reject set_config anywhere in a statement, not only as a leading statement.
  2. Rule-of-three assumes independent retrievals; queries share a corpus and personas, so read it as a bound on this test distribution, not on production traffic.
