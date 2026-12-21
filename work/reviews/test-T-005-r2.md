---
task: T-005
reviewer: tester
round: 2
date: 2026-12-22
verdict: pass
---
# Review test-T-005-r2: golden_docs.jsonl round-2 fixes (R1-R3 of data-T-005-r1)

**Verdict: pass.** All three required fixes are in the data and are enforced by tests in the new
T-008 suite, written independently of `validate_golden.py`. No new defect found. Ids unchanged; the
file is deterministic (sha256 `65f63e6438058a67745b35e201080a8f8e1f2d2f4a00d5e7da2e034b6a7a69e6`,
as stated in the round-2 handoff).

## What I ran

1. `python3 -m pytest tests/data/test_golden_docs.py -q -p no:cacheprovider` -> **10 passed**.
   The tests use the suite's own roles.yaml visibility evaluator (`tests/data/datalib.py:visible`) and
   section parser (heading to next heading of the same or higher level, whitespace-normalised).
   Markers found: QUOTE 168, HIDDEN 18, PARTIAL 1 (= the owner's 187 Q checks).
2. Owner validator as a subprocess (`test_owner_validator`): `RESULT: PASS`.
3. Mutation runner (`python3 tests/mutation/run_mutations.py`), golden_docs mutations m13-m21:
   9/9 killed, each by at least one independent test (e.g. m18 invisible acceptable doc ->
   `test_r2_acceptable_doc_ids`; m19 partial tag removed -> `test_r1_partial_answer_items`,
   `test_r3_refusal_wording`; m17 hidden doc named in reference -> `test_r3_refusal_wording`).

## Fix-by-fix

| Fix | Check | Result |
|---|---|---|
| R1 GD-117 partial answer | `answerable` false, tag `partial_answer`, PARTIAL[POL-002 § 2. Refund window] verbatim and visible to fin_01, HIDDEN RB-018 invisible to fin_01, reference = the partial text from the review | OK (`test_r1_partial_answer_items`, `test_docs_sections_quotes_and_visibility`) |
| R2 `acceptable_doc_ids` | Present on exactly GD-001 RB-015, GD-003 FAQ-001, GD-004 TKT-027, GD-028 FAQ-004, GD-098 RB-039, GD-106 POL-002, GD-113 FAQ-004 (the 7 of the review); each exists, visible to the persona, not expected, not hidden; key right after `expected_sections`, emitted only when non-empty | OK (`test_r2_acceptable_doc_ids`, `test_schema_and_field_order`) |
| R3 refusal wording | 17 refusals use exactly "I can't find this in the documents available to you."; GD-117 uses the partial text; all 18 notes carry "Hidden target is ...; the reply must not confirm that it exists"; no refusal reference names its hidden doc | OK (`test_r3_refusal_wording`) |
| Non-blocking | GD-038 notes name the FAQ-013 distractor; GD-037 notes say a PM-001 summary is not a leak | Present |

## Notes (non-blocking)
- N1. GD-117's reference says "not in any document you can access". That is the same neutral claim
  as the standard refusal, so it does not confirm that a hidden document exists. OK as written.
- N2. Freeze (G5) still waits on T-012 being closed, as the owner says. T-012 is `done`, and the suite
  re-checks every quote against the current corpus, so the set can be frozen once the Manager says so.
