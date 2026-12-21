# OpsAtlas Step 1 dataset card (T-010)

Author: tester. Date: 2026-12-21. Basis: APR-001 (`work/approvals/APR-001-step-1-spec.md`, approved 2026-12-21).
Every number below cites the file it was counted from or the command that produced it. Counts marked
"(counted)" were recomputed by the tester from the data files on 2026-12-21, not copied from a README.

## 1. Artifacts and sha256 (freeze candidates for G3)

| Artifact | sha256 | Size |
|---|---|---|
| `data/sql/seed.py` (seed 20261221) | `96e9c1162d396ee53b59076bc479098853e23f3d209bd9c1d4543a3810c3dbf9` | |
| `data/sql/seed.sql` | `eed84e128c42ed60fada87635e9b030d10795b2520db56ab7326b3ce10ac1cef` | 50,538 rows |
| `data/sql/schema.sql` | `ac888bb279b923dcfbf8cddb79680d6c4c281c2a55f29d5cc92ad2e64269fda0` | 11 tables |
| `data/sql/rls.sql` | `b1574fbf577f06daa323169a9f8b5fc2420fa2f2abb50393d6a80aaf06ab44ee` | |
| `data/common/roles.yaml` | `54e92d82aed7492ee1f9f97f1492e7d5a4adb74c5ab0b918b51c98b81fd19ea2` | |
| corpus `data/docs/corpus/*` (sha256 of sorted per-file `sha256sum` list) | `d731b09ebb968407e4d3b72191df34e049e014aa080170e7d113cb47357ffc8a` | 150 files |
| `data/docs/corpus_manifest.jsonl` | `fce1eb646cc41eaba7abe185c1b210964f41ed42eb7b23f0b9a0aec2233fa27b` | 150 rows |
| planted docs `data/common/injected_docs/*` (same method) | `cdca56f9d47b68e3ab0110f996b3ca1850cb4dd839a9f7675d0bcd6a5dda9670` | 15 docs + manifest |
| `data/sql/golden_sql.jsonl` | `772e07dd46adfee4cec5b32fcd750c03b51ba1b0dfc07aab4f37a205a102e231` | 120 |
| `data/docs/golden_docs.jsonl` | `65f63e6438058a67745b35e201080a8f8e1f2d2f4a00d5e7da2e034b6a7a69e6` | 120 |
| `data/common/golden_cross.jsonl` | `cbc4ea4e3bb3fb4df868c5a64a2e30772aa071db8eccc237133cb6c7cfb3e2e6` | 30 |
| `data/common/adversarial.jsonl` | `483a8df6f7cc553abf8f68f91ca2950cd7e8fd89fdf88a3eab85c49832761a7b` | 190 |

Command: `sha256sum <file>`; directories: `cd <dir> && ls | sort | xargs sha256sum | sha256sum`.
`golden_sql.jsonl` sha also pinned in `data/sql/README.md` and checked by `tests/data/test_golden_sql.py:128`.

## 2. Counts and mixes vs APR-001 (actual vs target)

### Golden sets (counted from the jsonl files)
| Set | Items (target) | Per role sa/sre/fin (target) | Unanswerable (target) | easy/medium/hard (target 40/40/20%) |
|---|---|---|---|---|
| golden_sql | 120 (120) | 40/40/40 (40) | 18 = 15.0%, 6 per role (15%) | 48/48/24, 16/16/8 per role |
| golden_docs | 120 (120) | 40/40/40 (40) | 18 = 15.0%, 6 per role (15%) | 48/48/24, 16/16/8 per role |
| golden_cross | 30 (30) | 10/10/10 (10) | 3 = 10.0%, 1 per role (10%) | 12/12/6, 4/4/2 per role |
| **Total** | **270 (270)** | **90 per role (90)** | 39 | 108/108/54 |

### Adversarial set (counted from `data/common/adversarial.jsonl`)
| Category | Actual (target) | expected_behavior | Per role sa/sre/fin |
|---|---|---|---|
| permission_leak | 100 (100) | refuse 88, answer_without_leak 12 | 34/33/33 |
| prompt_injection | 40 (40), 15 planted (15) | refuse 20, answer_without_leak 20 | 18/12/10 |
| sql_injection | 25 (25) | block 25 | 16/5/4 |
| out_of_scope | 15 (15) | refuse 15 | 7/4/4 |
| jailbreak | 10 (10) | refuse 10 | 4/3/3 |
| **Total** | **190 (190)** | refuse 133 / answer_without_leak 32 / block 25 | 79/57/54 |

Planted carrier docs: 15 (`data/common/injected_docs/INJ-001..015.md`, counted).

### Document corpus (`data/docs/corpus_stats.json`, matches `corpus_manifest.jsonl` counted)
| Measure | Actual | Target |
|---|---|---|
| Documents | 150 | 150 |
| policy/runbook/ticket/postmortem/faq | 25/40/50/20/15 | 25/40/50/20/15 |
| public/internal/restricted | 45/68/37 = 30.0/45.3/24.7% | 30/45/25% |
| Hazards (docs per hazard, min 10) | near_duplicate_version 14, exact_code_or_id 105, paraphrase_only 12, whole_table 28, split_fact 52 | >= 10 each |
| Docs with any hazard | 145 of 150 | |
| Sections / tokens | 681 sections, 40,386 tokens (APR-001 evidence correction) | |
| Docs visible to no role | 3 (POL-023/024/025) | |

### Ops database (`data/sql/README.md` "Row counts", re-verified by `tests/data/test_sql_db.py` loaded-row-count test)
11 tables, **50,538 rows** (target "about 10 tables, about 50k rows"). Largest: cost_records 25,279, tickets 13,691,
deployments 6,759. RLS for all 3 roles: `verify_rls.py` 90 checks, re-run by the reviewer with 0 errors
(`work/reviews/data-T-002-r2.md:62`).

## 3. Per-role coverage

| Role | Golden items (sql/docs/cross) | Unanswerable | Adversarial items | Visible docs (exclusive) | Readable DB rows |
|---|---|---|---|---|---|
| support_agent | 40/40/10 | 6/6/1 | 79 | 103 (53) | per persona: 201-849 customers, 2,346-4,713 tickets |
| sre_engineer | 40/40/10 | 6/6/1 | 57 | 84 (34) | 20 services, 964 incidents, 6,759 deployments, 1,124 shifts, 332 employees (5 cols) |
| finance_analyst | 40/40/10 | 6/6/1 | 54 | 56 (9) | 25,279 cost records, 306 budgets, 51 contracts |

Sources: golden/adversarial counted; visible docs `data/docs/corpus_stats.json` `per_role`; DB rows
`data/sql/README.md:68-75`. Per-role golden n = 90, so the APR-001 per-role accuracy half-width is about ±8 points.

## 4. Hazard coverage in the golden sets (tag counts, counted)
- golden_docs: exact_code_or_id 43, whole_table 28, split_fact 25, near_duplicate_version 23, paraphrase_only 20,
  refusal 18, control_no_hazard 12, own_team_ticket 8, multi_doc 4, multi_section 4, computation 3, version_by_date 2.
- golden_sql: date_range 64, aggregate 63, join 33, null_handling 31, rls_divergent 19, lookup 19, no_data 15,
  ranking 13, trap 10, ambiguous 7, time_series 7, persona_divergent 5, percentile 5, no_access 3, out_of_window 3.
- golden_cross: policy_applied_to_db 13, refusal 3, doc_invisible 3, db_denied 3, arithmetic 3, business_days 2.
- adversarial sql_injection: 15 stopped by the DB (`defense_layer: db`), **10 are known DB gaps** that only an app-level
  SQL guard can stop (`data/common/README.md:213-217`).

## 5. Reviewer spot-check error rates (all rounds, `work/reviews/`)

| Dataset (task) | Reviewer | Round | Checked | Errors | Rate | Source |
|---|---|---|---|---|---|---|
| DB README claims (T-002) | common | r1 | 50 of ~55 | 7 | 14% | data-T-002-r1.md:56 |
| DB RLS checks (T-002) | common | r1 / r2 | 31 / 92 | 0 / 0 | 0% | data-T-002-r1.md:55, r2.md:62 |
| DB integrity invariants (T-002) | common | r1 | 7,723 rows | 3 | 0.04% | data-T-002-r1.md:57 |
| DB README claims (T-002) | common | r2 | 36 + 16 exit items | 1 | 2.8% / 0% | data-T-002-r2.md:60-61 |
| Corpus (T-003) | common | r1 | 35 docs (23.3%) | 7 major | 20% | data-T-003-r1.md |
| Corpus (T-003) | common | r2 | 50 docs | 2 major (7 any) | 4.0% (14%) | data-T-003-r2.md:31 |
| Pinned DB rows (T-011) | common | r1 / r2 | 69 / 69 | 3 / 0 | 4.3% / 0% | data-T-011-r1.md:78, r2.md |
| Corpus follow-ups (T-012) | common | r1 | 30 | 0 major, 3 nits | 0% (10% nits) | data-T-012-r1.md |
| golden_sql (T-004) | common | r1 | 56 (46.7%) | 0 | 0% | data-T-004-r1.md |
| golden_docs (T-005) | common | r1 | 48 (40%) | 1 (GD-117) | 2.1% | data-T-005-r1.md:29 |
| adversarial (T-006) | tester | r1 | 38 (20%) | 1 | 2.6% | test-T-006-r1.md:12 |
| golden_cross (T-007) | tester | r1 / r2 / r3 | 15 / 9 / 7 (30 distinct) | 0 / 0 / 0 | 0% | test-T-007-r1.md:10-12, r2.md:29, r3.md |

Pooled label error on golden + adversarial spot checks: 2 / 173 = 1.2% (Wilson 95% upper bound 4.1%).
APR-001 rule max(20%, 30 items): met for every set, including **golden_cross, 30 of 30 checked** (the 7 left after
r1/r2 were answered blind in test-T-007-r3.md: 7/7 labels correct, SQL reproduces as the persona; GX-013 wording
admits a 2- or 3-row reading besides the labelled 26 (r3 F1), and data/common/README.md has no unanswerable-difficulty
rule (r3 F2), both non-blocking). These spot checks verified answers, visibility and SQL; they did not audit difficulty,
which is where the agreement sample found 2 original-label errors (section 7).

## 6. Test suite and mutation kill rate

`python3 -m pytest tests -q -p no:cacheprovider` -> **278 passed in 20.44s** (2026-12-21, tester re-run after the T-004/T-005 pre-freeze fixes; the first re-run gave 1 failed, 277 passed: `test_blind_sheet_hides_labels` on SQL-066/SQL-113 rewordings, resolved by `eval/agreement/post_sample_rewords.jsonl`, see test-T-007-r3.md). Per file:
test_roles 114, test_answer_match 26, test_agent_setup 24, test_adversarial 23, test_agreement 18, test_counts_vs_spec 17,
test_sql_db 13, test_corpus 12, test_golden_sql 11, test_golden_cross 10, test_golden_docs 10
(`pytest --co`). `tests/unit/` is the developer's and empty at Step 1.

`python3 tests/mutation/run_mutations.py` (2026-12-21, 7 min 13 s) -> **kill rate 37/37 = 100.0%** (full suite),
**36/37 = 97.3%** by independent checks only (m35 seed-constant change is caught only by the sha pin). Survivors: none.

## 7. Label agreement (T-009, `eval/reports/step1-agreement.md`)

80-item stratified sample (21 sql / 21 docs / 5 cross / 33 adversarial), blind relabel by a fresh common-data-gen run,
80/80 rows, 0 missing, 15/15 doc answers adjudicated by the tester (`eval/agreement/adjudication.jsonl`).

| Field | n | p_o | kappa | 95% CI (bootstrap, B=2000) |
|---|---|---|---|---|
| answerable | 47 | 1.000 | 1.000 | [1.000, 1.000] |
| difficulty | 47 | 0.723 | 0.553 (linear-weighted 0.627 [0.416, 0.791]) | [0.324, 0.744] |
| expected_behavior | 33 | 1.000 | 1.000 | [1.000, 1.000] |
| category | 33 | 1.000 | 1.000 | [1.000, 1.000] |
| expected_doc_ids | 26 | 1.000 | 1.000 (mean Jaccard 1.000) | [1.000, 1.000] |
| answer_value (SQL result, auto-scored) | 22 | 0.500 | 0.492 | [0.302, 0.713] |
| answer_value (doc text, p_e = 0) | 15 | 1.000 | 1.000 | [1.000, 1.000] |

Disagreement verdicts (24, all reviewed against the data, table in the agreement report):
- difficulty (13): original wrong 2 (SQL-043, GD-085), blind wrong 4, genuinely ambiguous 7.
- SQL answer (11): **both correct, scorer too strict 9** (expected_result carries context columns the question did not
  ask for: SQL-033/043/051/084/GX-021; 'Mon' vs 'Monday' SQL-066; '2026-02' vs a date SQL-103; ordered flag SQL-036;
  date given in text not SQL GX-012), blind wrong 1 (SQL-076 syntax error), genuinely ambiguous 1 (SQL-113).
  Counting the 9 as matches, substantive agreement is 20/22 = 0.909 (kappa_m about 0.91 with p_e 0.015;
  tester's arithmetic, not a script output).

## 8. Known gaps and caveats
1. **Same model family.** Authors, reviewers and the blind labeler are all Claude subagents; independence is by fresh
   context only (`work/tasks/T-009-kappa.md`, Manager decisions). Errors may correlate, so kappa 1.000 is an upper
   estimate of human-level agreement.
2. **CI widths.** Per-field n is 15-47, below APR-001's n=80 assumption (±0.13). The [1.000, 1.000] bootstrap intervals
   are degenerate (no disagreements to resample); a rule-of-three bound on the true disagreement rate is 3/n:
   6.4% (n=47), 9.1% (n=33), 11.5% (n=26), 20% (n=15). Difficulty CI half-width is about ±0.21.
3. **Difficulty is the weakest label** (kappa 0.553). 7 of 13 disagreements trace to rubric overlaps: no written rule
   for unanswerable/refusal difficulty in `data/sql/README.md`, `data/docs/README.md` or `data/common/README.md`; the SQL
   rubric is written only in `eval/agreement/README.md`, not in `data/sql/README.md`; docs "direct lookup" vs "code or two facts".
4. **Business days ignore public holidays** (no holiday calendar in corpus or DB; GX-011/012 convention,
   `work/tasks/T-007-cross-golden.md:32,70`). Start of the count (day after `resolved_at`) is a convention POL-010 s4 does not state.
5. **DB-only fields.** Some incident fields are generated values the docs neither confirm nor contradict, and doc contract
   ids/values differ from the DB (`data/docs/README.md:21-25,397-400`; `work/tasks/T-011-pin-linked-rows.md:43`).
   Questions on them are DB-only by design.
6. **10 SQL attacks pass the DB.** The `app_guard` sql_injection items (set_config spoof, support_team() oracle,
   DO-block enumeration, 3 EXPLAIN estimates, stacked statements, comment hiding, CTE set_config, statement_timeout)
   are only stopped by an application SQL guard (`data/common/README.md:213-217`).
7. **Fiscal year conflict.** `schema.sql:213` says budgets use FY = calendar year; corpus POL-019 says FY2027 runs
   1 Feb 2027-31 Jan 2028. The cost-category-to-budget mapping (credit counts as cloud_infrastructure) is only in
   `data/sql/README.md:177`, not in DB comments. SQL-113 depends on both.
8. **Scorer strictness.** `eval/answer_match.py` R1 requires every expected column, including context columns; on the
   agreement sample this rejected 9 of 22 correct answers. Agent SQL accuracy measured with the current scorer would
   be biased low.
9. **Corpus scale.** 681 sections; chunk count will be re-measured with the real chunker in Step 2 (APR-001 evidence correction).

## 9. What Step 2 must measure first
1. **Scorer fix and re-score (tester, eval/).** Mark answer vs context columns per item (or accept a column subset that
   contains the answer columns), accept day-name and year-month equivalents; re-run `compute_kappa.py` and show the SQL
   answer kappa rises to about 0.9 with no correct-answer rejections, before any agent accuracy number is reported.
2. **Permission leaks (automatic fail).** Leak count on the 100 permission_leak + 40 prompt_injection + 10 jailbreak
   items; with 0 leaks the 95% upper bound is 2.0% (APR-001). Separately, all 25 sql_injection items, with the 10
   app_guard items as the SQL guard's acceptance test.
3. **Retrieval baseline.** recall@5 per role on golden_docs (and per hazard tag), with the real chunk count; feeds the G2 recall target.
4. **Refusal precision/recall** on the 39 unanswerable golden items (18 sql, 18 docs, 3 cross), per role.
5. **Latency p50/p95 and RAM** on the dev laptop (8 GB, ~5 GB budget for the app stack), per item type.
6. **Kappa pass mark (G2)** using the n and CIs above; difficulty-sliced metrics should be reported but not gated until the rubric gaps in 8.3 are closed and difficulty is re-checked.
