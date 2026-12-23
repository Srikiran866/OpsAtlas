---
id: APR-010
gate: G2
status: approved
requested_by: manager
blocks: [Step 3 exit]
---
## Decision needed
Mark the Step 3 thresholds final or provisional per eval/reports/step3-thresholds.json (evidence in eval/reports/step3-text2sql.md, "Final configuration").

## Proposed final
- sql.linker_top_k 6: all needed tables found on 102/102 (k=5: 0.951).
- sql.linker_keyword_weight 0.5: flat from 0.5 to 2.0.
- sql.statement_timeout_ms 2000: 793 model queries, p95 6.2 ms, max 69 ms, 0 timeouts.
- sql.allowed_functions (33): 0/102 false blocks, 10,521/10,521 fuzz attacks blocked.
- sql.repair_max_retries 2: +3 items vs 0 repairs (not significant, p=0.25), never worse; cost about 10 s p95.
- llm.temperature 0 / seed 42: same-order repeat gives 120/120 identical.
- fewshot.max_question_cosine 0.78 / max_sql_jaccard 0.56: set at the golden-pair p99, so no example is closer to a golden item than 99% of golden items are to each other.

## Stay provisional
- sql.row_cap 100: revisit in Step 4 (largest golden result 17 rows).
- llm.num_ctx 4096, num_predict 384, timeout_s 180, retries 2: confirm on the laptop.

## Human response

Approved by kiran on 2026-12-23 (decision card: Approve as proposed).
