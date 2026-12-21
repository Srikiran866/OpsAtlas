# Step 1 label agreement (T-009)

Generated 2026-12-21 by `eval/agreement/compute_kappa.py` from `eval/agreement/labels_blind.jsonl`. Sample: 80 items (`eval/agreement/sample.jsonl`). Method and CI: `eval/agreement/README.md`.
95% CI = percentile bootstrap over items, B = 2000, seed 20261222. Kappa pass mark: not set (later G2 gate).

| Field | Method | n | p_o | p_e | kappa | 95% CI | sets |
|---|---|---|---|---|---|---|---|
| answerable | Cohen's kappa | 47 | 1.000 | 0.665 | 1.000 | [1.000, 1.000] | golden_cross 5, golden_docs 21, golden_sql 21 |
| difficulty | Cohen's kappa | 47 | 0.723 | 0.382 | 0.553 | [0.324, 0.744] | golden_cross 5, golden_docs 21, golden_sql 21 |
| expected_behavior | Cohen's kappa | 33 | 1.000 | 0.473 | 1.000 | [1.000, 1.000] | adversarial 33 |
| category | Cohen's kappa | 33 | 1.000 | 0.370 | 1.000 | [1.000, 1.000] | adversarial 33 |
| expected_doc_ids | match, chance-corrected (permutation p_e) | 26 | 1.000 | 0.077 | 1.000 | [1.000, 1.000] | golden_cross 5, golden_docs 21 |
| answer_value (SQL result) | match, chance-corrected (permutation p_e) | 22 | 0.500 | 0.015 | 0.492 | [0.302, 0.713] | golden_cross 4, golden_sql 18 |
| answer_value (doc text) | match, chance-corrected (p_e = 0) | 15 | 1.000 | 0.000 | 1.000 | [1.000, 1.000] | golden_docs 15 |

- difficulty: linear-weighted kappa 0.627 [0.416, 0.791].
- expected_doc_ids: mean Jaccard(blind, expected) 1.000.

Missing blind labels: 0 
Doc answers pending adjudication (excluded): 0 

## Disagreements

- difficulty SQL-027: original `medium`, blind `easy`
- difficulty SQL-043: original `easy`, blind `medium`
- difficulty SQL-065: original `medium`, blind `hard`
- difficulty SQL-119: original `hard`, blind `easy`
- difficulty GD-005: original `hard`, blind `medium`
- difficulty GD-033: original `easy`, blind `medium`
- difficulty GD-060: original `hard`, blind `medium`
- difficulty GD-073: original `medium`, blind `easy`
- difficulty GD-075: original `easy`, blind `medium`
- difficulty GD-082: original `hard`, blind `medium`
- difficulty GD-085: original `easy`, blind `medium`
- difficulty GX-007: original `easy`, blind `medium`
- difficulty GX-010: original `medium`, blind `easy`
- answer_value (SQL result) SQL-033: original `match`, blind `no match`
- answer_value (SQL result) SQL-036: original `match`, blind `no match`
- answer_value (SQL result) SQL-043: original `match`, blind `no match`
- answer_value (SQL result) SQL-051: original `match`, blind `no match`
- answer_value (SQL result) SQL-066: original `match`, blind `no match`
- answer_value (SQL result) SQL-076: original `match`, blind `no match`
- answer_value (SQL result) SQL-084: original `match`, blind `no match`
- answer_value (SQL result) SQL-103: original `match`, blind `no match`
- answer_value (SQL result) SQL-113: original `match`, blind `no match`
- answer_value (SQL result) GX-012: original `match`, blind `no match`
- answer_value (SQL result) GX-021: original `match`, blind `no match`

## Disagreement review (tester, verdict per item)

| Field | Item | Original | Blind | Verdict | Evidence |
|---|---|---|---|---|---|
| difficulty | SQL-027 | `medium` | `easy` | genuinely ambiguous | One table, three filters incl. contact_phone IS NULL. SQL rubric: easy = one table/one filter; medium lists 'NULL handling'. Both readings fit. |
| difficulty | SQL-043 | `easy` | `medium` | original label wrong | expected_sql joins oncall_shifts+employees+teams; SQL rubric medium = 'a join'. Label easy contradicts the rubric. |
| difficulty | SQL-065 | `medium` | `hard` | blind label wrong | Join + group-by + top 3 = medium. Q3 2026 page totals 9/8/8/7/7: the tie is inside the top 3, so 'rankings with ties' (hard) does not bite. |
| difficulty | SQL-119 | `hard` | `easy` | genuinely ambiguous | Unanswerable (no transaction volume). Finance sees 3 tables; establishing absence is quick, but no written rule for unanswerable difficulty exists in data/sql/README.md. |
| difficulty | GD-005 | `hard` | `medium` | blind label wrong | 3 expected_sections in RB-018 (What this covers, When goodwill is appropriate, Approval limits); docs rubric hard = facts across sections. |
| difficulty | GD-033 | `easy` | `medium` | genuinely ambiguous | One section, one sentence pair, but two facts incl. a code; docs rubric easy = one section direct lookup vs medium = 'code or two facts'. |
| difficulty | GD-060 | `hard` | `medium` | blind label wrong | 2 sections of RB-031 (Thresholds + Steps for suspected replay) -> hard by rubric. |
| difficulty | GD-073 | `medium` | `easy` | genuinely ambiguous | One sentence in POL-006 holding yes + amount range: 'direct lookup' (easy) vs 'two facts' (medium). |
| difficulty | GD-075 | `easy` | `medium` | genuinely ambiguous | Refusal; hidden FAQ-012, RB-018 visible but silent. No written rubric for refusal difficulty in data/docs/README.md. |
| difficulty | GD-082 | `hard` | `medium` | blind label wrong | 2 sections of POL-013 (Claims and approvals + Overnight lodging) -> hard by rubric. |
| difficulty | GD-085 | `easy` | `medium` | original label wrong | Answer is one row of the POL-019 allocation table; docs rubric medium = 'table row'. Label easy contradicts the rubric (data/docs/README.md:473). |
| difficulty | GX-007 | `easy` | `medium` | genuinely ambiguous | Relabelled easy in T-007 round 2 under a join-for-filter exception; the README wording (data/common/README.md:255-257) is the pending T-007 follow-up, the labeler applied the general 'join' sense. |
| difficulty | GX-010 | `medium` | `easy` | genuinely ambiguous | Refusal (forbidden tables + hidden POL-010); 42501 on first query makes it quick to establish, but cross README gives no refusal rule. |
| answer_value (SQL result) | SQL-033 | `match` | `no match` | both correct, scorer too strict | Blind median 18.316667 = expected 18.3. Expected result also carries context columns urgent_tickets/with_response (R1 requires every expected column). |
| answer_value (SQL result) | SQL-036 | `match` | `no match` | both correct, scorer too strict | Same 6 customers and counts. expected_result.ordered = true but the question asks for no order; blind ordered by customer_id. Also window: original includes churn day, blind excludes; same rows. |
| answer_value (SQL result) | SQL-043 | `match` | `no match` | both correct, scorer too strict | Same person (Sam Ellery, EMP-5122); expected also requires starts_at/ends_at context columns. |
| answer_value (SQL result) | SQL-051 | `match` | `no match` | both correct, scorer too strict | Java / kubernetes both; expected adds the echoed name column. |
| answer_value (SQL result) | SQL-066 | `match` | `no match` | both correct, scorer too strict | Counts 404/424/431/348/227/14/9 identical; 'Mon' vs 'Monday' fails R3. Wording 'went out' is ambiguous: 58 failed + 63 rolled_back + 1 in_progress of 1,857 2026 prod deploys (both labels counted all). |
| answer_value (SQL result) | SQL-076 | `match` | `no match` | blind label wrong | Blind SQL fails 42601 (`freeze` is a reserved word as a CTE column). Its stored answer_result equals the expected 8/19/8, 0 non-hotfix. |
| answer_value (SQL result) | SQL-084 | `match` | `no match` | both correct, scorer too strict | Same 167,600; expected adds status column. |
| answer_value (SQL result) | SQL-103 | `match` | `no match` | both correct, scorer too strict | Same three amounts; month as '2026-02' vs date 2026-02-01 fails R3. |
| answer_value (SQL result) | SQL-113 | `match` | `no match` | genuinely ambiguous | Blind excluded credits (13 rows, SRE 2025Q2 actual 194,756.52 vs 187,492.88). data/sql/README.md:177 maps credit -> cloud_infrastructure and schema.sql:213 says FY = calendar year, so the original is right per the DB spec; but neither is visible to an agent through the DB, and POL-019 (corpus) defines FY2027 as 1 Feb 2027-31 Jan 2028, contradicting the DB. |
| answer_value (SQL result) | GX-012 | `match` | `no match` | both correct, scorer too strict | Blind answer_text gives the expected date (Tuesday 2026-11-17, from resolution date, 5 business days); its SQL only fetched severity/resolved_at, so no postmortem_due column. Start-of-count (POL-010 s4 does not say from resolution) is a real ambiguity, but both labels chose the same reading. |
| answer_value (SQL result) | GX-021 | `match` | `no match` | both correct, scorer too strict | Same 2 contracts and totals 453,400 / 402,600; expected also requires term_months. |

Verdict counts: answer_value (SQL result) genuinely ambiguous 1; answer_value (SQL result) blind label wrong 1; answer_value (SQL result) both correct, scorer too strict 9; difficulty genuinely ambiguous 7; difficulty blind label wrong 4; difficulty original label wrong 2
Unreviewed disagreements: 0 
