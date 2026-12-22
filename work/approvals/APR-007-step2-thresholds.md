---
id: APR-007
gate: G2
status: approved
requested_by: manager
blocks: [Step 3 start]
---
## Decision needed
Mark the Step 2 threshold values final or provisional, per the evidence table in eval/reports/step2-report.md (section 3) and eval/reports/step2-thresholds.json (19 values, each with its evidence file).

## Proposed
- Final: store.embedding_dim 384, store.hnsw_m 16, store.hnsw_ef_construction 64, retrieval.rrf_k 60 (grid: recall@5 0.961-0.969 over k 10-100 and depth 20-100, flat), retrieval.dense_candidates 50, retrieval.keyword_candidates 50 (plateau: 50 = 100, 20 loses 1-2 items), retrieval.max_query_chars 2000, chunking.max_tokens 256 (with arctic: 1 of 841 chunks truncated).
- store.hnsw_ef_search: raise 100 -> 200 and keep the exact-scan fallback. Evidence: the fallback fired on 10 of 205 queries at ef100 in the eval runs; ef200 was never short in any run; latency difference under 1 ms.
- Stay provisional, with the step that measures them: store.statement_timeout_ms (Step 3), embed.batch_size and docker.* (Step 4, on the laptop), chunking.overlap_tokens (never applies: 0 sections split), rerank.candidates (reranker not shipped; data says 20 if revived).
- Caveat: retrieval.* were chosen on the eval set. The sensitivity grid shows a plateau, so the overfitting risk is low, and Step 4's end-to-end eval re-checks it.

## Human response

Approved by kiran on 2026-12-22 (decision card: Approve and start Step 3).
