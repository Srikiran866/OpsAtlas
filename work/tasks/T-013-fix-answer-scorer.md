---
id: T-013
title: Fix the answer scorer so it matches human judgment
owner: tester
step: 2
status: done
depends_on: [T-009]
needs_approval: null
review_round: 0
---
## Goal
eval/answer_match.py rejected 9 of 22 correct SQL answers in the Step 1 agreement check (eval/reports/step1-agreement.md). Requested by kiran on 2026-12-22.

## Acceptance criteria (each must be checkable)
- [ ] On the 22 auto-scored SQL answers from T-009, the scorer agrees with the human adjudication on 22/22 (20 match, 2 no-match: SQL-076 blind syntax error, SQL-113 ambiguous)
- [ ] Compares meaning, not formatting: matches on the columns the question asks for, normalises dates/months/day names, ignores row order unless the item says ordered, keeps numeric tolerance and eval/answer_overrides.yaml
- [ ] A negative suite of deliberately wrong answers (wrong number, wrong row, missing row, extra row, wrong team's data) is still rejected: 100% rejection
- [ ] compute_kappa.py re-run: SQL answer_value kappa reported before/after
- [ ] Full test suite passes

## Handoff (filled by owner)
- Files changed:
- Verified with (command + result):
- Numbers:
- Open questions:

## Handoff (Manager, from tester report 2026-12-22)
- Scorer agrees with human verdicts 22/22; 36/36 wrong answers rejected; 13 correct reformatted answers accepted. Suite: 343 passed.
- SQL answer_value kappa: 0.492 (published) -> 0.908 [0.770, 1.000] with the new scorer; remaining 2 disagreements are real (SQL-076 syntax error, SQL-113 missing credits).
- Rules added: day-name and month normalisation, per-item answer_columns mode (7 items), value-in-answer-text for one-row answers, dates in text now checked.
- Open: every golden SQL/cross item needs `answer_columns` for full use in Step 3 (data change; do before freeze or via G5). GX-021 keeps total contract value required (accepted).
