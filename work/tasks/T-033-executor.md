---
id: T-033
title: "Safe executor"
owner: developer
step: 3
status: review
depends_on: []
needs_approval: []
review_round: 0
---
## Acceptance criteria
As in work/approvals/APR-009-step-3-spec.md (approved), task row T-033.
- [x] Runs guard-approved SQL (`ApprovedQuery`, role must match the persona) on the persona login. Inside the transaction it refuses (`UnsafeConnectionError`) a superuser/BYPASSRLS connection, another login, a session whose app.user_id/app.team_id belong to another persona, or a non-read-only transaction. Tested, incl. a real superuser connection.
- [x] READ ONLY transaction (`SET TRANSACTION READ ONLY`, INSERT gives 25006, tested). Transaction-local statement_timeout and search_path, always rolled back, and the session timeout is unchanged afterwards (tested).
- [x] statement_timeout and row cap come from config (provisional). The row cap fetches cap+1 and sets `truncated` (tested at cap and over cap).
- [x] Each mapping is tested: ok; no_data (0 rows); not_allowed (42501, table and column grant, plus a too-wide catalog the DB still denies); timeout (57014, pg_sleep via the direct `_run_sql` path, and the connection recovers); error (22012, 25006).

## Decisions made (and the data behind them)
- Row cap uses `fetchmany(cap+1)`, not an added LIMIT. A LIMIT would change the text the guard approved and the semantics of the model's ORDER BY/LIMIT (ADR 0007 section 3).
- statement_timeout 2000 ms (provisional): about 127x the slowest golden query, below the 5 s role default. row_cap 100 (provisional): the largest golden result is 17 rows, and 100 rows fit the composer context.

## Handoff
- Files changed: src/opsatlas/sql/executor.py, config/thresholds.yaml (`sql.statement_timeout_ms`, `sql.row_cap`), src/opsatlas/config.py, tests/unit/test_sql_executor.py, docs/adr/0007-sql-executor-and-schema-linking.md (section 3).
- Verified with (command + result), 2026-12-22, local Postgres 16 at PGHOST=/tmp/pg (it was stopped after a VM restart; restarted the existing cluster with pg_ctl, no data changed):
  - `python3 -m pytest -q tests/unit/test_sql_config.py tests/unit/test_sql_catalog.py tests/unit/test_sql_linker.py tests/unit/test_sql_guard.py tests/unit/test_sql_executor.py`: 260 passed (live-DB tests included, not skipped).
  - `python3 -m pytest -q` (full suite): 1894 passed, 1 failed. The failure is tester-owned `tests/eval/test_step2_report.py::test_table_covers_every_threshold_with_current_value`: it expects every key in config/thresholds.yaml to be in the frozen Step 2 table `eval/reports/step2-thresholds.json`, so any Step 3 threshold breaks it. I did not change it. Tester fix: limit `_leaves()` to the Step 2 sections, or skip keys whose section is `sql`. Baseline before this task: 1635 passed.
  - `ruff check src tests/unit`: all checks passed; `ruff format --check src tests/unit`: 59 files already formatted; `mypy` (strict, src + tests/unit): no issues in 59 files.
- Numbers (developer smoke, 2026-12-22, 4-vCPU VM):
  - All 102 answerable golden expected_sql, guard-rendered and run per item persona: **102/102 match expected_result** with eval/answer_match.py (101 ok, 1 no_data).
  - Latency per query incl. BEGIN/SET/connection check (306 runs): p50 1.83 ms, p95 5.52 ms, max 15.7 ms.
  - Max rows: 17 in expected results and 17 returned.
  - SQL-032/062/093 run raw (bypassing the guard) map to not_allowed 42501.
  - Timeout test: pg_sleep(3) with a 200 ms limit gives timeout 57014 and elapsed within 150-2500 ms (asserted).
- ADRs: docs/adr/0007-sql-executor-and-schema-linking.md.
- Open questions:
  - G2 (T-038): statement_timeout_ms and row_cap are provisional. The T-037 latency distribution of model-written SQL should set them.
  - `store.statement_timeout_ms` (5000, the session default) is unchanged. The executor overrides it per transaction.
