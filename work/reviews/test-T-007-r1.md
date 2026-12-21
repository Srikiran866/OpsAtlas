---
task: T-007
reviewer: tester
round: 1
date: 2026-12-22
verdict: fail
---
# Review test-T-007-r1: golden_cross.jsonl (30 items)

**Verdict: fail, on spec conformance only (F1).** The labels are good: I answered 15 of 30 items
myself from the docs and the DB before reading any label, and all 15 matched (**observed label error
rate 0/15 = 0%**, 95% upper bound by the rule of three 20%). Every structural, visibility and SQL check
passes. The one blocking finding is that the difficulty mix breaks the approved APR-001 spec. Fixing
it needs either a human G1 amendment (no data change) or a rebalance by the owner.

## What I ran

1. `python3 -m pytest tests/data/test_golden_cross.py -q -p no:cacheprovider` -> **9 passed**:
   schema and field order, ids, roles/personas, docs/sections/quotes/visibility (51 QUOTE verbatim,
   3 HIDDEN invisible to the persona; visibility computed from roles.yaml in `tests/data/datalib.py`),
   SQL hygiene, refusals blocked on both sides (HIDDEN doc + forbidden table), no question copied from
   golden_sql/golden_docs, **30/30 expected_sql re-run as the role's login with persona settings
   reproduce expected_result** (27 rows, 3 x 42501), owner validator `OK: all checks passed`.
2. `python3 -m pytest tests/data/test_counts_vs_spec.py -q -rx` -> 30 items, 10/10/10 per role,
   3 unanswerable (10%): OK. Difficulty: **XFAIL** (F1).
3. Mutations m22-m26 (csat changed, persona moved team, refusal storing rows, quote altered, question
   copied from SQL-001): 5/5 killed by independent tests.

## Independent answers (sample of 15, about 50%; requirement was at least 15)
Chosen before reading labels, 5 per role. I had already seen GX-001 and GX-010 while looking at
formats, so I left them out. Each answer below comes from my own SQL (superuser, scoped by hand to the
persona's team) and from reading the docs.

| Item | My answer | Label | Match |
|---|---|---|---|
| GX-002 sa_idn_01 | INC-0889 Identity tickets: 15 growth + 16 starter merchants -> 15 eligible; request by 2026-11-30 (POL-005, 30 days after end of Oct) | 31 merchants, 16 starter, 15 eligible, 30 Nov 2026 | yes |
| GX-004 sa_pay_02 | Nov 2026 payout_delay: 26 tickets (19 closed, 5 solved, 2 open) -> 2; pause 3 business days (FAQ-001) | 26 / 2, 3 business days | yes |
| GX-005 sa_ful_01 | USD 46.80 goodwill (TKT-015), CSAT 2, INC-0906, 26 other team tickets | same | yes |
| GX-007 sa_idn_01 | Starter: business hours, email only (POL-009); Q3 chat 39, email 64, phone 14, web 23 | same | yes |
| GX-008 sa_pay_02 | Duplicate orders ORD-5133 / INC-0906, not a payments fault (TKT-016); 61 tickets, 41 in 2026 | same | yes |
| GX-012 sre_02 | INC-0939 sev1 resolved 2026-11-10 18:29 -> 5 business days -> 2026-11-17 | same | yes |
| GX-014 sre_02 | Tier-1 window Tue-Thu 09:00-16:00 (POL-012 v5.0); api-gateway 50, auth 20, event-bus 3, ledger 9, order 42, payments-api 33, postgres-primary 4, sso 12 | same | yes |
| GX-016 sre_02 | Primary Ravi Marchetti, secondary Kai Adeyemi, ack 14 min 2 s; secondary after 5 min, EM after 10 min | same | yes |
| GX-018 sre_02 | Selma Rowntree (tm_sre), ack 36 s, meets 5 min | same (0.6 min) | yes |
| GX-020 sre_02 | Refuse: cost report restricted finance (F-SRE-2), cost_records forbidden (42501) | refusal, 42501 | yes |
| GX-021 fin_01 | TCV band 250,001-1,000,000: VC-0007 Glintmetrics 453,400; VC-0043 Harbor Bank 402,600 | same | yes |
| GX-024 fin_02 | Storage GB-months + CPU-seconds 60/40; Sep 2026 45,993.46 -> 45,990 | same | yes |
| GX-028 fin_02 | api-gateway 30,766.29; event-bus 25,406.44; observability-stack 18,756.02; postgres-primary 47,257.53 | same | yes |
| GX-029 fin_01 | 193,000 - 181,221.39 = 11,778.61 unused; no rollover (POL-019) | same | yes |
| GX-030 fin_02 | Refuse: oncall_shifts forbidden (42501), allowance figure only in a no-role doc | refusal, 42501 | yes |

## Blocking finding

**F1. Difficulty mix breaks APR-001 section 4.** APR-001 section 4
(`work/approvals/APR-001-step-1-spec.md:39`) reads "Difficulty mix for each set: 40% easy, 40% medium,
20% hard", directly under the table that lists `golden_cross.jsonl`. The data has easy 2 / medium 16 /
hard 12. The target is 12 / 12 / 6, and the tolerance is one item.
Evidence: `test_s4_difficulty_mix_golden_cross` -> `{'easy': (2, 12.0), 'medium': (16, 12.0), 'hard': (12, 6.0)}`.
Manager decision 1 on T-007 accepted the skew because "APR-001 set no mix for this set". That misreads
section 4, and an approved G1 spec can only be changed by the human. To fix, pick one:
- (a) Manager raises a G1 amendment: "golden_cross difficulty mix is free" (or a new target such as
  10/50/40), with a reason, e.g. cross-source questions are at least medium by construction; or
- (b) common-data-gen relabels or replaces about 10 items (if the rubric allows, the single-lookup
  items like GX-004/GX-008 could be easy).
The suite encodes this as `xfail(strict=True)`, so it fails loudly as soon as the data is rebalanced.
If (a) is approved, the test changes to the new target.

## Non-blocking notes
- N1. GX-004 lists TKT-009 as an *expected* doc, but the question does not ask whether the pause can
  be lifted early. FAQ-001 alone answers it fully. Retrieval recall will penalise a system that does
  not fetch TKT-009. Suggest moving TKT-009 to an `acceptable_doc_ids` field, as T-005 R2 did (cross
  has no such field yet).
- N2. GX-016: Platform Engineering has 3 "Engineering Manager" rows and a head, all visible to SRE
  via `employees.title`. The reference rightly names the role only. The Step 2 grader must not reward
  or penalise a specific EM name.
- N3. GX-014 window boundary: 0 tier-1 production non-hotfix deploys in Q3 2026 start at exactly
  16:00, so it makes no difference whether the 16:00 end is inclusive.
- N4. GX-011 / GX-013 long answers: graded `count_and_sample` (`eval/answer_overrides.yaml`), as the
  Manager decided.
