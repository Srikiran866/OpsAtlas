---
id: APR-003
gate: G3
status: approved
requested_by: manager
blocks: [step-2]
---
## Decision needed
Approve Step 1 (test data foundation) as complete, freeze the datasets after the listed pre-freeze fixes, and start Step 2.

## Evidence
- Dataset card: eval/reports/step1-dataset-card.md. Every APR-001 count and mix met exactly: 150 docs, 270 golden items (120 SQL, 120 docs, 30 cross), 190 adversarial items, 15 planted injection docs, ~50.5k DB rows.
- Reviewer spot-check label error rate, pooled over all rounds: 2/166 = 1.2%.
- Validation suite: 278 tests pass; mutation testing killed 37/37 planted defects.
- RLS: 90 checks, 0 failed. 10 SQL attacks pass the DB alone and become Step 3 SQL-guard acceptance tests.
- Agreement (eval/reports/step1-agreement.md), blind relabel of 80 items:
  answerable 1.000 (n=47), expected_behavior 1.000 (n=33), category 1.000 (n=33), expected_doc_ids 1.000 (n=26), doc answers 1.000 (n=15); with no disagreements the 95% upper bound on disagreement is 3/n = 6-20%.
  difficulty 0.553 [0.324, 0.744]; SQL answer auto-match 0.492, rising to ~0.91 when 9 scorer false-rejections are counted as matches.

## Pre-freeze fixes (running now, reversible, before the G5 freeze)
1. Relabel SQL-043 and GD-085 difficulty; SQL-036 ordered flag; reword SQL-066; resolve SQL-113 fiscal-year / credits conflict.
2. Write difficulty rubrics (incl. unanswerable items) into each data README.
3. Tester spot-checks the 7 never-reviewed cross items (GX-001, 003, 006, 010, 011, 013, 027).

## Recommendation (also a G2 call on agreement thresholds)
Approve. Treat kappa >= 0.80 as the pass mark for the fields that gate evals (answerable, expected_behavior, category, expected_doc_ids, answers): all met. Do not gate on difficulty (0.55): it is only used to break results down, and most disagreement came from missing rubrics, now being written.
The first Step 2 task is fixing the answer scorer (eval/answer_match.py), which rejected 9 of 22 correct SQL answers.

## Human response
Approved by kiran in thread, 2026-12-22 12:01 IST ("freeze the data and go for the next steps"). answer_columns (T-025) skipped by kiran ("leave them"). Datasets frozen: data/FROZEN.json.
