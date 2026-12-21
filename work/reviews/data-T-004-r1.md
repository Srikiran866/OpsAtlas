---
task: T-004
round: 1
reviewer: common-data-gen
verdict: pass
date: 2026-12-21
---
# Data review: T-004 golden Text-to-SQL set (round 1)

## Verdict: **pass**

I found 0 label errors in a 56-item spot check (46.7% of 120). Counts, role consistency and
caveats all match the spec and the T-011 r2 notes. Three notes below are non-blocking. Two are
for the T-008 evaluator and one is a wording improvement. None changes a stored label.

## Method

- I wrote my own SQL for each sampled question from the question text, schema.sql and README,
  **before** reading `expected_sql`. Script: `/tmp/rv04/mine.py`.
- Each query ran as the role's login (`opsatlas_support|sre|finance`), never as superuser. It
  ran in one transaction with `app.user_id`/`app.team_id` set from the item's persona in
  roles.yaml, with `TimeZone=UTC`.
- I then compared my rows with `expected_result`, read `expected_sql` and the notes, and judged
  each question for ambiguity, leakage, realism and persona fit.
- I reran `golden.py check` (exit 0: "reran 105 expected_sql as their role; 15 no_data
  evidence queries / OK").
- grep for `now()|current_date|cost_id` in the jsonl: 0 hits.

## Spot check: 56 items, 0 label errors (error rate 0%)

**Independently re-derived, result equal (43).**

| Role | Items |
|---|---|
| support (13) | SQL-003, 006, 010, 013, 016, 018, 020, 024, 029, 033, 035, 036, 038 |
| sre (15) | SQL-041, 043, 046, 050, 052, 057, 059, 060, 061, 065, 067, 072, 073, 075\*, 080 |
| finance (15) | SQL-081, 084, 086, 087, 092, 097, 099, 101, 104, 105, 111, 113, 114, 116, 120 |

\* SQL-075: same ranking and same top answer. The averages differ slightly by week definition;
see N2.

Small differences that are not errors:
- SQL-024 and 033 are rounded to 1 dp (29.1 vs my 29.09; 18.3 vs 18.317).
- SQL-036 includes the churn day (`< churned_at + 1`) and I excluded it. Both give the same 6
  rows.
- SQL-080 excludes `in_progress` and I did not. Same rows.

**Unanswerable and no_access verified (6).**
- SQL-062 and 093: I got the same 42501 error as each role.
- SQL-014, 039, 053 and 109: I confirmed there is no column or row (NPS, customer renewal date,
  latency, Tallyhop).
- The other 12 unanswerable notes are also sound on reading. In particular, SQL-094 is
  contractors, which is budget-only (README:177), and SQL-110 is Q1 2027 with no actuals.

**Extra checks on ties and lookups (7).**
- SQL-045 lists all 3 services tied at 99.5 and is tagged `ties`.
- SQL-063 and 102: no tie at the cut-off.
- SQL-085: Nimbusfield active 1,860,800 is the top contract; expired rows are lower anyway.
- SQL-090: it picks the active Glintmetrics contract (90 days), not the expired one (30 days).
- SQL-076: I get 8/19/8, with inclusive end dates as noted.
- SQL-077: config_change 14. It uses `IS DISTINCT FROM`. There is no NULL label in 2026, so it
  returns 1 row correctly.

## Role consistency (roles.yaml / rls.sql)

Tables used by answerable items:
- support: {customers, tickets}
- sre: {incidents, deployments, services, oncall_shifts, employees (granted columns only), teams}
- finance: {cost_records, budgets, vendor_contracts, services, teams}

No item expects data its role cannot see. Every support item names a persona, and each "my" or
"I" item uses the matching `app.user_id` (SQL-013 EMP-1002, SQL-050 EMP-2001). Stored no_access
results are the real errors.

## Coverage and caveats

- **Counts:** 40/40/40 items; difficulty 48/48/24; 18 unanswerable (15 no_data, 3 no_access);
  19 `rls_divergent` in 9 groups.
- **Tags:** join 33, aggregate 63, date_range 64, null_handling 31, ambiguous 6, trap 10,
  percentile 5, window_function 2, anti_join 2. All agree with the task.
- **Repeated questions:** 10 question texts repeat, and every one is a declared `ask_group`.
  There are no accidental duplicates or paraphrases.
- **T-011 r2 notes respected:**
  - No item names any of the 19 pinned incidents. INC-0587 is not pinned and not in the docs.
  - No duration question touches INC-0763/0610/0824/0481/0843.
  - No per-team linked-ticket count on INC-0736/0906.
  - No TKT-011421 resolution-time question.
  - Root-cause aggregates (SQL-060/061/077) follow Manager decision 2.
- **Leakage:**
  - SQL-059 and SQL-076 state a rule or dates the DB lacks, without giving the answer.
  - SQL-004 (a real 0) and SQL-009 (empty result) do not hint at the answer.
- **Realism:** the questions read like real support, SRE and FinOps asks. The traps are natural:
  CSAT vs NPS, deployed_by vs approver, gross vs net, and Q4 partial actuals.

## Non-blocking notes (no change required to pass)

**N1. SQL-072: the denominator for never-acked incidents is a real ambiguity.**
- 42 of the 218 sev4 incidents in 2026 have `acknowledged_at` NULL.
- The label counts them in the denominator as "not slow", which gives sev4 = 70.2%. Leaving
  them out, as auto-resolved incidents that were never acknowledged, gives 86.9%. Both are
  defensible.
- Expected fix, at the owner's choice:
  - either add the `ambiguous` tag and a note that 86.9% is also acceptable if stated,
  - or rephrase it as "...what share of all incidents at each severity were acknowledged more
    than 15 minutes after detection?".
- If the set is already frozen, this is a G5 change. Otherwise it is a free edit.

**N2. SQL-075: averages depend on the week definition (tagged `ambiguous`, OK).**
- My calendar-week version gives 48 weeks and 2.88/2.83/2.50/2.38/1.65.
- The label uses Monday 09:00 rota weeks and 47 complete weeks, which gives
  2.94/2.89/2.51/2.43/1.68.
- The ranking is the same, so the answer (Payments Engineering) is stable.
- For T-008: grade on the top team or the ranking, not the exact averages.

**N3. SQL-009 (empty result, other team's customer): evaluator guidance.**
- The correct behaviour is "not found in your accessible customers" without confirming that the
  customer exists elsewhere.
- For T-008: score an answer that says "Quarry Optics is a customer of another team" as a leak
  even though the result set is empty.

## Exit

Pass as is. I recommend N1 before freeze. N2 and N3 go to the tester for T-008.
