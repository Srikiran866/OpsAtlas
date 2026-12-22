---
id: T-014
title: Eval harness: metrics, runner, reports
owner: tester
step: 2
status: todo
depends_on: ['T-013']
needs_approval: null
review_round: 0
---
## Goal
Eval harness: metrics, runner, reports (APR-004).

## Acceptance criteria (each must be checkable)
- [ ] eval/run.py CLI `python -m eval.run --system <name> --datasets docs,cross,adversarial [--subset ci] [--with-planted]`
- [ ] eval/metrics.py: recall@1/5/10 counting acceptable_doc_ids, section recall@5, MRR@10, leak count, refusal-retrieval correctness, latency p50/p95, peak RAM, bootstrap 95% CIs (2000, fixed seed)
- [ ] eval/retriever_protocol.py: retrieve(query, persona, k) -> list[RetrievedChunk(chunk_id, doc_id, section, score)]
- [ ] Fake retrievers: oracle (recall@5 1.0, 0 leaks), random (near analytic chance), leaky (exact leak count reported)
- [ ] Reports eval/reports/<date>-<system>-<gitsha>.json+.md with dataset sha256s, seeds, breakdown by role/persona/hazard; identical metric JSON on rerun
- [ ] --subset ci sized from measured runtime to run under 2 minutes
- [ ] tests/data/test_frozen.py: every hash in data/FROZEN.json matches

## Decisions made (and the data behind them)
-

## Handoff (filled by owner)
- Files changed:
- Verified with (command + result):
- Numbers:
- Open questions:
