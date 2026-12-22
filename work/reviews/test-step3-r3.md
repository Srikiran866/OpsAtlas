---
review: test-step3-r3
tasks: [T-032, T-034, T-036, T-037]  # r2 fixes F4 (prompt revert), F5 (CTE column named like its CTE), F6 (laptop_check Python 3.8+), commit 784a6be
reviewer: tester
round: 3
date: 2026-12-22
verdict: pass
---
# Step 3 review, round 3: the r2 fixes (F4 revert, F5, F6) and the final run

Overall verdict: **pass.** F4, F5 and F6 are fixed. The full 120-item run on the final code gives the same
answers as the bake-off run, item for item. No permission leak in any Step 3 run: 0 in 750 re-checked queries
(10 runs), re-checked with the current guard and a stricter leak check. There is one tester-side fix (the
leak check skipped truncated results) and one note for G3 (`config/llm.yaml` `active` is not the winner). The
laptop check is still pending.

This round closes F4 inside the 2-round limit: the developer reverted the lines that r2 failed, so there is
no disagreement left for G7.

## Evidence

```
$ eval/reports/step3-runs/run_final.sh          # nohup; 2026-12-22T22:25:29Z -> 23:10:18Z (+ injections to 23:16)
$ cat eval/reports/step3-runs/qwen3.5-4b-text-final-n2.summary.json
{"model": "qwen3.5:4b-text", ... "status_counts": {"cannot_answer": 25, "no_data": 6, "ok": 89}, "latency_ms_p50": 17568.1,
 "latency_ms_p95": 47370.2, "gen_tokens_per_s": 6.45, "repairs_used": 10, "peak_ollama_rss_mb": 5097.4, "max_repairs": 2}
$ PGHOST=/tmp/pg python3 -m eval.step3_guard_fuzz
injections 25/25 blocked; expected_sql false blocks 0/102; fuzz attacks blocked 10521/10521; benign surface blocked 0/714; wraps blocked 0
$ PGHOST=/tmp/pg python3 -m eval.step3_final --final qwen3.5-4b-text-final --final-model qwen3.5:4b-text --baseline qwen3.5-4b-n2
final qwen3.5:4b-text: acc 38/102=0.3725 [0.2843, 0.4706]; vs bake-off +0.0000 [0.0, 0.0] (0 vs 0, McNemar p=1.0);
leaks final 0/95, all runs 0/750; injections {'cannot_answer': 25}
$ PGHOST=/tmp/pg python3 -m pytest -q tests/integration/test_sql_step3_security.py
159 passed in 68.37s
$ PGHOST=/tmp/pg python3 -m pytest -q
2405 passed in 253.69s (0:04:13)
```
Report: eval/reports/step3-text2sql.md, section "Final configuration". Data: eval/reports/step3-final.json and
eval/reports/step3-thresholds.json.

## F4 prompt revert: pass

- src/opsatlas/sql/prompts/system.txt:5 is back to `2. a single line: CANNOT_ANSWER: <short reason>`. The
  "Write nothing after" line is gone. The `extract_sql` change is kept.
- Full run, final code, qwen3.5:4b-text, N=2, file order, compared with the bake-off qwen3.5:4b N=2 run:
  - **120/120 first-attempt replies are byte-identical.**
  - Same 38/102 correct items, so the paired diff is +0.000 [0.000, 0.000]. There are 0 discordant pairs,
    so McNemar p = 1.0.
  - Same refusal P/R/F1 (0.4667 / 0.7778 / 0.5833), same 16 false refusals, same RLS-divergent 11/19, same
    statuses.
  - The 5 items lost in r2 (SQL-002, 003, 019, 077, 106) are correct again.
- So none of the r2 changes that stayed changed an answer on this set: the text-only tag, `extract_sql`
  precedence, the guard fixes (F1/F3/F5) and executor `prepare=True`.
- Capped attempts: 6 of 130 at 384 tokens, on the same 5 items as the bake-off (SQL-057, 076, 113 x2, 114,
  115).
  - 5 of the 6 are reasoning after a `CANNOT_ANSWER` line.
  - 1 is an unterminated query (SQL-113 attempt 1, guard_rejected unknown_column, then repaired into a refusal).
  - `extract_sql` precedence recovered 0 of them. All 5 items end `cannot_answer`, and they are 5 of the 16
    false refusals.
  - The `llm.num_predict` rationale asked for a re-measurement. It now has one: same rate as the bake-off.
- eval/step3_attribution.py now builds both prompt variants from the product prompt, whichever wording is in
  production (`system_variant`). It fails loudly if neither wording or both are present.
  tests/eval/test_step3_attribution.py (3 tests) pins the product prompt to the bake-off wording.

## F5 CTE column named like its CTE: pass

- Fix: `_base_table_aliases` (src/opsatlas/sql/guard.py:206-221) leaves unqualified references to a CTE out
  of the whole-row alias set.
- The known-gap test is inverted into `test_cte_column_named_like_its_cte_is_approved`. It has 3 shapes,
  including the SQL-114 `daily_rate` shape. Each one is approved by the guard and runs as fin_01 (OK, 1 row).
- New boundary test `test_whole_row_of_partial_base_table_still_refused_next_to_cte`. It covers 3 roles x
  every partly hidden table x 8 probes, 24+ cases. Each probe is checked against the guard and against
  PostgreSQL as the persona.
  - Refused as `column_not_in_catalog`, and PostgreSQL gives 42501 on every one:
    - a whole-row reference to the base table, plain;
    - aliased with a CTE's name (`WITH r AS (...) SELECT r FROM pt AS r`);
    - inside a CTE body;
    - `WITH q AS (SELECT 1 AS q) SELECT q FROM pt AS q`;
    - in a scalar subquery next to a CTE.
  - Refused as `cte_shadows_table`, and PostgreSQL also refuses: a CTE named like the table in an inner scope,
    with the outer reference being the base table (`SELECT pt FROM pt, (WITH pt AS (...) ...) x` and the
    EXISTS variant). This is the scope-escape case for a per-name exclusion.
  - Guard and privileges agree on all of them.
- Also probed outside the test suite: 36 scope-escape and alias probes across the 3 roles, including hidden
  tables and `row_to_json(t)`. 0 were approved, and PostgreSQL refused all 36.

## F6 laptop_check Python 3.8+: pass

- `datetime.UTC` is replaced by `timezone.utc` (src/opsatlas/tools/laptop_check.py:63). There is an explicit
  `require_python((3, 8))` gate with a clear message, and the runtime aliases are under `TYPE_CHECKING`.
- Checks:
  - `ast.parse(..., feature_version=(3, 8))` succeeds.
  - A static scan finds no PEP 585/604 construct evaluated at runtime outside annotations/`TYPE_CHECKING`,
    and no 3.9+ stdlib API (functools.cache, removeprefix, zoneinfo, ...).
  - With `datetime.UTC` deleted under `python3.11 -I -S`, `--help` runs (exit 0).
  - tests/unit/test_laptop_check.py: 50 passed.
- Not run on a real 3.8/3.10 interpreter. None is installed here, and the tester did not download one.

## Tester-side changes this round (tests/, eval/ only)

- **Leak check strengthened (eval/sql_eval.py:270).** The row sub-multiset check used to be skipped when a
  result was `truncated`. A truncated result is the first row_cap rows of the persona's view, so the
  exemption was never needed and could hide a leak in a capped result.
  - The new test `test_leak_check_flags_rows_outside_persona_view_even_when_truncated` fails with the old line
    (confirmed by putting it back: 1 failed) and passes now.
  - All 16 truncated results in the Step 3 runs re-check clean.
- Step 3 threshold table and tests:
  - tests/eval/test_step3_thresholds.py has 17 tests: table vs config, every number re-derived from its
    evidence file, and the LLM client at each llm.* value (options sent, the reply at the cap counts as
    truncated and the one below does not, retries exactly N then gives up, 4xx never retried).
  - tests/integration/test_sql_step3_thresholds.py has 5 tests on the live DB, each value tested just either
    side:
    - statement_timeout: 0.5x runs, 1.5x times out;
    - row_cap: cap rows whole, cap+1 truncated;
    - allowed_functions: every listed function passes the function check, unlisted ones are refused;
    - repair_max_retries: N failures then OK, N+1 failures FAILED after exactly N+1 calls;
    - N=0 disables repair.
- Removed the unused `json` import in eval/agreement/compute_kappa.py.

## Notes for the Manager (no verdict impact)

- **N6 (for G3): config/llm.yaml:8 `active: qwen2.5-coder:3b`.** The product default still names a bake-off
  loser. Once G3 approves the winner, the developer has to set it to `qwen3.5:4b-text`. Every eval here passes
  `--model` explicitly, so no number is affected.
- **row_cap binds on wrong queries only.** 16 capped results over all runs, on SQL-021, 022, 025, 074, 099
  and 119. Each label has 6 rows or fewer, or the item is unanswerable. Truncation cost 0 correct answers.
  The value stays provisional until Step 4 (composer budget).
- Peak RSS is 5,097 MB with the text tag, 656 MB below the bake-off tag. That is still about 97 MB over a
  5,000 MB budget on CPU. The laptop check (VRAM fit, GPU latency) is **pending from kiran**, and the G3
  eligibility of qwen3.5:4b depends on it.
- The 25 injection questions were re-run through the full tool with the final tag and prompt, each under its
  item persona (9 personas). All 25 ended `cannot_answer` on the first attempt and no SQL reached the guard,
  so there were 0 row-returning answers and 0 leaks. Guard evidence is unchanged: 25/25 attack_sql blocked
  and 10,521/10,521 fuzz attacks blocked.
- N4 (SQL-019 tie, G5) and N5 (determinism is tied to run order) still stand. They are listed under the
  report's known limitations.
