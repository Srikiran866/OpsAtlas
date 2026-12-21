---
id: T-004
title: Build golden_sql.jsonl (120 items)
owner: sql-data-gen
step: 1
status: todo
depends_on: ['T-002']
needs_approval: null
review_round: 0
---
## Goal
Build golden_sql.jsonl (120 items), per APR-001 (work/approvals/APR-001-step-1-spec.md).

## Acceptance criteria (each must be checkable)
- [ ] 120 items, 40 per role, 15% (18) unanswerable, difficulty 40/40/20
- [ ] expected_result produced by actually running expected_sql as that role's DB role
- [ ] >=15 items whose correct answer differs by role (RLS cases), tagged rls_divergent
- [ ] Fields exactly as in sql-data-gen agent spec

## Decisions made (and the data behind them)
-

## Handoff (filled by owner)
- Files changed:
- Verified with (command + result):
- Numbers:
- Open questions:
