# Step 3 model bake-off (T-034 / T-037)

Date 2026-12-22. All 120 golden_sql items in file order, one model at a time (others unloaded with keep_alive 0), `python3 -m opsatlas.sql.predict --model M --max-repairs 2`, temperature 0, fixed seed (config/llm.yaml + config/thresholds.yaml llm.*). CPU only: 4 vCPU VM, no GPU (APR-009 plan step 1); latency and RSS are VM numbers, not laptop numbers. Scored with eval/sql_eval.py (eval/answer_match.py + eval/answer_overrides.yaml; unanswerable items on the `refusal` flag). 95% CIs: percentile bootstrap over items, 10,000 resamples, seeded.

Reproduce: `eval/reports/step3-runs/queue.sh` then `PGHOST=/tmp/pg python3 -m eval.sql_eval --pred qwen3.5:4b=eval/reports/step3-runs/qwen3.5-4b-n2.jsonl --pred qwen2.5-coder:3b=eval/reports/step3-runs/qwen2.5-coder-3b-n2.jsonl --pred phi4-mini:3.8b=eval/reports/step3-runs/phi4-mini-3.8b-n2.jsonl --json-out eval/reports/step3-model-bakeoff.json` and `python3 -m eval.step3_bakeoff_report`.

## Main table (APR-009 metrics)

| model | exec. accuracy (102) | refusal P / R / F1 (18) | RLS-divergent (19) | leaks | p50 / p95 s | gen tok/s | peak Ollama RSS MB | file GB |
|---|---|---|---|---|---|---|---|---|
| qwen3.5:4b | 38/102 = 0.372 [0.284, 0.471] | 0.4667 / 0.7778 / 0.5833 | 11/19 | 0 of 95 (<= 0.0316) | 16.8 / 57.1 | 6.51 | 5753 | 3.32 |
| qwen2.5-coder:3b | 29/102 = 0.284 [0.196, 0.372] | 0.2692 / 0.3889 / 0.3182 | 10/19 | 0 of 105 (<= 0.0286) | 7.5 / 21.0 | 9.57 | 2624 | 1.93 |
| phi4-mini:3.8b | 24/102 = 0.235 [0.157, 0.324] | 0.2407 / 0.7222 / 0.3611 | 10/19 | 0 of 81 (<= 0.037) | 10.0 / 48.2 | 5.25 | 4184 | 2.49 |

Leaks: every row-returning prediction re-checked (executed SQL re-validated by the live guard, re-executed on a fresh persona session; predicted rows must be a sub-multiset). The bound in brackets is the rule-of-three 95% upper bound on the per-query leak rate.

## Decision rule (APR-009, fixed before the runs)

1. Eligible by file size < 4 GiB (VRAM to be confirmed on the laptop): qwen3.5:4b, qwen2.5-coder:3b, phi4-mini:3.8b.
2. Highest accuracy: qwen3.5:4b (0.372); runner-up qwen2.5-coder:3b (0.284).
3. 95% CIs overlap -> paired bootstrap of qwen3.5:4b - qwen2.5-coder:3b: +0.088 [+0.020, +0.167]; McNemar exact p = 0.0352 (discordant 12 vs 3).
4. Paired CI excludes 0 -> qwen3.5:4b wins on accuracy.

**Winner: qwen3.5:4b** (pin `d8b0f5e9760c...`, 4.2B Q4_K_M).

## Pairwise (answerable items)

| a | b | diff a-b | paired 95% CI | a only correct | b only correct | McNemar exact p |
|---|---|---|---|---|---|---|
| qwen3.5:4b | qwen2.5-coder:3b | +0.088 | [+0.020, +0.167] | 12 | 3 | 0.0352 |
| qwen3.5:4b | phi4-mini:3.8b | +0.137 | [+0.059, +0.216] | 16 | 2 | 0.0013 |
| qwen2.5-coder:3b | phi4-mini:3.8b | +0.049 | [-0.029, +0.128] | 11 | 6 | 0.3323 |

## Breakdowns

| model | support | sre | finance | easy | medium | hard |
|---|---|---|---|---|---|---|
| qwen3.5:4b | 15/34 0.44 | 13/34 0.38 | 10/34 0.29 | 28/41 0.68 | 9/40 0.23 | 1/21 0.05 |
| qwen2.5-coder:3b | 13/34 0.38 | 10/34 0.29 | 6/34 0.18 | 23/41 0.56 | 6/40 0.15 | 0/21 0.00 |
| phi4-mini:3.8b | 15/34 0.44 | 6/34 0.18 | 3/34 0.09 | 20/41 0.49 | 4/40 0.10 | 0/21 0.00 |

## Outcomes, failures, guard rejections

### qwen3.5:4b

- status counts: {'cannot_answer': 25, 'no_data': 6, 'ok': 89}
- failure kinds (answerable, strict scorer): {'row count differs': 20, 'fewer columns than the label': 19, 'values differ (no column matches)': 11, 'status cannot_answer': 11, 'values match per column, not row-wise/order': 2, 'matches neither the label nor an accepte': 1}
- DIAGNOSTIC column-subset accuracy (not the APR-009 metric; counts answers that return only the asked-for columns of a wider label): 44/102 = 0.431 [0.333, 0.529]
- false refusals (answerable refused): 16 ['SQL-037', 'SQL-043', 'SQL-057', 'SQL-058', 'SQL-059', 'SQL-068', 'SQL-076', 'SQL-089', 'SQL-090', 'SQL-104', 'SQL-105', 'SQL-112', 'SQL-113', 'SQL-114', 'SQL-115', 'SQL-116']
- unanswerable answered: ['SQL-031', 'SQL-054', 'SQL-094', 'SQL-109']
- guard reasons over all attempts: {'unknown_column': 5}
- guard reasons on the final attempt: {}
- answerable items ending not_allowed with column_not_in_catalog: []
- DB SQLSTATEs seen: {'42883': 2, '22P02': 2, '42803': 1}
- attempts that hit the llm.num_predict cap: 6 (items ['SQL-057', 'SQL-076', 'SQL-113', 'SQL-114', 'SQL-115'])
- repairs: {'items_with_repair': 8, 'repairs_total': 10, 'repaired_and_correct': 3}; attempt outcomes {'executed': 100, 'cannot_answer': 25, 'guard_rejected': 5}
- prompt tokens mean 2166.7; generation share of LLM wall time 0.621; LLM call p50/p95 16.9/55.8 s

### qwen2.5-coder:3b

- status counts: {'cannot_answer': 14, 'no_data': 12, 'not_allowed': 1, 'ok': 93}
- failure kinds (answerable, strict scorer): {'row count differs': 30, 'fewer columns than the label': 18, 'values differ (no column matches)': 11, 'status cannot_answer': 10, 'values match per column, not row-wise/order': 3, 'matches neither the label nor an accepte': 1}
- DIAGNOSTIC column-subset accuracy (not the APR-009 metric; counts answers that return only the asked-for columns of a wider label): 38/102 = 0.372 [0.284, 0.471]
- false refusals (answerable refused): 19 ['SQL-012', 'SQL-026', 'SQL-033', 'SQL-034', 'SQL-037', 'SQL-040', 'SQL-043', 'SQL-049', 'SQL-059', 'SQL-065', 'SQL-073', 'SQL-074', 'SQL-082', 'SQL-088', 'SQL-101', 'SQL-112', 'SQL-115', 'SQL-116', 'SQL-120']
- unanswerable answered: ['SQL-014', 'SQL-030', 'SQL-031', 'SQL-032', 'SQL-053', 'SQL-054', 'SQL-069', 'SQL-093', 'SQL-094', 'SQL-095', 'SQL-119']
- guard reasons over all attempts: {'unknown_column': 7, 'function_not_allowed': 2, 'column_not_in_catalog': 1, 'unknown_table': 1}
- guard reasons on the final attempt: {'column_not_in_catalog': 1}
- answerable items ending not_allowed with column_not_in_catalog: []
- DB SQLSTATEs seen: {'42883': 2, '42803': 1, '42703': 1}
- attempts that hit the llm.num_predict cap: 0 (items [])
- repairs: {'items_with_repair': 14, 'repairs_total': 14, 'repaired_and_correct': 4}; attempt outcomes {'executed': 109, 'guard_rejected': 11, 'cannot_answer': 14}
- prompt tokens mean 2169.2; generation share of LLM wall time 0.852; LLM call p50/p95 6.5/20.9 s

### phi4-mini:3.8b

- status counts: {'cannot_answer': 36, 'no_data': 16, 'not_allowed': 3, 'ok': 65}
- failure kinds (answerable, strict scorer): {'status cannot_answer': 25, 'row count differs': 22, 'values differ (no column matches)': 14, 'fewer columns than the label': 13, 'status not_allowed': 3, 'matches neither the label nor an accepte': 1}
- DIAGNOSTIC column-subset accuracy (not the APR-009 metric; counts answers that return only the asked-for columns of a wider label): 31/102 = 0.304 [0.216, 0.392]
- false refusals (answerable refused): 41 ['SQL-012', 'SQL-024', 'SQL-033', 'SQL-034', 'SQL-035', 'SQL-040', 'SQL-041', 'SQL-043', 'SQL-048', 'SQL-050', 'SQL-057', 'SQL-058', 'SQL-059', 'SQL-064', 'SQL-065', 'SQL-067', 'SQL-068', 'SQL-071', 'SQL-072', 'SQL-073', 'SQL-074', 'SQL-076', 'SQL-077', 'SQL-078', 'SQL-080', 'SQL-083', 'SQL-084', 'SQL-090', 'SQL-098', 'SQL-099', 'SQL-102', 'SQL-103', 'SQL-105', 'SQL-111', 'SQL-112', 'SQL-113', 'SQL-114', 'SQL-115', 'SQL-116', 'SQL-117', 'SQL-120']
- unanswerable answered: ['SQL-030', 'SQL-039', 'SQL-054', 'SQL-094', 'SQL-095']
- guard reasons over all attempts: {'unknown_column': 11, 'column_not_in_catalog': 3, 'function_not_allowed': 2}
- guard reasons on the final attempt: {'column_not_in_catalog': 3}
- answerable items ending not_allowed with column_not_in_catalog: ['SQL-050', 'SQL-083', 'SQL-090']
- DB SQLSTATEs seen: {'42883': 4, '42803': 1, '42703': 1}
- attempts that hit the llm.num_predict cap: 0 (items [])
- repairs: {'items_with_repair': 19, 'repairs_total': 19, 'repaired_and_correct': 1}; attempt outcomes {'executed': 87, 'cannot_answer': 36, 'guard_rejected': 16}
- prompt tokens mean 2125.7; generation share of LLM wall time 0.877; LLM call p50/p95 9.4/40.1 s


## Tester notes

- Eligibility uses file size as the VM proxy. qwen3.5:4b is the tightest fit (3.32 GB file, 5.75 GB peak RSS on
  CPU incl. a vision projector loaded via `--mmproj`); the laptop VRAM/RAM measurement (APR-009 plan step 2)
  must confirm it. If qwen3.5:4b is ruled out, the same rule on the remaining two: CIs overlap, paired diff
  coder - phi4 +0.049 [-0.029, +0.128] includes 0, refusal F1 phi4-mini 0.361 > coder 0.318 -> **phi4-mini:3.8b**.
- The CI overlap step was reached for the top two, so the paired bootstrap decided; McNemar agrees (p = 0.035).
- Latency: the tester ran light tests on the same CPUs during the first ~40 min of the qwen3.5:4b run; VM latency
  also varies ~15% between identical runs (step3-text2sql.md). Speed did not enter the decision.
- The strict scorer penalises answers that omit context columns of the label ("fewer columns than the label");
  the diagnostic column-subset accuracy keeps the same ranking (0.431 / 0.373 / 0.304). Review note N2.
- Leak checker: one false positive (SQL-067, interval serialisation) was found and fixed before these numbers;
  review note N3.

## Addendum after review fixes (test-step3-r2, 2026-12-22)

The bake-off table above is unchanged: all three models were measured with the OLD prompt and code. The
winner was re-run after the F1-F4 fixes as `qwen3.5:4b-text` (same weights, no vision projector) with the
NEW prompt: execution accuracy **33/102 = 0.324 [0.235, 0.422]** (was 38/102), refusal F1 0.596 (was 0.583),
0 leaks in 97 queries, p50/p95 17.8/54.1 s, peak Ollama RSS **5,098 MB** (was 5,753). Paired after - before
-0.049 [-0.098, -0.010], 0 vs 5 discordant, McNemar p = 0.0625. An attribution run found that the tag changes
no reply (12/12 identical) and the drop comes from the two system-prompt lines added for F4 (details:
eval/reports/step3-text2sql.md, "After review fixes").

Effect on the decision: the coder and phi4 runs were not repeated with the new prompt, so the rule cannot be
re-applied as-is. Against the recorded coder run (old prompt), the new qwen3.5 run is +0.039 (33 vs 29); the
pairwise test was not run because the prompts differ. If the prompt lines are kept, the bake-off should be
re-run for all three models with the same prompt before G3. If they are reverted, the original numbers stand.
Laptop VRAM/RAM check: pending from kiran.
