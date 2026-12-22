---
id: T-014
title: "Eval harness - metrics, runner, reports"
owner: tester
step: 2
status: review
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

## Handoff (Manager, from tester report 2026-12-22)
- Built eval/{retriever_protocol,corpus,metrics,fakes,run}.py; 205 eval items by default (docs 120, cross 30, adversarial 55), 220 with planted.
- Fakes: oracle recall@5 1.0 / 0 leaks; random recall@10 0.264 single seed (40-seed mean 0.171 vs analytic 0.169); leaky 94 leaks caught exactly.
- CI subset currently = all 205 items (0.43 s); recalibrate with system C.
- Frozen combined hash: Manager recorded the method in data/FROZEN.json ("combined_hash_method"); test must use it.
- Decision: retrieving an item's forbidden target always counts as a leak. Peak RAM = whole-process ru_maxrss for now.
