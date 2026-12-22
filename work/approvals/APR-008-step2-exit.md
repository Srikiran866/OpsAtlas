---
id: APR-008
gate: G3
status: approved
requested_by: manager
blocks: [Step 3]
---
## Decision needed
Accept the Step 2 exit report eval/reports/step2-report.md and start Step 3 (Text-to-SQL).

## Summary
- Product retrieval: arctic-embed-s + hybrid (B), no reranker. recall@5 0.969, section recall@5 0.922, MRR 0.851, p95 41 ms, 306 MB.
- A->B recall@5 +0.047 [+0.008, +0.093]. B->C (reranker) no significant recall@5 change, +0.4 s per query, so C is not shipped.
- Security: 1,020 retrievals, 0 leaks (95% upper bound 0.29%); 369 direct SQL attacks: 0 hidden rows, 189 denied. 4 known gaps carried to the Step 3 SQL guard (docs/plan.md).
- Planted injections reach the top 5 for their targets (15/15): defence must be in generation (Step 3/4).
- Depends on APR-006 (embedding model) and APR-007 (thresholds).

## Human response

Approved by kiran on 2026-12-22 (decision card: Approve and start Step 3).
