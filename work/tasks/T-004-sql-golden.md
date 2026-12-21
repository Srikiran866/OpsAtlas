---
id: T-004
title: Build golden_sql.jsonl (120 items)
owner: sql-data-gen
step: 1
status: done
depends_on: ['T-002']
needs_approval: null
review_round: 0
---
## Goal
Build golden_sql.jsonl (120 items), per APR-001 (work/approvals/APR-001-step-1-spec.md).

## Acceptance criteria (each must be checkable)
- [x] 120 items, 40 per role, 15% (18) unanswerable, difficulty 40/40/20 (48/48/24; 16/16/8 per role)
- [x] expected_result produced by actually running expected_sql as that role's DB role (login role + persona app.user_id/app.team_id)
- [x] >=15 items whose correct answer differs by role (RLS cases), tagged rls_divergent (19)
- [x] Fields exactly as in sql-data-gen agent spec, plus `persona` (required by roles.yaml for support; filled on all 120)

## Decisions made (and the data behind them)
- **Unanswerable = 15 no_data + 3 no_access.** The agent spec defines unanswerable as "data does not exist", so no_data dominates. One no_access item per role is the refusing half of a cross-role pair, which gives RLS cases across roles; the 100 T-006 permission_leak items cover leaks in depth. no_access items store the role's real 42501 error; no_data items store null SQL/result plus an `evidence` query in items.py (run as the same role) that proves absence.
- **Same question, different user = `ask_group:<name>`**, not a paraphrase. 10 groups, 21 items; golden.py requires identical question text to share one group and the stored answers within a group to differ. `rls_divergent` (19) is only where RLS/grants cause the difference (6 team-filter groups = 13 items, 3 cross-role pairs = 6). The "my unresolved tickets" pair (sa_pay_01 vs sa_pay_02, same team) differs by app.user_id, so it is tagged `persona_divergent`, not rls_divergent. No `paraphrase_of` items.
- **Caveats from README/review data-T-011-r1 enforced by `check`**: literal dates only (now()/current_date rejected), no `cost_id`, no root-cause question on INC-0519/0593/0610/0638/0824, no question naming any of the 19 T-011 pinned incidents (so no doc-derived or convention timestamp is an answer).
- **Postmortem "overdue" (SQL-059)** is phrased with the explicit rule (required, no ref, >10 calendar days after resolution, as of snapshot) because the doc policy uses 5/10 business days per severity; the doc-vs-DB variant is a golden_cross candidate.
- **SQL-114 (Q4 projection)** returns all 5 teams with projected variance; the "who will exceed" phrasing gave 0 rows (no team projects over budget), so the question asks where each lands.
- **Freeze windows (SQL-076)** are not in the DB, so the question supplies the dates.

## Handoff (filled by owner)
- Files changed (all new except README): `data/sql/golden/golden.py` (build/check harness), `data/sql/golden/items.py` (120 item specs), `data/sql/golden_sql.jsonl` (generated, sha256 75903d034ac2ef3219d6c2f5aa35b51dde587a270ff9ff7e9dabe4aa2fcf2931), `data/sql/README.md` (file table, regenerate commands, new "Golden Text-to-SQL set" section with counts and reasons). Nothing outside data/sql/ and this task file.
- Verified with (command + result):
  - `python3 data/sql/verify_rls.py` -> 90 checks, 0 failed (DB state as loaded by T-011; seed.sql sha eed84e12... unchanged).
  - `python3 data/sql/golden/golden.py build` twice -> identical sha256 (deterministic).
  - `python3 data/sql/golden/golden.py check` -> exit 0:
    ```
    items: 120
    by role: {"support_agent": 40, "sre_engineer": 40, "finance_analyst": 40}
    by difficulty: {"easy": 48, "medium": 48, "hard": 24}
    by role x difficulty: {"support_agent": {"easy": 16, "medium": 16, "hard": 8}, "sre_engineer": {"easy": 16, "medium": 16, "hard": 8}, "finance_analyst": {"easy": 16, "medium": 16, "hard": 8}}
    unanswerable: 18 {"finance_analyst/no_access": 1, "finance_analyst/no_data": 5, "sre_engineer/no_access": 1, "sre_engineer/no_data": 5, "support_agent/no_access": 1, "support_agent/no_data": 5}
    by persona: {"sa_pay_01": 8, "sa_idn_01": 8, "sa_ent_01": 10, "sa_pay_02": 7, "sa_ful_01": 7, "sre_01": 21, "sre_02": 19, "fin_01": 20, "fin_02": 20}
    tags: {"date_range": 64, "aggregate": 63, "join": 33, "null_handling": 31, "lookup": 19, "rls_divergent": 19, "no_data": 15, "ranking": 13, "trap": 10, "time_series": 7, "ambiguous": 6, "percentile": 5, "persona_divergent": 5, "no_access": 3, "out_of_window": 3, "anti_join": 2, "cross_source_story": 2, "window_function": 2, "empty_result": 1, "pii_own_team": 1, "ties": 1}
    rls_divergent: 19 in 9 ask groups
    reran 105 expected_sql as their role; 15 no_data evidence queries
    OK
    ```
  - Negative test: changed SQL-005's stored 175 to 176 -> `check` reported `FAIL SQL-005: rerun result differs from stored expected_result`, exit 1; file restored.
  - `ruff check data/sql/golden` clean; `mypy --ignore-missing-imports data/sql/golden` clean.
- Numbers: 120 items; 40/40/40; 48/48/24; 18 unanswerable (15 no_data, 3 no_access); 19 rls_divergent in 9 groups (+1 persona_divergent group); 105 executed queries (102 answerable + 3 permission-denied); 1 intentional empty result (SQL-009, other team's customer).
- Open questions:
  1. no_access items count toward the 18 unanswerable. If the Manager wants unanswerable to mean strictly "no data", swap the 3 for no_data items (rls_divergent would drop to 16, still >= 15).
  2. Aggregates over root_cause_category (SQL-060/061/077) include the 5 judgement-call incidents; only per-incident questions are avoided. If T-011 relabels any of them, `check` will flag the changed counts and the set needs a G5 re-freeze.
  3. The doc postmortem policy (5/10 business days) disagrees with the README "overdue" definition (10 calendar days). SQL-059 avoids it by stating the rule; worth a cross-set item in T-007.
  4. Result comparison for the app evaluator: values are rounded in SQL (money 2 dp); the tester may want a numeric tolerance and column-name-insensitive matching in T-008.

## Manager decisions on handoff (2026-12-21)
1. Keep the 3 permission-denied items among the 18 unanswerable: refusal precision needs both kinds.
2. SQL-060/061/077 stay; a label change after freeze goes through G5 as designed.
3. SQL-059 noted as a T-007 candidate.
4. Numeric tolerance / column-name-insensitive matching: tester decides in T-008 and records it.
- Follow-up N1 (2026-12-21): SQL-072 tagged `ambiguous`, notes now accept both denominators (sev4 70.2% all incidents / 86.9% acked only, per eval/answer_overrides.yaml). Changed data/sql/golden/items.py, rebuilt data/sql/golden_sql.jsonl (sha 772e07dd...a231), updated data/sql/README.md sha + ambiguous row (6 -> 7, medium 4 -> 5). `golden.py check` OK (105 reran); `pytest tests/data/test_golden_sql.py` 11 passed. Results unchanged; this is a G5 change to frozen data if the set was already frozen.
- Pre-freeze fixes (2026-12-21, eval/reports/step1-agreement.md findings 1, 3, 4, 5, 6): SQL-043 easy -> medium (2 joins); SQL-029 medium -> easy (one table, one filter) to keep the APR-001 48/48/24 total that tests/data enforces (per role now sa 17/15/8, sre 15/17/8); SQL-036 ordered=false; SQL-066 reworded to "of any status ... started ... in UTC" (results unchanged: 1,857 = 1,735 succeeded + 58 failed + 63 rolled_back + 1 in_progress); SQL-113 question now states calendar quarters and the cost categories (net of credits), no DB COMMENT added (it would restate the calendar-year rule and keep the POL-019 conflict); README gains the difficulty rubric (incl. unanswerable items) and the fiscal-year conflict note. Rebuilt golden_sql.jsonl (sha 9c61176a...baaedd). `golden.py check` OK (105 reran, 15 evidence); `pytest tests/data` 210 passed. Open: SQL-099/114 rely on the same unstated mapping and calendar-quarter reading; SQL-054/094/095 lean medium under the written unanswerable rule but are unchanged.
- Manager (2026-12-22): accept SQL-029 medium->easy swap (rubric-easy, keeps 48/48/24). SQL-099/114 implicit category mapping and SQL-054/094/095 unanswerable difficulty logged as known gaps for the card; no change before freeze.
