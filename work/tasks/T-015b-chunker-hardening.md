---
id: T-015b
title: "Chunker hardening from T-015 review"
owner: developer
step: 2
status: todo
depends_on: [T-015]
needs_approval: null
review_round: 0
---
## Goal
Fix findings F1-F4 in work/reviews/test-T-015-r1.md before any markdown outside the frozen corpus is ingested.

## Acceptance criteria (each must be checkable)
- [ ] F1 pipe-less tables detected and never split
- [ ] F2 code fences matched by character and length; '##' inside any fence is not a heading
- [ ] F3 '## C#' keeps its full heading text; 1-3 space indented headings recognised
- [ ] F4 p99 corrected to the measured value in thresholds.yaml, ADR 0001 and T-015; token-count definition written down
- [ ] Chunk output for the frozen corpus unchanged (same 841 ids) or the change explained
- [ ] tests/ingest/test_ingest_independent.py and unit tests pass

## Handoff (filled by owner)
- Files changed:
- Verified with (command + result):
- Numbers:
- Open questions:
