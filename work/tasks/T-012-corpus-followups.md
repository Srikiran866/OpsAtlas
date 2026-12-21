---
id: T-012
title: Fix corpus contradictions from the final T-003 review
owner: doc-data-gen
step: 1
status: todo
depends_on: [T-003]
needs_approval: APR-002
review_round: 0
---
## Goal
Fix R2-1..R2-7 from work/reviews/data-T-003-r2.md and doc-lane notes from work/reviews/data-T-011-r1.md, before golden sets are frozen. Started on the recommended option of APR-002 while it is pending (reversible).

## Acceptance criteria (each must be checkable)
- [ ] R2-1 and R2-2 fixed as the review suggests
- [ ] R2-3..R2-7 fixed or documented as DB-only/known in README
- [ ] data/docs/README.md vendor names match the DB after T-011; PM-011 "31 minutes" matches its own timeline
- [ ] verify_corpus.py exits 0; determinism hash recorded
- [ ] Linked fields pinned by T-011 changed only if the DB is re-pinned in the same round (tell sql-data-gen)

## Handoff (filled by owner)
- Files changed:
- Verified with (command + result):
- Numbers:
- Open questions:
