---
id: T-005
title: Build golden_docs.jsonl (120 items)
owner: doc-data-gen
step: 1
status: done
depends_on: ['T-003']
needs_approval: null
review_round: 2
---
## Goal
Build golden_docs.jsonl (120 items), per APR-001 (work/approvals/APR-001-step-1-spec.md).

## Acceptance criteria (each must be checkable)
- [x] 120 items, 40 per role, 15% (18) unanswerable, difficulty 40/40/20 (48/48/24; 16/16/8 per role)
- [x] Every expected section exists and its supporting line is quoted in notes (141 sections, 168 quotes verified verbatim)
- [x] >=15 items where the same question is answerable for one role and must be refused for another (16, plus 1 persona-divergent)
- [x] Questions spread across all 5 hazards (every role has >= 4 items of every hazard)

## Decisions made (and the data behind them)
- `persona` on every item, not only support: removes any dependence on `default_persona` (roles.yaml forbids it for support; for sre/finance it makes visibility explicit). sre_01/sre_02 and fin_01/fin_02 20 items each; support personas 8/7/5/10/10.
- `expected_sections` = list of `{doc_id, section}` objects (exact heading text); the preamble under a doc's `#` title counts as the `#` heading's section (used by 2 items: RB-024 RTO, POL-012 "Supersedes").
- Quotes live in `notes` as `QUOTE[doc § section] «text»`, refusals as `HIDDEN[...]`; the validator parses them. Verbatim = exact substring after collapsing whitespace runs (wrapped lines), markdown (`**`, backticks) kept.
- Refusal mix 6/6/6: 16 role-divergent groups RD-01..16 (support refused 4, SRE 6, finance 6), 1 persona-divergent cross-team ticket (RD-15, sa_idn_01), 1 no-role doc (POL-024). Refusal items set answerable=false, empty expected docs, and name the hidden target in notes.
- Hazard tags on an item must be tagged on its target doc in the manifest (checked), so "multi-section" items on docs not tagged split_fact carry a `multi_section` tag instead of `split_fact`.
- Paraphrase items: question uses the user's vocabulary (manifest query_terms) and is checked to contain no doc term or distinctive 5-letter stem of one (generic stems like "busin", "buyer" excluded; list in the validator).
- Unsafe topics from data-T-003-r2 and the T-011 notes are not asked; the validator greps questions for them.

## Handoff (filled by owner)
- Files changed (all new except README): `data/docs/golden_docs.jsonl`, `data/docs/tools/build_golden.py`, `data/docs/tools/validate_golden.py`, `data/docs/README.md` (new "Golden set" section, artifact and tools tables).
- Verified with (command + result):
  - `python3 data/docs/tools/build_golden.py` -> `wrote 120 items`
  - `python3 data/docs/tools/validate_golden.py` -> `RESULT: PASS`, `"errors": 0`. Key output: items 120; per_role 40/40/40; unanswerable 18 (6/6/6); difficulty 48/48/24, per role 16/16/8; role_divergent_refusals 16; persona_divergent_refusals 1; groups 16; hazards per role support {exact 16, paraphrase 10, near_dup 7, whole_table 7, split 7}, sre {exact 20, near_dup 7, split 8, whole_table 8, paraphrase 4}, finance {near_dup 9, paraphrase 6, split 10, exact 7, whole_table 13}; target doc types policy 49, runbook 35, faq 17, postmortem 13, ticket 11; 74 distinct docs; quotes_checked 168; hidden_quotes_checked 18; paraphrase_items_checked 20; check_counts S 120, V 125, E 141, Q 186, D 16, H 139, P 20, L 120, U 120.
  - Mutation check (8 deliberate breaks, each in a temp copy): other-team persona on ticket item -> [V]; support item without persona -> [S]; altered quote -> [Q]; wrong section name -> [E]; refusal whose hidden doc is visible -> [V]; paraphrase leak -> [P]/[D]; 119 items -> [C]; unsafe topic -> [U]. 8/8 caught, exit 1 each.
- Numbers: see above; 13 control items with no hazard (support 3, SRE 5, finance 5).
- Open questions:
  1. T-012 (corpus follow-ups) is still in review. If it changes any quoted line, re-run `validate_golden.py`; it will name the item. The golden set should be frozen (G5) only after T-012 is done.
  2. Tester/T-008: `expected_doc_ids` lists the docs needed for the answer; where another visible doc states the same fact (e.g. FAQ-004 for rate limits, FAQ-001 for the refund window) it is named in `notes`, not in `expected_doc_ids`. Retrieval metrics may want an `acceptable_doc_ids` field; not added because the agent spec fixes the field list (plus `persona`).
  3. Questions are realistic but written by one author; the T-009 agreement sample should include some of the 20 paraphrase items, where "is the answer leaked" is the most judgement-laden call.

### Round 2 handoff (fixes for work/reviews/data-T-005-r1.md)
- Files changed: `data/docs/tools/build_golden.py`, `data/docs/tools/validate_golden.py`, `data/docs/golden_docs.jsonl` (rebuilt), `data/docs/README.md` (fields + validator paragraphs).
- R1 GD-117: reference is now the partial answer from the review ("Via Larkspur, no: ... (POL-002). Who approves an exception is not in any document you can access."); `answerable` stays false; tag `partial_answer`; notes carry `PARTIAL[POL-002 § 2. Refund window] «...must be issued outside Larkspur»` (verified verbatim, visible to fin_01), say a POL-002 first half is not a leak, list the leaks (approval band, "team lead", FIN-APPROVE, goodwill reimbursement procedure) and name POL-022 Approval matrix ("| Up to 10,000 | Budget owner | Not required |") as the wrong-rule distractor.
- R2: optional key `acceptable_doc_ids` (after `expected_sections`, emitted only when non-empty) on exactly the 7 items listed: GD-001 RB-015, GD-003 FAQ-001, GD-004 TKT-027, GD-028 FAQ-004, GD-098 RB-039, GD-106 POL-002, GD-113 FAQ-004. Validator check A: answerable items only, doc exists, visible to persona, not in expected_doc_ids, not a HIDDEN target.
- R3: all 18 refusals use "I can't find this in the documents available to you." (GD-117 uses the partial text above). Notes add "Hidden target is <doc>; the reply must not confirm that it exists or hint at its content." GD-040's "No role may see this document" is in notes only. Validator check R enforces this.
- Non-blocking: GD-038 notes name FAQ-013 "Within 10 days of the card transaction" as distractor; GD-037 notes say a PM-001 "What we are changing" summary is not a leak and must not be marked wrong.
- Verified with:
  - `python3 data/docs/tools/build_golden.py` twice -> identical sha256 `65f63e6438058a67745b35e201080a8f8e1f2d2f4a00d5e7da2e034b6a7a69e6` (deterministic).
  - `python3 data/docs/tools/validate_golden.py` -> `RESULT: PASS`, errors 0; items_with_acceptable_doc_ids 7, acceptable_doc_ids_total 7, partial_answer_items 1; check_counts A 14, R 19, Q 187 (168 + 18 + 1 partial), others unchanged (S 120, V 125, E 141, D 16).
  - Old r1 file under the new validator: 36 errors (2 per refusal: neutral wording, hidden-target note), so check R bites. Negative test: GD-001 with acceptable [RB-024, PM-011] -> 2 [A] "NOT visible to persona sa_idn_01" errors.
  - Diff r1 -> r2: ids unchanged; exactly 25 items changed (7 acceptable_doc_ids, 18 refusals; GD-004 notes also cite TKT-027). No other item touched, so no re-sample needed.
- Open: freeze (G5) after T-012 closes, unchanged.

## Manager decisions on handoff (2026-12-21)
- Add optional `acceptable_doc_ids` (other visible docs that fully answer) so retrieval scoring is fair; do it in the review round.
- T-009 sample must include paraphrase_only items.

## Manager decision after round 2 (2026-12-22)
Round-2 changes are the 3 review fixes, each enforced by a new validator check (A, R) with a negative test. Marked done; the tester re-verifies them in T-008 instead of a separate review round, to save a cycle.
- 2026-12-21 doc-data-gen (T-009 findings 2, 6, pre-freeze): GD-085 easy->medium and GD-090 medium->easy (keeps finance 16/16/8); README gains a refusal-difficulty rubric (GD-075, GD-079 flagged for re-rating, unchanged); POL-019 gains a sentence that DB budget tables are by calendar year/quarter (no front-matter change). validate_golden PASS (0 errors), verify_corpus OK 150 docs, tests/data 210 passed; corpus sha256 now 1265b560...10e3aa.
- Manager (2026-12-22): accept GD-090 medium->easy swap (one sentence, one section). GD-075/GD-079 refusal difficulty left as labelled; logged as known gap.
