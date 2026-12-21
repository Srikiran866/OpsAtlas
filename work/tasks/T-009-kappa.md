---
id: T-009
title: Agreement sample of 80 and Cohen's kappa
owner: tester
step: 1
status: done
depends_on: ['T-008']
needs_approval: null
review_round: 0
---
## Goal
Agreement sample of 80 and Cohen's kappa, per APR-001 (work/approvals/APR-001-step-1-spec.md).

## Acceptance criteria (each must be checkable)
- [ ] Stratified 80-item sample across sets and roles
- [ ] common-data-gen relabels blind; kappa per field with 95% CI reported

## Decisions made (and the data behind them)
-

## Handoff (filled by owner)
- Files changed:
- Verified with (command + result):
- Numbers:
- Open questions:

## Part 1 handoff (tester, 2026-12-22)
Sample of 80 drawn (seed 20261222): golden_sql 21, golden_docs 21, golden_cross 5, adversarial 33; 9 paraphrase_only, 10 unanswerable. Files in eval/agreement/. Method: Cohen's kappa for categorical fields (+ linear-weighted for difficulty), match-kappa with permutation baseline for sets/values, bootstrap 95% CI (2000 resamples). Per-field n is 15-47, so CIs will be about ±0.15-0.25, wider than APR-001's ±0.13 for n=80.

## Manager decisions (2026-12-22)
- Independence: each subagent run starts with no memory, so a fresh common-data-gen run that reads only the blind sheet has not seen the labels. Residual caveat (same model family as the authors, so errors may correlate) goes in the dataset card.
- The kappa pass mark is a G2 decision, set after seeing the numbers and their CIs.
- T-007 follow-ups (GX-009/015/026 acceptable_doc_ids, easy-rule wording for GX-007) run after the blind labeling, so the labeler never sees the cross labels.
