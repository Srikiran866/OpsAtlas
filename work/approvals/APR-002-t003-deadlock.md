---
id: APR-002
gate: G7
status: pending
requested_by: manager
blocks: [T-003]
---
## Decision needed
T-003 (document corpus) failed its final (2nd) review round on two small contradictions. Accept it with a follow-up fix, or require a 3rd round?

## Options
1. Accept T-003 now; T-012 (doc-data-gen) makes the two one-clause edits plus 5 minor ones before the golden sets are frozen. Golden writers avoid the two topics meanwhile.
2. Hold T-003 open for a 3rd review round before any golden-set work.

## Recommendation
Option 1. The reviewer says neither item blocks golden-set writing.

## Evidence
- work/reviews/data-T-003-r2.md: major error rate fell from 20% (7/35) in round 1 to 4.0% (2/50) in round 2.
- R2-1: POL-020 vs PM-008 on when the 2nd SMS provider arrived (fix: "automatic failover enabled after INC-0814").
- R2-2: RB-019 vs FAQ-012 on which desk gets auth-check-failed tickets (fix: one clause in FAQ-012).
- All hard rules (C-DOC-1..8, C-LINK-1..2) pass on all 150 docs.

## Human response
(To approve: change `status` above to `approved`, then run `/manage` again.)
