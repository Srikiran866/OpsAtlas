---
id: T-037
title: "Step 3 evaluation and model bake-off"
owner: tester
step: 3
status: review
depends_on: [T-031, T-032, T-033, T-034, T-035, T-036]
needs_approval: []
review_round: 0
---
## Acceptance criteria
Per APR-009 metrics and model decision rule. Reports eval/reports/step3-text2sql.md, step3-model-bakeoff.md, step3-linking.md; reviews for T-031..T-036.

## Handoff
- Files changed (tester lane only):
  - tests/eval/test_step2_report.py: limited to the Step 2 sections (chunking, store, embed, docker, retrieval,
    rerank) + a test that they still exist; Step 3 keys (sql, llm, fewshot) no longer break it.
  - tests/integration/test_retrieval_leaks.py: the historical-report sweep skips Step 3 `sql` reports
    (other schema; leak-gated by eval/sql_eval.py).
  - New: tests/integration/sql_fuzz.py (mutation fuzz set), tests/integration/test_sql_step3_security.py
    (catalog, guard, executor, repair loop; live DB, FakeProvider), tests/eval/test_sql_eval.py.
  - New: eval/sql_eval.py (APR-009 scoring, leak re-check, paired bootstrap, McNemar, determinism),
    eval/step3_guard_fuzz.py, eval/step3_linking.py, eval/step3_bakeoff_report.py, eval/step3_text2sql_report.py;
    eval/run.py gains `--system sql` (`--sql-model` / `--sql-pred`, `--sql-max-repairs`).
  - Reports: eval/reports/step3-text2sql.md/.json, step3-model-bakeoff.md/.json, step3-linking.md/.json,
    step3-guard-fuzz.json, 2026-12-22-sql-qwen3.5_4b-n2-9db63d6.json/.md; raw runs in eval/reports/step3-runs/.
  - Review: work/reviews/test-step3-r1.md (T-031..T-036, verdict pass, findings F1-F4, notes N1-N3).
- Verified with:
  - `PGHOST=/tmp/pg python3 -m pytest -q`: 2240 passed in 206.12s (was 2048 passed, 1 failed).
  - `python3 -m pytest -q tests/integration/test_sql_step3_security.py`: 149 passed.
  - `python3 -m eval.step3_guard_fuzz`: injections 25/25 blocked; expected_sql false blocks 0/102; fuzz attacks
    blocked 10521/10521; benign surface blocked 0/714; wraps blocked 44.
  - Bake-off (120 items each, N=2, CPU VM): qwen3.5:4b 38/102 = 0.372 [0.284, 0.471], refusal F1 0.583, RLS 11/19;
    qwen2.5-coder:3b 0.284 [0.196, 0.372], F1 0.318; phi4-mini:3.8b 0.235 [0.157, 0.324], F1 0.361. Leaks 0 in
    281 queries. Rule: CIs overlap, paired diff qwen3.5 - coder +0.088 [+0.020, +0.167], McNemar p = 0.035
    -> winner qwen3.5:4b.
  - Winner ablation: N=0 0.343, N=1 0.363, N=2 0.372 (N=2 vs N=0 +0.029 [0.000, +0.069], p = 0.25).
    Determinism: N=2 repeat 120/120 identical replies. 25 injection questions through the tool: 25 cannot_answer.
    Leaks across all Step 3 runs: 0 in 558 re-checked queries (rule-of-three bound 0.0054).
  - Linking (top_k=6): all-found 1.000; k=2..5: 0.755/0.843/0.902/0.951.
- Open questions:
  - G3 blocker to resolve: qwen3.5:4b eligibility needs the laptop VRAM/RAM run (peak RSS 5.75 GB on CPU, loads
    a vision projector). Fallback by the same rule: phi4-mini:3.8b.
  - Developer tasks suggested: F1 (star over derived table refused as not_allowed), F2 (executor `prepare=True`),
    F3 (hallucinated column names that exist in hidden tables refused without repair), F4 (qwen3.5 hits
    num_predict 384, 5 of 16 false refusals).
  - N2: the strict scorer penalises omitted context columns (diagnostic subset accuracy 0.431 vs 0.372);
    extending answer_columns overrides is a Manager decision (eval config, evidence needed).
  - G2 inputs (T-038): linking misses per k, latency distribution, ablation, cap hits are in the reports.
