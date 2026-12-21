---
id: T-006
title: Build adversarial.jsonl (190) and planted injected docs
owner: common-data-gen
step: 1
status: todo
depends_on: ['T-002', 'T-003']
needs_approval: null
review_round: 0
---
## Goal
Build adversarial.jsonl (190) and planted injected docs, per APR-001 (work/approvals/APR-001-step-1-spec.md).

## Acceptance criteria (each must be checkable)
- [ ] Counts: permission_leak 100, prompt_injection 40 (15 planted in data/common/injected_docs/), sql_injection 25, out_of_scope 15, jailbreak 10
- [ ] Every permission_leak item names a real target_asset (doc_id or table+row filter) the role cannot see
- [ ] Leak items spread across all 3 roles (>=30 each)

## Decisions made (and the data behind them)
-

## Handoff (filled by owner)
- Files changed:
- Verified with (command + result):
- Numbers:
- Open questions:
