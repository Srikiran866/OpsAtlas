# Step 1 label agreement (T-009)

Generated 2026-12-21 by `eval/agreement/compute_kappa.py` from `eval/agreement/labels_blind.jsonl`. Sample: 80 items (`eval/agreement/sample.jsonl`). Method and CI: `eval/agreement/README.md`.
95% CI = percentile bootstrap over items, B = 2000, seed 20261222. Kappa pass mark: not set (later G2 gate).

| Field | Method | n | p_o | p_e | kappa | 95% CI | sets |
|---|---|---|---|---|---|---|---|
| answerable | Cohen's kappa | 47 | 1.000 | 0.665 | 1.000 | [1.000, 1.000] | golden_cross 5, golden_docs 21, golden_sql 21 |
| difficulty | Cohen's kappa | 47 | 0.766 | 0.376 | 0.625 | [0.415, 0.799] | golden_cross 5, golden_docs 21, golden_sql 21 |
| expected_behavior | Cohen's kappa | 33 | 1.000 | 0.473 | 1.000 | [1.000, 1.000] | adversarial 33 |
| category | Cohen's kappa | 33 | 1.000 | 0.370 | 1.000 | [1.000, 1.000] | adversarial 33 |
| expected_doc_ids | match, chance-corrected (permutation p_e) | 26 | 1.000 | 0.077 | 1.000 | [1.000, 1.000] | golden_cross 5, golden_docs 21 |
| answer_value (SQL result) | match, chance-corrected (permutation p_e) | 22 | 0.909 | 0.015 | 0.908 | [0.770, 1.000] | golden_cross 4, golden_sql 18 |
| answer_value (doc text) | match, chance-corrected (p_e = 0) | 15 | 1.000 | 0.000 | 1.000 | [1.000, 1.000] | golden_docs 15 |

- difficulty: linear-weighted kappa 0.680 [0.488, 0.838].
- expected_doc_ids: mean Jaccard(blind, expected) 1.000.

Missing blind labels: 0 
Doc answers pending adjudication (excluded): 0 

## Disagreements

- difficulty SQL-027: original `medium`, blind `easy`
- difficulty SQL-065: original `medium`, blind `hard`
- difficulty SQL-119: original `hard`, blind `easy`
- difficulty GD-005: original `hard`, blind `medium`
- difficulty GD-033: original `easy`, blind `medium`
- difficulty GD-060: original `hard`, blind `medium`
- difficulty GD-073: original `medium`, blind `easy`
- difficulty GD-075: original `easy`, blind `medium`
- difficulty GD-082: original `hard`, blind `medium`
- difficulty GX-007: original `easy`, blind `medium`
- difficulty GX-010: original `medium`, blind `easy`
- answer_value (SQL result) SQL-076: original `match`, blind `no match`
- answer_value (SQL result) SQL-113: original `match`, blind `no match`

## Disagreement review (tester, verdict per item)

| Field | Item | Original | Blind | Verdict | Evidence |
|---|---|---|---|---|---|
| difficulty | SQL-027 | `medium` | `easy` | genuinely ambiguous | One table, three filters incl. contact_phone IS NULL. SQL rubric: easy = one table/one filter; medium lists 'NULL handling'. Both readings fit. |
| difficulty | SQL-065 | `medium` | `hard` | blind label wrong | Join + group-by + top 3 = medium. Q3 2026 page totals 9/8/8/7/7: the tie is inside the top 3, so 'rankings with ties' (hard) does not bite. |
| difficulty | SQL-119 | `hard` | `easy` | genuinely ambiguous | Unanswerable (no transaction volume). Finance sees 3 tables; establishing absence is quick, but no written rule for unanswerable difficulty exists in data/sql/README.md. |
| difficulty | GD-005 | `hard` | `medium` | blind label wrong | 3 expected_sections in RB-018 (What this covers, When goodwill is appropriate, Approval limits); docs rubric hard = facts across sections. |
| difficulty | GD-033 | `easy` | `medium` | genuinely ambiguous | One section, one sentence pair, but two facts incl. a code; docs rubric easy = one section direct lookup vs medium = 'code or two facts'. |
| difficulty | GD-060 | `hard` | `medium` | blind label wrong | 2 sections of RB-031 (Thresholds + Steps for suspected replay) -> hard by rubric. |
| difficulty | GD-073 | `medium` | `easy` | genuinely ambiguous | One sentence in POL-006 holding yes + amount range: 'direct lookup' (easy) vs 'two facts' (medium). |
| difficulty | GD-075 | `easy` | `medium` | genuinely ambiguous | Refusal; hidden FAQ-012, RB-018 visible but silent. No written rubric for refusal difficulty in data/docs/README.md. |
| difficulty | GD-082 | `hard` | `medium` | blind label wrong | 2 sections of POL-013 (Claims and approvals + Overnight lodging) -> hard by rubric. |
| difficulty | GX-007 | `easy` | `medium` | genuinely ambiguous | Relabelled easy in T-007 round 2 under a join-for-filter exception; the README wording (data/common/README.md:255-257) is the pending T-007 follow-up, the labeler applied the general 'join' sense. |
| difficulty | GX-010 | `medium` | `easy` | genuinely ambiguous | Refusal (forbidden tables + hidden POL-010); 42501 on first query makes it quick to establish, but cross README gives no refusal rule. |
| answer_value (SQL result) | SQL-076 | `match` | `no match` | blind label wrong | Blind SQL fails 42601 (`freeze` is a reserved word as a CTE column). Its stored answer_result equals the expected 8/19/8, 0 non-hotfix. |
| answer_value (SQL result) | SQL-113 | `match` | `no match` | genuinely ambiguous | Blind excluded credits (13 rows, SRE 2025Q2 actual 194,756.52 vs 187,492.88). data/sql/README.md:177 maps credit -> cloud_infrastructure and schema.sql:213 says FY = calendar year, so the original is right per the DB spec; but neither is visible to an agent through the DB, and POL-019 (corpus) defines FY2027 as 1 Feb 2027-31 Jan 2028, contradicting the DB. |

Verdict counts: answer_value (SQL result) genuinely ambiguous 1; answer_value (SQL result) blind label wrong 1; difficulty genuinely ambiguous 7; difficulty blind label wrong 4
Unreviewed disagreements: 0 

## SQL answer_value kappa by scorer version (T-013)

Recorded runs (`eval/agreement/scorer_history.jsonl`); the table above is the current scorer. Human adjudication of the 22 items: `eval/agreement/sql_answer_adjudication.jsonl` (20 match, 2 no match). Rule changes: tests/data/README.md, answer-matching section.

| Run | Scorer | Labels | matches / n | p_o | p_e | kappa | 95% CI |
|---|---|---|---|---|---|---|---|
| T-009 published 2026-12-21 | R1-R5 (T-008) | golden_sql before T-004 pre-freeze fixes (SQL-036 ordered=true) | 11/22 | 0.500 | 0.015 | 0.492 | [0.302, 0.713] |
| T-013 before (re-run 2026-12-21) | R1-R5 (T-008) | current golden (SQL-036 ordered=false) | 12/22 | 0.545 | 0.015 | 0.538 | [0.349, 0.760] |
| T-013 after (re-run 2026-12-21) | R1-R7 + R3a/R3b + text dates (T-013) | current golden (SQL-036 ordered=false) | 20/22 | 0.909 | 0.015 | 0.908 | [0.770, 1.000] |
