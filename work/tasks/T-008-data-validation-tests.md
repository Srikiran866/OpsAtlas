---
id: T-008
title: Write data validation test suite
owner: tester
step: 1
status: done
depends_on: ['T-004', 'T-005', 'T-006', 'T-007']
needs_approval: null
review_round: 0
---
## Goal
Write data validation test suite, per APR-001 (work/approvals/APR-001-step-1-spec.md).

## Acceptance criteria (each must be checkable)
- [ ] pytest suite under tests/data/ covering schema, unique ids, role validity, section existence, SQL reproduction under RLS, counts vs APR-001
- [ ] All tests pass on the reviewed data, run output pasted in handoff

## Decisions made (and the data behind them)
-

## Handoff (filled by owner)
- Files changed:
- Verified with (command + result):
- Numbers:
- Open questions:

## Manager decisions on handoff (2026-12-22)
- Status: done (suite passes, 37/37 mutants killed). The strict xfail on golden_cross difficulty flips after the T-007 rebalance.
- Answer-matching rules and overrides in eval/ go to G2 together with the Step 2 thresholds.
- SQL-072 gets the `ambiguous` tag before freeze (sql-data-gen).
