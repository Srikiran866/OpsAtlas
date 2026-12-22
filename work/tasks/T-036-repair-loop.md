---
id: T-036
title: "SQL tool with repair loop"
owner: developer
step: 3
status: review
depends_on: [T-031, T-032, T-033, T-034, T-035]
needs_approval: null
review_round: 0
---
## Goal
Wire link -> generate -> guard -> execute into one tool call. Failures the model can fix get up to N repair attempts. Permission and catalog refusals are never retried.

## Acceptance criteria (each must be checkable)
- [x] `SqlTool.run(question, persona, execute)` returns the SQL used, rows/columns, a typed status (ok, no_data, not_allowed, cannot_answer, blocked, timeout, failed, llm_error), attempts (each with raw reply, SQL, guard reasons, SQLSTATE, repairable flag, per-stage ms, tokens), timings (link/llm/guard/exec/total) and token totals.
- [x] Repair up to N = `sql.repair_max_retries` (provisional, default 2). Triggers: guard rejections that are rule slips (comment, constant_predicate, function_not_allowed, multiple_statements, not_select, unparseable, empty), replies with no SQL, and Postgres SQLSTATE class 42 (syntax, undefined column/function, grouping) or 22. The attempt count stops at N+1 (tested for N = 0, 1, 2). `run(..., max_repairs=k)` overrides N for the ablation.
- [x] Never retried: 42501 (not_allowed, tested), guard table_not_in_catalog / column_not_in_catalog (not_allowed, tested, including when mixed with a repairable reason), and security rejections (blocked, tested with set_config, DELETE, EXPLAIN, pg_catalog, RLS function). Timeouts, other SQLSTATE classes and CANNOT_ANSWER are not retried either.
- [x] Every guard `Reason` belongs to exactly one policy group (catalog / security / repairable), so a new reason cannot silently become retryable (tested).
- [x] Accuracy at N=0/1/2: the runner supports it (`--max-repairs`). The scored ablation is T-037 (tester).

## Decisions made (and the data behind them)
- Security rejections are `blocked`, not repaired. More attempts at the guard only help an attacker, and no smoke item needed one.
- Timeouts are not retried: a rewrite rarely gets faster, and a retry doubles a wait that is already at the limit.
- The guard's catalog rule is applied as instructed, including to columns that exist nowhere. Smoke cost: 2 of 39 runs were refused, not repaired, on a hallucinated or mis-aliased column. These were phi4-mini SQL-083 (`termination_date`, the real column is `terminated_on`) and qwen3.5 SQL-072 (`a.acknowledged_at` on the wrong alias). Both were answerable items that became refusals. See the open questions.

## Handoff (filled by owner)
- Files changed: src/opsatlas/sql/tool.py, src/opsatlas/sql/predict.py (runner: one prediction per item, JSON summary with latency, tokens/s and peak Ollama RSS), src/opsatlas/config.py (`load_repair_max_retries`), config/thresholds.yaml (`sql.repair_max_retries`), tests/unit/test_sql_tool.py, tests/unit/test_sql_predict.py, docs/adr/0009-sql-generator-prompt-and-repair-loop.md (§3).
- Verified with:
  - `python3 -m pytest -q tests/unit/test_sql_tool.py tests/unit/test_sql_predict.py`: 46 passed (fake LLM, fake executor, real guard on the contract catalogs).
  - Full suite: 2048 passed, 1 failed (the known tester test `tests/eval/test_step2_report.py::test_table_covers_every_threshold_with_current_value`).
  - `ruff check src tests/unit`: pass. `mypy` strict: no issues in 70 files.
  - End to end on the live DB and Ollama: 3 models x 13 items, numbers in T-034.
- Numbers (smoke, N=2): 1 repair used in 39 runs. qwen3.5:4b SQL-106 got 42803 (grouping error), was repaired on attempt 2, and the result matched expected. 0 repairs for the other two models. No `blocked`, `failed` or `llm_error` outcomes. Statuses: coder 12 ok / 1 no_data. phi4 7 ok / 3 no_data / 2 cannot_answer / 1 not_allowed. qwen3.5 8 ok / 1 no_data / 3 cannot_answer / 1 not_allowed.
- Command for the tester (repair ablation): `python3 -m opsatlas.sql.predict --model <tag> --max-repairs <0|1|2> --out <path>.jsonl > <path>.summary.json`. Refusal for the APR-009 metric = `refusal: true` in the row (cannot_answer, not_allowed or no_data).
- ADRs: docs/adr/0009-sql-generator-prompt-and-repair-loop.md.
- Open questions:
  - G2 (T-038): `sql.repair_max_retries` = 2 is provisional until the N=0/1/2 ablation.
  - The rule "never retry column_not_in_catalog" also refuses columns that exist in no table. These are hallucinations, not permission problems. Fixing this needs the guard to split the reason into hidden-from-role vs nonexistent. That is a guard change for a later task with G2 sign-off. T-037 should count how many answerable items end in `not_allowed` with this reason.
  - `ToolResult.as_result()` returns `{"error": {"sqlstate", "message", "status"}}` for non-row outcomes. A guard-level not_allowed has sqlstate null, not 42501. The tester's scorer should use the `refusal` flag for unanswerable items, not the 42501 sqlstate.
