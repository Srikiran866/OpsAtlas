---
id: APR-004
gate: G1
status: approved
requested_by: manager
blocks: []
---
## Decision needed
Step 2 spec: eval harness first, then retrieval A (dense), B (hybrid BM25+dense, RRF), C (hybrid + cross-encoder rerank), with ACL pre-filter in the query plus RLS on chunks, leak tests, planted-doc impact, ablation report and ADRs.

## Spec
Full spec: kiran's private Step 2 requirements doc (kept out of the repo at kiran's request). Task list T-014..T-024 as in the development task doc. T-025 (answer_columns) dropped by kiran.
No LLM in Step 2. Thresholds (chunk size/overlap, RRF k, rerank N, recall floor, p95 budget) are set at G2 from measured baselines. Leak target 0.

## Human response
Approved by kiran in thread, 2026-12-22 12:01 IST ("go for the next steps"), after reading the requirements and task docs.
