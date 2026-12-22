---
id: T-031
title: "Schema catalog and schema linking"
owner: developer
step: 3
status: review
depends_on: []
needs_approval: []
review_round: 0
---
## Acceptance criteria
As in work/approvals/APR-009-step-3-spec.md (approved), task row T-031.
- [x] A role's catalog never lists a forbidden table or column (3 roles). Tested twice: offline against the roles.yaml contract, and live on each role's own login (`test_sql_catalog.py`). A wider allow-list is still bounded by the DB view (`test_live_db_view_never_widens_the_catalog`).
- [x] Tables ranked per question by keyword + arctic-embed-s. top-k comes from config (provisional).
- [x] Function the tester can use for linking recall: `opsatlas.sql.linker.link_items_from_golden(rows)` -> `linking_recall(items, rank, ks)` -> per-item `ItemRecall` (recall, all_found) for bootstrap CIs; `summarise()`. Developer smoke below (I did not write the scored report).

## Decisions made (and the data behind them)
- Catalog = information_schema read on the role's own login INTERSECTED with roles.yaml grants, minus forbidden_tables/forbidden_columns/never_visible (ADR 0007 section 1). `Catalog.missing` = 0 for all 3 roles.
- Linker = dense cosine + 0.5 x keyword (ADR 0007 section 2). top_k is provisionally 6 (the whole catalog). k=3 drops a needed table on 16% of items, and the full catalog is at most 448 tokens.

## Handoff
- Files changed: src/opsatlas/sql/__init__.py, src/opsatlas/sql/catalog.py, src/opsatlas/sql/linker.py, src/opsatlas/config.py (SqlConfig, load_sql_config), config/thresholds.yaml (new `sql` section: linker_top_k, linker_keyword_weight), tests/unit/sql_fixtures.py, tests/unit/test_sql_config.py, tests/unit/test_sql_catalog.py, tests/unit/test_sql_linker.py, docs/adr/0007-sql-executor-and-schema-linking.md.
- Verified with (command + result), 2026-12-22, local Postgres 16 at PGHOST=/tmp/pg (it was stopped after a VM restart; restarted the existing cluster with pg_ctl, no data changed):
  - `python3 -m pytest -q tests/unit/test_sql_config.py tests/unit/test_sql_catalog.py tests/unit/test_sql_linker.py tests/unit/test_sql_guard.py tests/unit/test_sql_executor.py`: 260 passed (live-DB tests included, not skipped).
  - `python3 -m pytest -q` (full suite): 1894 passed, 1 failed. The failure is tester-owned `tests/eval/test_step2_report.py::test_table_covers_every_threshold_with_current_value`: it expects every key in config/thresholds.yaml to be in the frozen Step 2 table `eval/reports/step2-thresholds.json`, so any Step 3 threshold breaks it. I did not change it. Tester fix: limit `_leaves()` to the Step 2 sections, or skip keys whose section is `sql`. Baseline before this task: 1635 passed.
  - `ruff check src tests/unit`: all checks passed; `ruff format --check src tests/unit`: 59 files already formatted; `mypy` (strict, src + tests/unit): no issues in 59 files.
- Numbers (developer smoke, 102 answerable golden items, expected tables parsed from expected_sql, mean 1.41 per item, catalog of the item's role, arctic-embed-s, w=0.5):
  - recall@k (mean table recall / all tables found): k=2 0.868/0.755, k=3 0.917/0.843, k=4 0.951/0.902, k=5 0.979/0.951, k=6 1.000/1.000 (k=1 0.729/0.578).
  - Dense only (w=0): all-found 0.539/0.716/0.824/0.873/0.951/1.000 at k=1..6. w=0.25, 0.5 and 1.0 give identical results.
  - Misses at k=2 are mostly the teams/services lookup tables in joins (sre and finance items).
  - Catalog sizes: 3/6/5 tables (support/sre/finance), rendered in 264/448/295 WordPiece tokens.
  - Linker latency p95 7.1 ms per question. Model load 0.97 s. Peak RSS 318 MB with arctic-embed-s loaded (the same model document search loads).
- ADRs: docs/adr/0007-sql-executor-and-schema-linking.md (sections 1-2).
- Open questions:
  - G2 (T-038): linker_top_k=6 and keyword_weight=0.5 are provisional. The tester's scored linking report with CI should replace my smoke.
  - The tables carry table comments but no column comments. Column comments would help the linker and generator; that is data/sql lane work if wanted.
