---
id: T-003
title: Build the 150-document corpus
owner: doc-data-gen
step: 1
status: todo
depends_on: ['T-001']
needs_approval: null
review_round: 0
---
## Goal
Build the 150-document corpus, per APR-001 (work/approvals/APR-001-step-1-spec.md).

## Acceptance criteria (each must be checkable)
- [ ] 150 docs: 25 policy, 40 runbook, 50 ticket, 20 postmortem, 15 faq
- [ ] Sensitivity 30/45/25 public/internal/restricted (within +-2 docs)
- [ ] >=10 docs per hazard: near_duplicate_version, exact_code_or_id, paraphrase_only, whole_table, split_fact
- [ ] allowed_roles consistent with roles.yaml; README with counts and token length distribution

## Decisions made (and the data behind them)
-

## Handoff (filled by owner)
- Files changed:
- Verified with (command + result):
- Numbers:
- Open questions:
