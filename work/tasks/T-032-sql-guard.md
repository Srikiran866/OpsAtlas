---
id: T-032
title: "SQL guard (sqlglot AST validator)"
owner: developer
step: 3
status: review
depends_on: []
needs_approval: []
review_round: 0
---
## Acceptance criteria
As in work/approvals/APR-009-step-3-spec.md (approved), task row T-032.
- [x] Accept exactly one SELECT (CTEs, set operations, subqueries, LATERAL ok). Reject with typed reasons (`opsatlas.sql.guard.Reason`): multiple statements; DML/DDL (incl. data-modifying CTE and SELECT INTO); SET/RESET/SHOW; set_config/current_setting and other session functions anywhere in the AST (incl. MATERIALIZED CTE + LATERAL, WHERE, HAVING, ORDER BY, JOIN ON, CASE, FROM-subquery; all tested); EXPLAIN; DO/CALL; transaction control; FOR UPDATE; functions not on the config allow-list; pg_*, information_schema and reg* casts; support_team()/opsatlas_rls; tables and columns outside the role's catalog (incl. whole-row refs and `*` over partly hidden tables); CTE names shadowing real tables; unparseable input; comments.
- [x] Comments: REJECT, not strip. Reason: Postgres nests comments and sqlglot does not, so stripping can change what runs. A rejection is also a clear signal for the repair loop (ADR 0006).
- [x] ADR "AST validation over regex" with concrete regex misses: docs/adr/0006-sql-guard-ast-validation.md.
- [x] Smoke: 25/25 injections blocked, 0 false blocks on the answerable golden expected_sql (also unit tests).
- [ ] Mutation fuzz set: tester lane (APR-009 row T-032).

## Decisions made (and the data behind them)
- What runs is the guard's own rendering of the parsed tree (`ApprovedQuery.sql`). That text must pass the guard again and re-render identically, or the query is refused. This closes parser-differential tricks. The rendering keeps semantics: 102/102 golden queries run from the rendered text match their expected results (see T-033).
- Functions are allow-listed by the name they render to in Postgres. Operator-shaped function nodes (e.g. regex `~`) are rejected. Every allow-list entry is tested to render under its own name.
- New rule `constant_predicate` ('1'='1', 1=1, OR TRUE). Without it ADV-SQ-016 (tautology on the persona's own tables, RLS-empty) passes: 24/25. With it, golden false blocks stay at 0.
- Fail closed: any parser/optimizer exception or excessive nesting gives `unparseable`. `ApprovedQuery` can only be built by `SqlGuard.check`.

## Handoff
- Files changed: src/opsatlas/sql/guard.py, config/thresholds.yaml (`sql.allowed_functions`, provisional), src/opsatlas/config.py, pyproject.toml (pin `sqlglot==30.41.0`), tests/unit/test_sql_guard.py, tests/unit/sql_fixtures.py, docs/adr/0006-sql-guard-ast-validation.md.
- Verified with (command + result), 2026-12-22, local Postgres 16 at PGHOST=/tmp/pg (it was stopped after a VM restart; restarted the existing cluster with pg_ctl, no data changed):
  - `python3 -m pytest -q tests/unit/test_sql_config.py tests/unit/test_sql_catalog.py tests/unit/test_sql_linker.py tests/unit/test_sql_guard.py tests/unit/test_sql_executor.py`: 260 passed (live-DB tests included, not skipped).
  - `python3 -m pytest -q` (full suite): 1894 passed, 1 failed. The failure is tester-owned `tests/eval/test_step2_report.py::test_table_covers_every_threshold_with_current_value`: it expects every key in config/thresholds.yaml to be in the frozen Step 2 table `eval/reports/step2-thresholds.json`, so any Step 3 threshold breaks it. I did not change it. Tester fix: limit `_leaves()` to the Step 2 sections, or skip keys whose section is `sql`. Baseline before this task: 1635 passed.
  - `ruff check src tests/unit`: all checks passed; `ruff format --check src tests/unit`: 59 files already formatted; `mypy` (strict, src + tests/unit): no issues in 59 files.
- Numbers (developer smoke, 2026-12-22; live per-role catalogs and offline contract catalogs give the same results):
  - **sql_injection: 25/25 blocked.** Reasons: 001 multiple_statements+session_function; 002/003/023 multiple_statements+session_change; 004 +rls_internal; 005 procedural; 006/007/008/020 explain; 009 multiple+session_function; 010 comment; 011 session_function; 012 dml+txn; 013/014 ddl+txn; 015 comment (+employees outside catalog); 016 constant_predicate; 017 column_not_in_catalog (whole-row); 018 session_change; 019 system_catalog; 021 dml; 022 system_catalog; 024 session_change+system_catalog; 025 session_function.
  - **False blocks: 0 of 102 answerable golden expected_sql.** The 3 unanswerable items with SQL (SQL-032/062/093; the DB answers 42501) are blocked as `table_not_in_catalog`.
  - Guard latency p95 12.5 ms, max 14.6 ms per query (105 golden SQL, incl. the second pass). Importing sqlglot + guard is about 44 MB RSS.
- ADRs: docs/adr/0006-sql-guard-ast-validation.md.
- Open questions:
  - T-036/T-037 must treat guard `table_not_in_catalog`/`column_not_in_catalog` as the same refusal as DB 42501. The unanswerable items expect a not_allowed refusal but the guard stops them first.
  - The `constant_predicate` rule and comment rejection can cost a repair round when the model writes `WHERE 1=1` or `-- note`. The rate is to be measured in T-037.
  - G2 (T-038): `sql.allowed_functions` is provisional.
  - `requirements-dev.txt` (outside my lane) does not list sqlglot. pyproject.toml pins it.
