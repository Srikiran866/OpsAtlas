# test-T-007-r2: review of T-007 round 2 (golden_cross rebalance)

- Reviewer: tester
- Date: 2026-12-22
- Scope: the 9 replaced items (GX-009, 015, 016, 017, 019, 022, 023, 025, 026), the 2 relabels
  (GX-007, GX-001), the new optional `acceptable_doc_ids` field, and the round-1 findings F1/N1.
- **Verdict: pass** (2 non-blocking findings for a follow-up, no change to item answers needed)

## Method
For each replaced item I read only `id, role, persona, question`, then answered it from the corpus
(grep + reading the section) and from the DB with my own SQL, run through `tests/data/datalib.run_as`
as the role's login with the persona's settings (RLS applied). Only after writing my answers down did I
read `expected_*`, `reference_answer` and `notes`. Scratch queries: `/tmp/t7r2/q*.py` (not committed).

## Blind answers vs labels

| Item | My doc answer (source) | My DB answer | Label | Agree |
|---|---|---|---|---|
| GX-009 | agent approves up to USD 250 (RB-018 Approval limits) | 15 tickets (Nov 2026, csat 1-2, Payments Support via RLS) | 250; 15 of 242 | yes |
| GX-015 | max 30 min fail-open per incident, then safe mode (RB-028 Limits on fail-open) | INC-0952, sev3, 2026-11-19 18:28:20 UTC | same | yes |
| GX-016 | about 3 minutes (RB-033 Config rollback) | 12 (svc_api_gateway, production, all succeeded) | 3 min; 12 | yes |
| GX-017 | 5 minutes (POL-010 s7) | 6 pages over 5 tm_sre primary shifts | 6 / 5 | yes |
| GX-019 | lag > 50,000 messages for 10 min (RB-021 Alert) | svc_kafka: sev2 1, sev3 3, sev4 9 | same | yes |
| GX-022 | CFO and CEO, formal tender (POL-022) | VC-0002, USD 1,860,800, ends 2027-06-30 (VC-0001 expired) | same | yes |
| GX-023 | No, cloud/SaaS needs a PO (FAQ-013) | 8 active saas contracts | same 8 | yes |
| GX-025 | accrue at trailing 3-month average, report "preliminary" (RB-039) | 108 rows, USD 26,749.84 | same | yes |
| GX-026 | 5 business days (POL-021 Monthly cycle) | cloud_infrastructure USD 215,100, approved | same | yes |

9/9 agree on both halves. Two traps I hit and the labels avoid: `service_id ILIKE '%gateway%'` also
matches `svc_sso_gateway` (15 instead of 12; label uses `svc_api_gateway`), and event-bus is
`svc_kafka`, not `%event%` (0 rows; label note states the mapping).

Evidence (my queries, as role login):
```
GX-016 svc_api_gateway production Nov 2026 -> {'rows': [[12]]}; status -> [['succeeded', 12]]
GX-017 tm_sre primary Nov 2026 -> shifts 5, sum(pages_received) 6
GX-019 svc_kafka 2026 -> [['sev2', 1], ['sev3', 3], ['sev4', 9]]
GX-025 -> [[108, 26749.84, 452256.87]]   (count, estimate sum, all Nov rows)
GX-001 spot check: TKT-007944 -> CUS-00145, INC-0578; INC-0578 customers growth 15 / starter 13 -> 14 others
```

## Relabels
- **GX-001 medium -> hard: agree.** Ticket doc gives INC-0578, DB gives the persona's merchants on it
  minus CUS-00145, POL-005 removes Starter; 2 docs, 3 chained steps, 14 rows. Re-verified 15 growth - 1 = 14.
- **GX-007 medium -> easy: agree with the label, but it contradicts the written rule (F1).**

## Findings

**F1 (non-blocking) GX-007 easy vs the README rule.** `data/common/README.md:255-256` defines easy as
"one doc section plus one **single-table** lookup, count or group-by". GX-007's SQL is
`tickets t JOIN customers c ... WHERE c.plan = 'starter'`; it is the only easy item with a JOIN
(check: `' JOIN ' in expected_sql` is True only for GX-007 among the 12 easy items). The answer also
contrasts the rule with the DB mix ("many Starter tickets arrived outside the email channel"), which
reads like the medium "doc rule applied to DB rows". In substance the join is a plan lookup and the two
halves are independent, so I agree easy is the honest label. Fix: amend the rule text (e.g. "one lookup,
count or group-by; a join only to fetch a filter attribute"). Relabelling instead would give 11/13/6,
still within the one-item tolerance, so `test_s4_difficulty_mix_golden_cross` passes either way.

**F2 (non-blocking) three items have a second visible doc that fully answers the doc half** and no
`acceptable_doc_ids`, so a retriever citing it would be scored as a miss:
- GX-009: `data/docs/corpus/TKT-027.md:35` (tm_sup_payments, visible to sa_pay_01) "within agent limit of USD 250".
- GX-015: `data/docs/corpus/PM-017.md:33` (sre_engineer) "Fail-open limited to 30 minutes per incident, then safe mode ...".
- GX-026: `data/docs/corpus/RB-039.md:30` (finance_analyst) "Owner teams query the draft (5 business days)".
Not acceptable (checked): FAQ-012 (no amount), TKT-028 (fulfilment team, invisible to sa_pay_01),
PM-004 (3 minutes only implied by a timeline). Add the three as `acceptable_doc_ids` before freeze.

Cosmetic: GX-022/GX-026 reference answers print `USD 1860800.0` / `USD 215100.0`; graders match numbers
by R2 so no score impact.

## Round-1 findings
- F1 (difficulty mix): fixed. 12/12/6 overall, 4/4/2 per role (counted from the file).
- N1 (GX-004 FAQ-001 + acceptable TKT-009): fixed.

## Test updates made with this review
- `tests/data/test_counts_vs_spec.py`: strict xfail on `test_s4_difficulty_mix_golden_cross` removed (now a normal test, passes).
- `tests/data/test_golden_cross.py`: `acceptable_doc_ids` allowed only right after `expected_sections`;
  new `test_acceptable_doc_ids` (non-empty, answerable only, exists, visible to the persona by the
  roles.yaml evaluator, not expected, not HIDDEN). Mutation on a temp copy (GX-004 -> POL-010; acceptable
  on refusal GX-010): `1 failed` with both defects named; real data passes.
- `tests/data/README.md`: SQL-072 now carries `ambiguous` (sha test reads the re-pinned README sha).

```
$ python3 -m pytest tests -q -p no:cacheprovider
259 passed, 1 skipped in 18.66s
```
