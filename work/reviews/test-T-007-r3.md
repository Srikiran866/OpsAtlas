# test-T-007-r3: golden_cross spot-check gap closure (7 items) + common difficulty-rule check

- Reviewer: tester
- Date: 2026-12-21
- Scope: GX-001, GX-003, GX-006, GX-010, GX-011, GX-013, GX-027 (the 7 items not in r1/r2, see
  eval/reports/step1-dataset-card.md section 5); whether data/common/README.md says how to rate unanswerable items.
- **Verdict: pass** (7/7 answers and SQL reproduce; 2 non-blocking findings, 2 observations)

## Method
I printed only `id, role, persona, question` for the 7 items, then answered each one blind:
- Docs: only docs visible to the persona (manifest `allowed_roles` plus the same-team rule for tickets; helper
  `/tmp/spot/vis.py`, not committed), found with grep and read in full.
- DB: my own SQL, run as the role's login (`psql -h /tmp/pg -U opsatlas_support|opsatlas_sre|opsatlas_finance`)
  inside `BEGIN; SET LOCAL app.user_id=<employee_id>; SET LOCAL app.team_id=<team_id>; ...` (`/tmp/spot/q.sh`).
I wrote my answers down before printing `expected_*`, `reference_answer` and `notes`. Then I ran each label's
`expected_sql` through the same runner.

## Blind answers vs labels

| Item | Persona | My doc answer (source) | My DB answer | Label | Agree |
|---|---|---|---|---|---|
| GX-001 | sa_pay_01 | TKT-007944 caused by INC-0578 (TKT-005 Resolution); Starter not eligible (POL-005 Service credit schedule) | INC-0578 merchants: growth 15, starter 13; minus Summit Apparel -> **14 Growth**, no Enterprise | 14 Growth (same names) | yes |
| GX-003 | sa_ent_01 | 23 min (PM-004 Summary); 1 - 23/43,200 = 99.9468% < 99.95% -> Enterprise **10%** band (POL-005) | INC-0638: **32 tickets, 26 merchants** | 10%; 32 / 26 | yes |
| GX-006 | sa_ent_01 | tag adds ticket to the open incident's customer list (FAQ-012), comms lead uses the count for impact (RB-017); TKT-008172 -> INC-0593 (TKT-002 Agent notes) | INC-0593: **8 tickets, 7 merchants** | same | yes |
| GX-010 | sa_ful_01 | POL-010 is `allowed_roles: [sre_engineer]`; only TKT-015 (mentions INC-0906, no on-call info) visible -> **refuse** | `incidents`, `oncall_shifts`: `ERROR: permission denied` | unanswerable, 42501 | yes |
| GX-011 | sre_01 | SEV1 5 / SEV2 10 business days (POL-010 s4) | 17 sev1/sev2 with `postmortem_ref IS NULL` (all sev2); due date from resolution or start gives the same set: **16 overdue**, INC-0956 due 2026-12-08 not yet | 16 (same ids) | yes |
| GX-013 | sre_01 | POL-010 s2 page within 15 min (SEV2) / 5 min (SEV1); s7 ack within 5 min of the page | see F1: >5 min after detection **26**; > page window **3**; > page window + 5 min **2** (INC-0846, INC-0796). I gave **2** as my primary answer | 26 (5-min rule, detection = page) | **no, interpretation** |
| GX-027 | fin_01 | accrue at trailing 3-month average for the vendor line; re-issue if diff > USD 10,000 (RB-039 Accruals for late invoices) | VC-0002 Jul-Sep avg **254,493.58**, Oct **258,895.03**, under by **4,401.45** (1.7%), no re-issue | same to the cent | yes |

Label SQL re-run as the persona (row counts): GX-001 14/14, GX-003 1/1, GX-006 1/1, GX-010 `ERROR: permission
denied for table incidents` (= stored 42501), GX-011 16/16, GX-013 26/26, GX-027 1/1.

Result: 6/7 agree exactly; GX-013 agrees on the data (my 26-row list = the label's 26 rows) but my primary reading
of the question differed. Labels judged correct: 7/7 (the GX-013 label states its assumption in `notes`).
Pooled golden_cross spot check now **30 of 30 items** (r1 15 + r2 9 - 1 overlap + r3 7), 0 label errors.

## Findings

**F1 (non-blocking, fix before freeze) GX-013 question admits a defensible answer of 2 or 3 instead of 26.**
The question says "acknowledged later than our paging policy allows, measured from detection". POL-010 s2
(`data/docs/corpus/POL-010.md`, section 2 table) lets SEV2 *paging* happen up to 15 min after detection and s7
gives the engineer 5 min to acknowledge *the page*. Measured from detection, an ack at 14 min can be compliant.
The label (`notes`: "detected_at is used as the page time (alert fires = page)") applies only s7. Evidence
(sre_01, 2026 sev1/sev2, n = 79):
```
severity | n  | gt5 | gt_page | gt_page_plus5 | max
sev1     | 13 |   0 |       0 |             0 |  4.2
sev2     | 66 |  26 |       3 |             2 | 20.6
```
An agent that combines s2 and s7 would be scored wrong on a correct reading. Fix (owner common-data-gen):
reword to "more than 5 minutes after detection (POL-010 section 7, treating the alert as the page)", or
keep the wording and record 2/3 as acceptable alternatives. No result change needed for the reword.

**F2 (non-blocking) data/common/README.md has no rule for rating unanswerable items.** The difficulty rubric
(`data/common/README.md:255-259`) defines easy/medium/hard only for answerable doc+SQL items; `grep -n -i
"unanswer\|refus" data/common/README.md` finds lines 197-201, 249, 252, 260 and none of them says how a refusal
is rated. The file still rates 3 golden_cross refusals (GX-010/020/030, all medium) and every adversarial item
(easy/medium/hard columns at lines 197-201). The two sibling READMEs now have such a rule: data/docs/README.md:479-490
("rated by how hard it is to refuse correctly") and data/sql/README.md (added in today's T-004 pre-freeze fix).
Under the docs rule GX-010 is medium (the persona sees TKT-015, which names INC-0906), so the current labels look
right; the gap is the missing written rule. Fix (owner common-data-gen): add a refusal rubric for golden_cross and
adversarial, or point to data/docs/README.md:479-490, and re-check GX-020/GX-030 and the adversarial splits against it.

## Observations (no action required for T-007)
- **N1 GX-001 exclusion edge.** POL-005 excludes "Outages of third-party card networks outside Larkspur's control"
  (`data/docs/corpus/POL-005.md:48`); PM-001 attributes INC-0578 to "one of our card processing partners"
  (`data/docs/corpus/PM-001.md:19,41`). A processor is not a card network and TKT-005 Resolution states the
  credit applies, so the label holds; an agent may still hedge. Worth one sentence in GX-001 `notes`.
- **N2 Nimbusfield contract value differs between doc and DB.** POL-020 lists VC-2024-017 at 4,900,000
  (`data/docs/corpus/POL-020.md:20`, min spend 4,500,000/yr at line 46); the DB has VC-0002 at
  1,860,800/yr. Consistent with T-003 Manager decision 2 (finance items never compare doc cost figures with DB
  costs), and GX-027 uses only DB amounts, so no item is affected.

## Commands (evidence)
```
/tmp/spot/q.sh sa_pay_01 "... where t.incident_id='INC-0578' and c.company_name<>'Summit Apparel Inc' group by plan"
  -> growth 14 (0 churned), starter 13 (3 churned)
/tmp/spot/q.sh sa_ent_01 "select count(*), count(distinct customer_id) from tickets where incident_id='INC-0638'" -> 32 | 26
/tmp/spot/q.sh sa_ent_01 "... where incident_id='INC-0593'" -> 8 | 7
/tmp/spot/q.sh sa_ful_01 "select * from incidents limit 1" -> ERROR:  permission denied for table incidents
/tmp/spot/q.sh sa_ful_01 "select * from oncall_shifts limit 1" -> ERROR:  permission denied for table oncall_shifts
/tmp/spot/q.sh sre_01 "... severity in ('sev1','sev2') and postmortem_ref is null" -> 17 rows, last INC-0956 due 2026-12-08
/tmp/spot/q.sh fin_01 "... contract_id VC-0002 by month" -> Jul 246,486.94 Aug 259,419.33 Sep 257,574.47 Oct 258,895.03
```

## Test suite after the T-004 / T-005 pre-freeze fixes
`git status` showed both fixes landed (data/sql/golden_sql.jsonl, items.py, README; data/docs/golden_docs.jsonl,
POL-019.md, README; handoff lines in T-004 and T-005).
```
$ python3 -m pytest tests -q -p no:cacheprovider
FAILED tests/eval/test_agreement.py::test_blind_sheet_hides_labels - AssertionError:
  ['SQL-066: question/persona differ from the item', 'SQL-113: question/persona differ from the item']
1 failed, 277 passed in 20.42s
```
Cause: sql-data-gen reworded SQL-066 and SQL-113 (fixes for step1-agreement.md disagreements); the blind sheet
holds the wording the labeler saw. The sheet is a record and was not rewritten. Fix (tester lane):
`eval/agreement/post_sample_rewords.jsonl` lists each reworded id with its sheet wording, current wording and
reason; `tests/eval/test_agreement.py::test_blind_sheet_hides_labels` accepts a mismatch only for an exact ledger
match and fails on stale entries. Negative check: dropping the SQL-113 ledger line -> `1 failed` with
"SQL-113: question differs from the item and no matching post_sample_rewords entry"; restored -> pass.
```
$ python3 -m pytest tests -q -p no:cacheprovider
278 passed in 20.44s
```
Note: the agreement results for SQL-066/SQL-113 refer to the old wording. Re-running `draw_sample.py` would
rewrite the sheet with the new wording, and the test would then flag both ledger entries as stale.
