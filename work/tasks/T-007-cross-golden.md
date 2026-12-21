---
id: T-007
title: Build golden_cross.jsonl (30 items)
owner: common-data-gen
step: 1
status: done
depends_on: ['T-004', 'T-005']
needs_approval: null
review_round: 2
---
## Goal
Build golden_cross.jsonl (30 items), per APR-001 (work/approvals/APR-001-step-1-spec.md).

## Acceptance criteria (each must be checkable)
- [x] 30 items, 10 per role, 3 unanswerable
- [x] Each needs at least one doc and one SQL query; expected_sql run as the role's DB role

## Decisions made (and the data behind them)
- Unanswerable = both halves invisible: the doc is hidden from the persona (HIDDEN target checked invisible) AND
  expected_sql fails with 42501 as the role's login. One per role (GX-010 support: POL-010 + incidents/oncall;
  GX-020 SRE: POL-017 + cost_records; GX-030 finance: POL-024 + oncall_shifts).
- Manager decision 2 (T-003): finance items apply only policy thresholds/limits (POL-022 approval bands, POL-021
  rounding and shared-service list, RB-039 accrual and USD 10,000 re-issue rule, POL-019 10% and no-rollover rules)
  to DB rows; C-DOC-7 `not_covered` classes these as not cost data. The validator fails any finance QUOTE from
  POL-015..018, POL-020 or the figure sections of POL-019.
- Linked fields that disagree are not used: POL-020 contract register (ids, values, notice periods all differ from
  vendor_contracts), the on-call handover hour (POL-010 says Monday 10:00, DB shifts start 09:00), POL-019's
  Feb-Jan fiscal year (GX-025/029 state the DB's calendar quarters explicitly).
- data-T-011-r2: no duration question on INC-0763/0610/0824/0481; INC-0906/0796 durations used only as safe
  (GX-017, GX-019 cutoff); ticket counts are per team (GX-005: 27 incl. itself, matching PM-020's per-team 27);
  no root-cause question on INC-0519/0593/0610/0638/0824; TKT-012654 service not asked (T11-N1).
- Conventions stated in notes: business days = weekdays from the day after resolved_at, no holidays (GX-011/012);
  page time = detected_at (GX-013/016/018); time to mitigation = resolved_at - started_at (GX-017); hotfix
  excluded as the closest proxy for emergency changes (GX-014, stated in the question); total contract value =
  annual x term months / 12 (GX-021..023).
- Near-duplicate hazard: GX-015 must use POL-012 (v5.0, freeze 25 Nov-5 Jan), not POL-011 (v4.0, 15 Dec).
- GX-013 was first written for SEV1 only; that returned 0 rows, so it was widened to SEV1+SEV2 (26 rows).
  GX-019 restricted to SEV1-SEV3 (sev4 multi-day incidents are not fail-open candidates).

## Handoff (filled by owner)
- Files changed: `data/common/golden_cross.jsonl` (new, 30 items), `data/common/tools/build_golden_cross.py` (new,
  item specs + runner as role login), `data/common/tools/validate_golden_cross.py` (new), `data/common/README.md`
  (golden_cross section).
- Verified with (command + result):
  `python3 -I data/common/tools/build_golden_cross.py` -> `wrote 30 items`;
  `python3 -I data/common/tools/validate_golden_cross.py` (2.5 s), output:
```
items: 30  per role: {'support_agent': 10, 'sre_engineer': 10, 'finance_analyst': 10}  unanswerable: 3 ['GX-010', 'GX-020', 'GX-030']
difficulty: {'medium': 16, 'hard': 12, 'easy': 2}
personas: {'sa_pay_01': 1, 'sa_idn_01': 2, 'sa_ent_01': 2, 'sa_pay_02': 2, 'sa_ful_01': 3, 'sre_01': 5, 'sre_02': 5, 'fin_01': 5, 'fin_02': 5}
checks: {'db_denied_ok': 3, 'db_ok_as_role': 27, 'doc_hidden_ok': 3, 'doc_visible_ok': 35, 'max_dup_ratio_x1000': 561, 'quotes_hidden_ok': 3, 'quotes_quote_ok': 51, 'sql_rerun_match': 30}

OK: all checks passed
```
  Mutation checks on the validator (temp copies under /tmp): altered quote -> [Q] fail; persona switched to
  another team -> [R] rerun differs + [V] TKT-005 not visible; altered expected_result -> [R]; HIDDEN target
  swapped to a visible FAQ -> [V]; question copied from SQL-041 -> [D] (ratio 1.00). All 5 caught.
- Numbers: 30 items; per role 10/10/10; unanswerable 3; difficulty easy 2 / medium 16 / hard 12; 51 QUOTE
  lines verbatim; 35 doc-visibility checks pass; 27 SQL run OK as role login, 3 denied with 42501; 30/30 reruns
  match; max similarity to any golden_sql/golden_docs/other cross question 0.561 (threshold 0.85).
  Patterns (27 answerable): support 3 SLA-credit rule on incident-linked tickets, 5 ticket/postmortem doc +
  own-team ticket data, 1 coverage policy vs channel mix; SRE 9 policy/runbook rule on incidents, deploys and
  on-call (postmortem deadlines 2, paging 3, change window/freeze 2, downgrade 1, fail-open 1); finance 9
  threshold/procedure on contracts, costs or budgets.
- Open questions:
  1. Difficulty skews hard/medium (only 2 easy). APR-001 gives no difficulty mix for golden_cross; tell me if
     the tester wants a target mix.
  2. GX-011 (16 rows) and GX-013 (26 rows) have long answers; graders should score the count plus a sample
     of ids, not an exact list. Tester to decide in the Step 2 rubric.
  3. Business-day deadlines ignore public holidays (no holiday calendar in corpus or DB).


## Manager decisions on handoff (2026-12-22)
1. Difficulty skew (2 easy) accepted: APR-001 set no mix for this set, and cross-source questions are inherently harder.
2. Long-answer items GX-011/GX-013: tester defines count-plus-sample scoring in the Step 2 rubric.
3. Business days ignore holidays: documented assumption, no holiday calendar exists.
Review of T-007 is folded into T-008 (tester).
- Manager correction (2026-12-22, after test-T-007-r1): decision 1 above was wrong. APR-001 §4 sets 40/40/20 for each set, golden_cross included. Rebalance to 12/12/6 (round 2) rather than amend the spec. Also add `acceptable_doc_ids` (GX-004: FAQ-001).


## Round 2 (common-data-gen, 2026-12-22): rebalance after test-T-007-r1 F1 and N1
Difficulty rule used (now in data/common/README.md): easy = doc half and SQL half independent, one section +
one single-table lookup/count/group-by; medium = doc rule applied to DB rows or doc fact parameterises the SQL;
hard = 3+ chained steps (multi-doc chain, hypothetical + arithmetic, banding many rows, window logic).
- Replaced with new easy items (9; ids kept so GX-011/GX-013 overrides and mutation targets stay valid):
  support GX-009 (RB-018 agent goodwill limit + Nov 2026 CSAT<=2 count, persona moved to sa_pay_01 so every support
  persona has 2 items); SRE GX-015 (RB-028 fail-open limit + latest fraud-scorer incident), GX-016 (RB-033 rollback
  time + Nov 2026 production api-gateway deploys), GX-017 (POL-010 ack target + SRE primary pages, Nov 2026 shifts),
  GX-019 (RB-021 lag alert + 2026 event-bus incidents by severity); finance GX-022 (POL-022 top band + active
  Nimbusfield contract), GX-023 (FAQ-013 card rule + active SaaS contracts), GX-025 (RB-039 accrual rule + Nov 2026
  estimate rows), GX-026 (POL-021 query window + Platform Q4 2026 budget). Removed: old GX-009 (medium), GX-017
  (medium), GX-015/016/019/022/023/025/026 (hard). Removed items were correct, only over-represented in hard.
- Relabelled (label honestly wrong under the rule above): GX-007 medium -> easy (independent halves, one section +
  one grouped count, same shape as the already-easy GX-004); GX-001 medium -> hard (ticket doc -> incident id ->
  own-team merchants minus the named one -> plan rule from a second doc, 14-row list). Reason stored in each item's notes.
- N1: GX-004 expected_doc_ids now [FAQ-001]; TKT-009 moved to new optional `acceptable_doc_ids` (it also states
  the 3-business-day pause). Field placed right after expected_sections, as golden_docs. No other acceptable docs added:
  none known from round 1 review; I did not run a full corpus search for second answering docs (tester may flag any).
- Validator: [S] accepts the optional field only in that position; new [A] check (non-empty, answerable only, exists,
  visible to persona, not expected, not HIDDEN). Mutations on temp copies: acceptable=POL-010 (invisible to support)
  -> [A] caught; acceptable=FAQ-001 (already expected) -> [A] caught; acceptable on refusal GX-010 -> [A] caught. 3/3.

### Handoff (round 2)
- Files changed: data/common/tools/build_golden_cross.py, data/common/tools/validate_golden_cross.py,
  data/common/golden_cross.jsonl (rebuilt), data/common/README.md.
- Verified: `python3 -I data/common/tools/build_golden_cross.py` -> wrote 30 items;
  `python3 -I data/common/tools/validate_golden_cross.py` -> OK: all checks passed. 30 items, 10/10/10, unanswerable
  3 (GX-010/020/030), difficulty easy 12 / medium 12 / hard 6, per role 4/4/2 for all three roles; personas
  sa_* 2 each, sre_01/sre_02/fin_01/fin_02 5 each; 43 QUOTE verbatim, 31 doc-visible, 1 acceptable-visible,
  3 hidden-invisible, 27 SQL OK as role login, 3 x 42501, 30/30 reruns match, max dup ratio 0.623 (< 0.85).
- `python3 -m pytest tests/data/test_golden_cross.py tests/data/test_counts_vs_spec.py -q -p no:cacheprovider`
  -> 2 failed, 23 passed, 1 skipped (T-009 sample not drawn). Both failures are expected and need tester edits:
  1. test_s4_difficulty_mix_golden_cross XPASS(strict): data now meets 12/12/6; remove the xfail marker.
  2. test_schema_and_field_order: FIELDS check is exact, so GX-004's new optional `acceptable_doc_ids` fails it;
     allow it right after expected_sections (as test_golden_docs.py does) and add an R2-style visibility test.
- Open questions: none. Tester may want to re-sample the 9 new items and the 2 relabels.
- 2026-12-21 common-data-gen, r2 follow-up (test-T-007-r2 F1/F2): F2 added acceptable_doc_ids GX-009 TKT-027, GX-015 PM-017, GX-026 RB-039 (each visible to the persona, states the full doc-half fact); F1 kept GX-007 easy and amended the README easy rule (join allowed only to fetch a filter attribute). Rebuilt; validate_golden_cross OK (acceptable_visible_ok 4, sql_rerun_match 30); pytest test_golden_cross + test_counts_vs_spec: 27 passed.
- 2026-12-21 common-data-gen, r3 pre-freeze (test-T-007-r3 F1/F2): F1 GX-013 question reworded to fix detection as the page time ("Treating the detection time as the page time, ... missed the acknowledgement deadline in our paging policy?"), threshold not leaked, stored SQL/result unchanged (26 rows); F2 README difficulty rule for refusal items added (GX-010/020/030 medium, rationale per item; adversarial items have no difficulty field). Rebuilt; validate_golden_cross OK (sql_rerun_match 30); pytest tests: 278 passed.
