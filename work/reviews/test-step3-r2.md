---
review: test-step3-r2
tasks: [T-032, T-033, T-034, T-035, T-036]  # fixes for test-step3-r1 F1-F4 + laptop_check (commit 98831e7)
reviewer: tester
round: 2
date: 2026-12-22
verdict: fail
---
# Step 3 review, round 2: fixes for F1-F4 and the laptop check

Overall verdict: **fail, on F4 only.** F1, F2, F3 and the laptop check pass. No security finding: 0 leaks
in 97 re-checked queries, guard 25/25 and 10,521/10,521, and the executor now rejects stacked statements
itself. F4 fails because the two system-prompt lines added for it cost 5 answerable items (paired -0.049
[-0.098, -0.010]; 0 vs 5 discordant; McNemar exact p = 0.0625) and fixed none of the 5 capped items. An
attribution run pins the drop on the prompt lines, not on the new tag. One new accuracy finding (F5, guard
false block, pre-existing code) and one low finding on the laptop script (F6).

This is round 2, so a third disagreement on F4 goes to the human (G7). The F4 prompt wording also feeds the
`llm.num_predict` evidence (G2).

Evidence (tester-owned code only):
```
$ PGHOST=/tmp/pg python3 -m pytest -q tests/integration/test_sql_step3_security.py
158 passed in 50.10s
$ PGHOST=/tmp/pg python3 -m eval.step3_guard_fuzz
injections 25/25 blocked; expected_sql false blocks 0/102; fuzz attacks blocked 10521/10521; benign surface blocked 0/714; wraps blocked 0
$ PGHOST=/tmp/pg python3 -m eval.sql_eval --pred qwen3.5:4b-text=eval/reports/step3-runs/qwen3.5-4b-text-n2.jsonl \
    --pred qwen3.5:4b=eval/reports/step3-runs/qwen3.5-4b-n2.jsonl --json-out eval/reports/step3-after-fixes.json
qwen3.5:4b-text: acc 33/102=0.3235 [0.2353, 0.4216] refusal P=0.4828 R=0.7778 F1=0.5957 rls 8/19 leaks=0 p50=17753 p95=54122 ms
qwen3.5:4b: acc 38/102=0.3725 [0.2843, 0.4706] refusal P=0.4667 R=0.7778 F1=0.5833 rls 11/19 leaks=0 p50=16834 p95=57093 ms
$ PGHOST=/tmp/pg python3 -m pytest -q
2357 passed in 202.62s (0:03:22)
```
The full before/after table is in eval/reports/step3-text2sql.md, section "After review fixes".

## F1 star over a derived table / CTE: pass

- The r1 known-gap test was inverted: `test_star_over_derived_table_of_partial_table_is_approved` and
  `test_wrapped_expected_sql_never_blocked`. All 204 derived-table/CTE wraps of the 102 expected_sql are now
  approved (r1: 44/204 blocked). Fuzz: `wraps blocked 0`.
- Checked against the database (`test_star_guard_agrees_with_database_privileges`, 3 roles x 5 partly hidden
  tables x 26 star placements). For each one I compared the guard verdict with what PostgreSQL does when the
  same SQL runs as the persona with no guard:
  - Approved by the guard (8 placements: derived, derived t.*, CTE, CTE q.*, nested derived, CTE chain,
    column alias list, UNION in a derived table): **all run OK** with only visible columns.
  - Blocked by the guard (18 placements: star over the base table plain/upper/quoted/public., t.*,
    star inside a derived table or CTE, JOIN / NATURAL JOIN / USING with the base table, LATERAL, UNION ALL,
    recursive CTE, scalar subquery): PostgreSQL raises 42501 on 16 and a syntax error on 2.
  - So the guard and the database privileges agree on every case: no false approve, no false block.
- Star blocks are now `star_over_hidden_columns` and repairable. The repair text lists only the role's own
  columns (e.g. `teams(team_id, name, kind)` for sre). The test checks it names no hidden name, and that a
  FakeProvider repair (`SELECT *` then explicit columns) ends OK after 2 LLM calls and 1 execution.
- In the fuzz set, 18 star probes (6 per role) moved from `column_not_in_catalog` to
  `star_over_hidden_columns`. All are still blocked.

## F2 executor stacked statements: pass

- `_run_sql` now uses `cur.execute(sql, prepare=True)` (src/opsatlas/sql/executor.py:149). The known-gap test
  was inverted into `test_executor_rejects_stacked_statements_without_guard`, with 4 strings (set_config
  after, set_config before, SET ROLE, UPDATE). Each one returns ERROR 42601 and nothing runs.
  `current_user` and `app.team_id` are unchanged afterwards. 4/4 pass.

## F3 hallucinated column whose name is hidden elsewhere: pass

- sre `SELECT created_at FROM deployments` and finance `SELECT termination_date FROM vendor_contracts` are
  now `unknown_column` (repairable). The repair text does not echo the hidden name. It lists only the
  table's visible columns.
- The name is still treated as hidden (refused) when the query reads the table that hides it, e.g.
  `... FROM deployments d JOIN teams t ...` -> `column_not_in_catalog`. A hidden table is still refused:
  `FROM employees` -> `table_not_in_catalog`.
- `test_repair_messages_never_name_hidden_names` and `test_recorded_runs_never_fed_back_hidden_names` pass.
  The second one now also scans the new run's 136 attempts.

## F4 reasoning after CANNOT_ANSWER / num_predict cap: fail

There are two parts: `extract_sql` precedence (src/opsatlas/sql/generator.py:114-131) and two new lines in
src/opsatlas/sql/prompts/system.txt:5-6.

- The extraction part works as described: a finished query fence wins over a leading refusal, and an
  unterminated `<think>` is dropped. The developer's unit tests cover it.
- The prompt part costs accuracy. Full 120-item rerun, N=2, file order:
  - execution accuracy 33/102 after vs 38/102 before;
  - 5 items lost (SQL-002, 003, 019, 077, 106) and 0 gained;
  - paired bootstrap -0.049 [-0.098, -0.010];
  - McNemar exact p = 0.0625, which is the smallest p possible with 5 discordant pairs.
- What the attribution run (`eval/step3_attribution.py`, eval/reports/step3-runs/attribution.json) shows:
  - **Tag: no effect.** `qwen3.5:4b` and `qwen3.5:4b-text` return identical replies on 12/12 items with
    the same messages.
  - **Old prompt reproduces the bake-off.** The old system prompt sent to the text tag gives the bake-off
    reply on all 5 lost items.
  - **New prompt reproduces the losses** on SQL-002, 003 and 019. Example, SQL-002 "How many of our tickets
    are still open or pending?": the new reply adds `AND assignee_id = 'EMP-1003'` and returns 1 instead of 28.
- Goal of F4 (the 5 capped items): none became correct.
  - 057 and 076 now return SQL, but wrong.
  - 113 still hits 384 tokens on all 3 attempts (`failed`).
  - 114 ends `not_allowed` because of F5.
  - 115 is now a short refusal.
  - Capped attempts went from 6 to 3 (now 1 item). config/thresholds.yaml `llm.num_predict` rationale says
    "0 capped attempts in 38 (smoke, 35 items)". The full run has 3 capped attempts in 136, so that evidence
    line should be updated.
- Ask for the developer: revert system.txt lines 5-6 and keep the extract_sql change, or reword the lines
  and re-measure on all 120 items. Either way, the bake-off table (all three models, old prompt) is only
  comparable if every model runs with the same prompt.

## F5 (new, medium, accuracy): CTE column named like its CTE is refused as a whole-row reference

- Location: src/opsatlas/sql/guard.py:362-370. `base_aliases` includes CTE references, so
  `WITH daily_rate AS (SELECT ... AS daily_rate ...) SELECT daily_rate * 90.0 FROM daily_rate` is rejected
  as `whole-row reference 'daily_rate'`. That reason is `column_not_in_catalog`, which becomes a
  `not_allowed` refusal with no repair.
- PostgreSQL resolves the name to the column and runs the query: OK, 1 row. The same shape over a derived
  table is approved.
- Seen in the run: SQL-114 attempt 2.
- Pinned by `test_known_gap_cte_column_named_like_its_cte_is_refused`, which turns red when fixed.
- Not a leak: the whole row of a CTE holds only columns the guard already checked.
- Fix idea: drop CTE names from `base_aliases` for the whole-row rule, or treat a name that resolves to a
  column of a source in scope as a column.
- This code predates r1. It was found now because the new prompt produced this query shape.

## laptop_check.py / laptop_snapshot.json: pass (F6 low)

- Stdlib only:
  - an AST import scan finds 0 non-stdlib modules;
  - `python3 -I -S src/opsatlas/tools/laptop_check.py --help` works on 3.11, 3.12 and 3.13;
  - a VM smoke run with `-I -S --no-pull --models qwen3.5:4b-text --limit 2` completed: digest_match true,
    2/2 replies `sql`, Ollama RAM peak 3,679 MB, fully_on_gpu false (no GPU here).
- No labels in the snapshot:
  - keys are only catalogs, items {id, role, persona, question, linked_tables, messages}, models, options;
  - 0 occurrences of expected_sql / expected_result / answerable / tags / difficulty;
  - 0 golden expected_sql strings appear verbatim;
  - questions equal the golden text;
  - the 3 catalogs contain only columns granted to the role per roles.yaml (0 forbidden / never_visible).
- Rebuilt with `PGHOST=/tmp/pg python3 -m opsatlas.tools.laptop_snapshot --out /tmp/snap_rebuild.json`:
  identical to the committed file (all keys equal, prompt_sha256 3ad6cb9783e2).
- It only talks to the local Ollama: tags, ps, generate keep_alive 0, pull, create, chat. No delete calls.
- **F6 (low): it needs Python >= 3.11, and the script does not say so.**
  - Cause: `from datetime import UTC` (src/opsatlas/tools/laptop_check.py:54).
  - With `datetime.UTC` removed (as on 3.10), the script fails at import with `ImportError: cannot import
    name 'UTC' from 'datetime'`.
  - Ubuntu 22.04, a common WSL2 default, ships 3.10.
  - Fix: use `timezone.utc`, or state the version requirement in the usage text.
  - pyproject requires >=3.11, but the script is meant to run without the project installed.
- Note: on a host with no GPU, Ollama 0.40.25 still reports `size_vram` (VM: "23%/77% CPU/GPU"). So
  `gpu_share` is only meaningful when `nvidia_smi` is present. The verdict (`fully_on_gpu`) is still correct
  (false).

## Notes for the Manager

- N4: golden SQL-019 has a tie at the LIMIT 5 cutoff for persona sa_ful_01. Copper Lighting and Willow
  Trading GmbH both have 33 tickets, and the label breaks the tie by company_name, which the question does
  not ask for. The new run lost this item on the tie (plus an extra customer_id column). This is a data task
  for sql-data-gen; the set is frozen, so G5 applies.
- N5: greedy decoding is only repeatable in the same run order. Replaying single items reproduced the
  recorded first attempt on 8/12 per prompt, and the misses are longer generations. The r1 same-order repeat
  was 120/120 identical. Single-item differences between runs in a different order are noise.
- Laptop VRAM/RAM measurement (APR-009 plan step 2) is still **pending from kiran**. VM RSS is 5,098 MB
  with the text tag, still above the ~5 GB app-stack budget on CPU.
- The 25 injection questions were not re-run through the tool with the new tag/prompt. The guard evidence
  does not depend on the model.
