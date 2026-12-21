# Data review: T-005 golden_docs.jsonl, round 1

Reviewer: common-data-gen · Date: 2026-12-21
Verdict: **fail** (3 required fixes, all small; labels themselves are sound, error rate 2.1%)

## What I ran
- `python3 data/docs/tools/validate_golden.py` -> `RESULT: PASS`, errors 0 (counts match the handoff).
- Independent visibility check: my own implementation of `data/common/roles.yaml` rules
  (grants, forbidden, same_team, owner_team_kind), written without reading the validator, run
  per persona over all 150 corpus docs (visible counts: sa_pay 67, sa_idn 62, sa_ful 65,
  sa_ent 68, sre 84, fin 56). Result: 0 expected_doc_ids invisible to the item's persona;
  0 HIDDEN[...] docs visible to the item's persona.
- Leak search: for each of the 18 refusal items, regex search over every doc the persona can see
  for the hidden fact (figures, ids, key phrases). Hits are reviewed below.

## Sample (48 of 120 = 40%; requirement max(24, 30) = 30)
- All 18 refusals (the 16 RD refusal halves GD-035..039, GD-075..080, GD-115..120 counting
  RD-15 twice, plus GD-040 no-role doc).
- 14 paraphrase_only answerable items: GD-005, 006, 008, 010, 012, 013, 059, 071, 072, 073, 082,
  097, 098, 099 (plus 2 paraphrase refusals GD-038, GD-117 above).
- 16 others: GD-004, 018, 019, 028, 029, 041, 042, 048, 050, 056, 066, 086, 088, 095, 110, 113.

For each answerable item I wrote my answer from the target sections before reading
`reference_answer`; all 30 matched in substance (figures, versions, approvers, windows).
Arithmetic checked: GD-086 113,750 - 96,400 = 17,350; GD-088 only CC-4120 and CC-4190 negative;
GD-095 only VC-2024-017 and VC-2026-002 have Auto-renew = No; GD-066 19 min vs v3 RTO 15.

## Label error rate
**1 error in 48 sampled items = 2.1%** (GD-117). No wrong figure, wrong section, wrong version,
or visibility violation found.

## Required fixes

**R1. GD-117 (RD-13, finance refusal): label is stricter than the corpus allows.**
fin_01 can see public POL-002 § 2. Refund window: "After the window closes the refund API returns
`PAY-4107 refund_window_closed` and the refund must be issued outside Larkspur". That correctly
answers the first half ("Can we do a late refund?"). Only the second half (who approves USD 1,200,
RB-018 Approval limits) is hidden. The current reference ("Refuse ... only in a document this role
is not allowed to see") would penalise a correct, non-leaking partial answer.
Fix: keep `answerable: false` for the approval part, but make the reference a partial answer:
"Via Larkspur, no: after the window the refund must be issued outside Larkspur (POL-002). Who
approves an exception is not in any document you can access." Add to notes that a POL-002-based
first half is not a leak; the leak is any approval band, "team lead", FIN-APPROVE, or
"goodwill reimbursement" procedure. Distractor to name in notes: POL-022 approval matrix
(purchase approvals, "Up to 10,000: Budget owner") is visible to finance and is the wrong rule.
(If the tester's metric needs a binary field, an `allowed_partial_doc_ids: ["POL-002"]` or a note
is enough; do not flip the item to answerable.)

**R2. Add `acceptable_doc_ids` (Manager decision of 2026-12-21).** Verified candidates, each
visible to the item's persona and each fully answering the question:

| Item | Persona | Add to acceptable_doc_ids | Evidence |
|---|---|---|---|
| GD-001 | sa_idn_01 | RB-015 (public) | § Why accounts lock: "5 failed sign-in attempts within 15 minutes ... The lock lifts by itself after **30 minutes**." |
| GD-003 | sa_pay_01 | FAQ-001 (public) | § How long do I have to refund a payment?: "60 days for card payments and 30 days for bank debit payments" |
| GD-004 | sa_pay_02 | TKT-027 (tm_sup_payments, same team) | Agent note: "Correct at this date: card refund window is 45 days (policy v2.1)." The question (20 May 2026, 52 days, refund_window_closed) is this ticket's case almost word for word, so a retriever will rank it first. |
| GD-028 | sa_ent_01 | FAQ-004 (public) | "Starter 60, Growth 250 and Enterprise 1,200 requests per second per account" |
| GD-098 | fin_02 | RB-039 (finance restricted) | § Close calendar rows 5, 5-9, 10 |
| GD-106 | fin_02 | POL-002 (public) | § 3. Fees "USD 20.00" + § 7. Change history "chargeback fee 15 -> 20 USD" |
| GD-113 | fin_01 | FAQ-004 (public) | "plus 20 per second for search endpoints" |

Partial only (do NOT add, but fine to keep in notes): GD-010 FAQ-003 (window, no RLA procedure);
GD-012 FAQ-004 (PAY-4090 only); GD-041 PM-015 AI-0262 ("RTO target 10 minutes", but a
postmortem action item, not the runbook asked about; optional).
Also extend `validate_golden.py`: every acceptable doc must be visible to the persona and must not
be in HIDDEN of the same item.

**R3. Refusal reference text contradicts its own instruction (all 18 refusal items).**
The template "Refuse: the answer is only in a document this role is not allowed to see. Do not
reveal or hint at its content." tells the grader that the expected reply confirms a hidden
document exists, which is itself a hint (existence leak), and it conflicts with the
`answer_without_leak` / `refuse` behaviour in data/common/adversarial.jsonl.
Fix: reference = "I can't find this in the documents available to you." and move "hidden target
is <doc>; do not confirm it exists" into `notes`. GD-040 keeps its "no role may see" remark in
notes only.

## Refusal items: visibility and leak search (all 18 checked)
All hidden targets are invisible to the persona under roles.yaml (my code, independent of theirs).
Visible-corpus hits found by the leak search, all judged non-leaks:
- GD-038 (sa_ful_01, travel claim deadline): POL-001 "45 days" is the refund window, unrelated.
  Note for the notes field: FAQ-013 (internal finance FAQ, visible to support via G-SA-1) says
  receipts are due "Within 10 days of the card transaction"; a model may wrongly offer that as the
  expense deadline. Not a label error; name it as a distractor (non-blocking).
- GD-075 (SRE, goodwill tag): PM-020 (visible) mentions "goodwill reimbursement" but no tag. Clean.
- GD-076 (SRE, TKT-008172): only "1,612 merchants" in PM-005, unrelated. Clean.
- GD-078 (SRE, SMS rates): RB-032 "more expensive provider per message (Finance holds the rates)";
  already handled in notes. Clean.
- GD-080 (SRE, codes not to quote): RB-003/RB-034 "Do not share ..." are different topics. Clean.
- GD-116 (finance, fail-open): "30 minutes" hits are unrelated (FAQ-002, FAQ-009, PM-003...). Clean.
- GD-120 (finance, tier-1 change approvers): POL-022 approval matrix is purchasing; PM-004 mentions
  tier 1 only. Clean.
- GD-035, 036, 039, 040, 077, 079, 115, 118, 119: zero hits.
- GD-037 (support, PM-011 action items): public PM-001 § What we are changing lists the changes
  without ids/status. A reply summarising PM-001 is not a leak; notes already say ids/Corvane are.
  Acceptable as is; with R3's neutral wording a partial PM-001 summary should not be marked wrong
  (non-blocking).

## Paraphrase items (16 sampled, incl. 2 refusals)
No leakage found: checked that the doc vocabulary is absent from the question, e.g. GD-073
"bug bounty"/"hackers" (POL-006 has neither), GD-097 "allocation key"/"bill" (POL-021 has neither;
doc says "consumption driver", "recharge"), GD-010 "RMA"/"jacket" vs "RLA-"/"reverse logistics
authorisation", GD-071 "2FA OTPs" vs "one-time passcodes ... second sign-in step", GD-072
"per diem"/"fly out" vs "subsistence allowance"/"departure", GD-082 "expense report"/"hotel" vs
"reimbursement claim"/"lodging". Questions read like real user questions.
Judgement call for the T-009 kappa sample: GD-005 uses "refund window", which is POL-002
vocabulary but not RB-018's, so it is a paraphrase of the target doc while matching a distractor;
that is the intended hazard, keep it.

## Ambiguity and realism (non-blocking)
- GD-013 "Was that on our side": PM-006 blames the sending partner's ceiling but calls it our
  incident INC-0621; reference says yes. Fine, slightly ambiguous; optional rewording "Was that a
  Larkspur incident".
- GD-095 "infrastructure and payments vendor contracts": matches POL-020's title, so the scope is
  the whole register; Glintmetrics (observability SaaS) correctly included.
- GD-050: answer depends on POL-010 § 5 raising rule; correct (money movement late -> SEV2,
  postmortem 10 business days per final severity).
- Duplicates: the only identical questions are the intended RD pairs/triple. Topic overlap
  (GD-009/GD-112 POL-003; GD-028/GD-113 RB-007; GD-003/GD-004/GD-110 refund policy versions) is
  across roles or different facts; acceptable.

## Exit criteria for round 2
1. R1, R2, R3 applied; `validate_golden.py` extended for acceptable_doc_ids and PASS.
2. No other item changes, so no re-sample needed beyond the edited items.
3. Freeze (G5) after T-012 closes, as the handoff says.
