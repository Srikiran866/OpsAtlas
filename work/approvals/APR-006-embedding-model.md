---
id: APR-006
gate: G2
status: approved
requested_by: manager
blocks: [T-019, T-020]
---
## Decision needed
Embedding model for OpsAtlas retrieval (eval/reports/step2-embed-bakeoff.md).

## Evidence (205 items, 129 answerable; 0 leaks for all)
| | MiniLM-L6-v2 | arctic-embed-s | bge-small-v1.5 |
|---|---|---|---|
| recall@5 | 0.922 [0.868,0.961] | 0.922 [0.868,0.969] | 0.891 |
| section recall@5 | 0.822 | 0.907 | 0.814 |
| recall@1 | 0.682 | 0.752 | 0.674 |
| query p95 | 13.8 ms | 26.8 ms | 22.8 ms |
| truncated chunks | 8 | 1 | 1 |
Paired recall@5 difference MiniLM vs arctic: 0.000 [-0.047, +0.047]. Paired section recall@5: arctic better by 0.085 [0.023, 0.147] (14 items only arctic gets vs 3), concentrated in whole_table items MiniLM truncates at 256 tokens.

## Options
1. arctic-embed-s: equal recall@5, significantly better section-level recall; +13 ms p95 (still ~27 ms).
2. all-MiniLM-L6-v2: what the pre-set rule picks (tie on recall@5 -> faster/smaller); needs a real-tokenizer chunk limit to stop truncating tables.

## Recommendation
Option 1. The pre-set rule only looked at recall@5; section recall finds the right part of the doc, which the Step 4 composer needs for citations, and the difference is statistically significant. 13 ms is negligible next to an LLM call. Rule refinement for future bake-offs: break ties on recall@5 with the next metric that differs significantly before falling back to speed.

## Human response

Approved by kiran on 2026-12-22 (decision card): arctic-embed-s.
