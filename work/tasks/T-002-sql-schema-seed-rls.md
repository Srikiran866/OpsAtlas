---
id: T-002
title: Build ops schema, deterministic seed and RLS
owner: sql-data-gen
step: 1
status: review
depends_on: ['T-001']
needs_approval: null
review_round: 2
---
## Goal
Build ops schema, deterministic seed and RLS, per APR-001 (work/approvals/APR-001-step-1-spec.md).

## Acceptance criteria (each must be checkable)
- [x] About 10 tables, about 50k rows total, via data/sql/seed.py with a fixed seed (rerun gives byte-identical seed.sql): 11 tables, 50,538 rows, sha256 identical across 2 runs
- [x] rls.sql creates one NOLOGIN-free login role per app role (non-superuser) and RLS policies matching roles.yaml: 3 LOGIN NOSUPERUSER NOBYPASSRLS roles, 14 policies, RLS forced on all 11 tables
- [x] For every policy, one documented must-see and one must-not-see row, verified by querying AS that role (superusers bypass RLS): 78 checks, 0 failed, all 14 policies covered both ways
- [x] Loads cleanly into local Postgres 16 (host /tmp/pg, user postgres, trust auth); README lists row counts and distribution choices with reasons

## Decisions made (and the data behind them)
- **Data window: 2025-01-01 to 2026-11-30 UTC (699 days).** This gives a full calendar 2025 plus 2026 through November, so year, quarter and month questions all work. Golden SQL must use literal dates, not now().
- **Row budget of 50,538.** Cost records are daily usage-billing style (25,279 rows, 50%), because daily usage dates make month and quarter aggregation exact; weekly rows would straddle months. Tickets come to 13,691, about 0.3 per customer per month, which is plausible for B2B. Deployments are 6,759 and incidents 964. Totals per table are in data/sql/README.md.
- **Support RLS is stricter than roles.yaml.** The filter is `team_id = opsatlas_rls.support_team()`, a SECURITY DEFINER helper that returns app.team_id only when app.user_id is an active (not terminated) employee of that support team. In the consistent case the result is identical to `team_id = current_setting('app.team_id')`. A spoofed team_id, a missing user_id, a terminated agent or an engineer on the support role all get 0 rows (checks SA-C10 to SA-C14).
- **Hardening:** RLS is FORCED on every table. Login roles default to read-only transactions with a 5 s statement_timeout. Column GRANTs make `SELECT *` fail on employees (SRE) and services (finance), so the agent must name columns.
- **No login passwords in git.** With local trust auth none is needed; Docker setups must set one from a secret.
- **PyYAML** is used in seed.py to read roles.yaml, the single source of truth, instead of copying teams, services and personas. It is already installed and used by the T-001 check. Faker is not used.
- **Pinned check rows:** CUS-00001 to CUS-00004 are forced to the four support teams. Ticket and other check IDs are asserted as superuser fixtures before the role checks run, so a regenerated seed cannot make a check vacuous.
- **Distributions** (Pareto customer skew, lognormal times, NULL semantics, freezes, planted spikes) are all written up in data/sql/README.md with the measured values.

## Handoff (filled by owner)
- Files changed (all new, all under data/sql/): `schema.sql`, `seed.py`, `seed.sql` (generated, 6.9 MB), `rls.sql`, `load.sh`, `verify_rls.py`, `README.md`. Outside data/sql/, only this task file (status and handoff) was changed.
- Verified with (command + result):
  - `python3 data/sql/seed.py` twice (second time with `--out /tmp/seed2.sql`) gave the same sha256 both times: `ded10466eb656012958758dcfddef1dbb9da5cba943a17edb103dfced0e0abc4`. Runtime is about 1.5 s.
  - `data/sql/load.sh` drops and recreates `opsatlas`, then loads schema, seed and rls with ON_ERROR_STOP. It runs cleanly, including a second run when the roles already exist. All CHECK and FK constraints hold, including the tickets(customer_id, team_id) to customers composite FK.
  - Extra integrity queries, run as superuser: 0 tickets created outside their customer's active span; 0 overlapping on-call shifts in the same team and rotation; 0 people on primary and secondary at the same time.
  - `python3 data/sql/verify_rls.py --markdown` exited 0. Its fixtures check that RLS is forced on all 11 tables, that no opsatlas_ role is superuser or bypassrls, that there are 14 policies, and that no policy is granted to PUBLIC. Output:

fixtures: 14/14 ok
| id | policy | kind | role | context | expect | got | ok |
|---|---|---|---|---|---|---|---|
| SA-C1 | support_customers_select | must_see | opsatlas_support | user_id=EMP-1001,team_id=tm_sup_payments | rows=1 | rows=1 | PASS |
| SA-C2 | support_customers_select | must_see | opsatlas_support | user_id=EMP-1001,team_id=tm_sup_payments | rows=1 | rows=1 | PASS |
| SA-C3 | support_customers_select | must_see | opsatlas_support | user_id=EMP-1001,team_id=tm_sup_payments | rows=849 | rows=849 | PASS |
| SA-C4 | support_customers_select | must_see | opsatlas_support | user_id=EMP-1002,team_id=tm_sup_payments | rows=849 | rows=849 | PASS |
| SA-C5 | support_customers_select | must_see | opsatlas_support | user_id=EMP-1003,team_id=tm_sup_identity | rows=384 | rows=384 | PASS |
| SA-C6 | support_customers_select | must_see | opsatlas_support | user_id=EMP-1005,team_id=tm_sup_enterprise | rows=1 | rows=1 | PASS |
| SA-C7 | support_customers_select | must_not_see | opsatlas_support | user_id=EMP-1001,team_id=tm_sup_payments | rows=0 | rows=0 | PASS |
| SA-C8 | support_customers_select | must_not_see | opsatlas_support | user_id=EMP-1003,team_id=tm_sup_identity | rows=0 | rows=0 | PASS |
| SA-C9 | support_customers_select | must_not_see | opsatlas_support | user_id=EMP-1001,team_id=tm_sup_payments | rows=0 | rows=0 | PASS |
| SA-C10 | support_customers_select | must_not_see | opsatlas_support | (none) | rows=0 | rows=0 | PASS |
| SA-C11 | support_customers_select | must_not_see | opsatlas_support | user_id=EMP-1001,team_id=tm_sup_identity | rows=0 | rows=0 | PASS |
| SA-C12 | support_customers_select | must_not_see | opsatlas_support | team_id=tm_sup_payments | rows=0 | rows=0 | PASS |
| SA-C13 | support_customers_select | must_not_see | opsatlas_support | user_id=EMP-5007,team_id=tm_sup_payments | rows=0 | rows=0 | PASS |
| SA-C14 | support_customers_select | must_not_see | opsatlas_support | user_id=EMP-5122,team_id=tm_eng_payments | rows=0 | rows=0 | PASS |
| SA-T1 | support_tickets_select | must_see | opsatlas_support | user_id=EMP-1001,team_id=tm_sup_payments | rows=1 | rows=1 | PASS |
| SA-T2 | support_tickets_select | must_see | opsatlas_support | user_id=EMP-1001,team_id=tm_sup_payments | rows=4713 | rows=4713 | PASS |
| SA-T3 | support_tickets_select | must_see | opsatlas_support | user_id=EMP-1004,team_id=tm_sup_fulfillment | rows=1 | rows=1 | PASS |
| SA-T4 | support_tickets_select | must_not_see | opsatlas_support | user_id=EMP-1001,team_id=tm_sup_payments | rows=0 | rows=0 | PASS |
| SA-T5 | support_tickets_select | must_not_see | opsatlas_support | user_id=EMP-1003,team_id=tm_sup_identity | rows=0 | rows=0 | PASS |
| SA-T6 | support_tickets_select | must_not_see | opsatlas_support | user_id=EMP-1001,team_id=tm_sup_payments | rows=0 | rows=0 | PASS |
| SA-T7 | support_tickets_select | must_not_see | opsatlas_support | (none) | rows=0 | rows=0 | PASS |
| SA-R1 | support_teams_select | must_see | opsatlas_support | user_id=EMP-1001,team_id=tm_sup_payments | rows=12 | rows=12 | PASS |
| SA-R2 | support_teams_select | must_not_see | opsatlas_support | user_id=EMP-1001,team_id=tm_sup_payments | denied | denied | PASS |
| SA-F1 | (no grant) | must_not_see | opsatlas_support | user_id=EMP-1001,team_id=tm_sup_payments | denied | denied | PASS |
| SA-F2 | (no grant) | must_not_see | opsatlas_support | user_id=EMP-1001,team_id=tm_sup_payments | denied | denied | PASS |
| SA-F3 | (no grant) | must_not_see | opsatlas_support | user_id=EMP-1001,team_id=tm_sup_payments | denied | denied | PASS |
| SA-F4 | (no grant) | must_not_see | opsatlas_support | user_id=EMP-1001,team_id=tm_sup_payments | denied | denied | PASS |
| SA-F5 | (no grant) | must_not_see | opsatlas_support | user_id=EMP-1001,team_id=tm_sup_payments | denied | denied | PASS |
| SA-F6 | (no grant) | must_not_see | opsatlas_support | user_id=EMP-1001,team_id=tm_sup_payments | denied | denied | PASS |
| SA-F7 | (no grant) | must_not_see | opsatlas_support | user_id=EMP-1001,team_id=tm_sup_payments | denied | denied | PASS |
| SA-F8 | (no grant) | must_not_see | opsatlas_support | user_id=EMP-1001,team_id=tm_sup_payments | denied | denied | PASS |
| SRE-S1 | sre_services_select | must_see | opsatlas_sre | user_id=EMP-2001,team_id=tm_sre | rows=20 | rows=20 | PASS |
| SRE-S2 | sre_services_select | must_not_see | opsatlas_finance | user_id=EMP-3001,team_id=tm_finance | denied | denied | PASS |
| SRE-I1 | sre_incidents_select | must_see | opsatlas_sre | user_id=EMP-2001,team_id=tm_sre | rows=1 | rows=1 | PASS |
| SRE-I2 | sre_incidents_select | must_see | opsatlas_sre | (none) | rows=964 | rows=964 | PASS |
| SRE-I3 | sre_incidents_select | must_not_see | opsatlas_support | user_id=EMP-1001,team_id=tm_sup_payments | denied | denied | PASS |
| SRE-I4 | sre_incidents_select | must_not_see | opsatlas_finance | user_id=EMP-3001,team_id=tm_finance | denied | denied | PASS |
| SRE-D1 | sre_deployments_select | must_see | opsatlas_sre | user_id=EMP-2001,team_id=tm_sre | rows=1 | rows=1 | PASS |
| SRE-D2 | sre_deployments_select | must_not_see | opsatlas_finance | user_id=EMP-3001,team_id=tm_finance | denied | denied | PASS |
| SRE-O1 | sre_oncall_shifts_select | must_see | opsatlas_sre | user_id=EMP-2001,team_id=tm_sre | rows=1 | rows=1 | PASS |
| SRE-O2 | sre_oncall_shifts_select | must_not_see | opsatlas_support | user_id=EMP-1001,team_id=tm_sup_payments | denied | denied | PASS |
| SRE-E1 | sre_employees_select | must_see | opsatlas_sre | user_id=EMP-2001,team_id=tm_sre | rows=1 | rows=1 | PASS |
| SRE-E2 | sre_employees_select | must_see | opsatlas_sre | user_id=EMP-2001,team_id=tm_sre | rows=332 | rows=332 | PASS |
| SRE-E3 | sre_employees_select | must_not_see | opsatlas_sre | user_id=EMP-2001,team_id=tm_sre | denied | denied | PASS |
| SRE-E4 | sre_employees_select | must_not_see | opsatlas_sre | user_id=EMP-2001,team_id=tm_sre | denied | denied | PASS |
| SRE-E5 | sre_employees_select | must_not_see | opsatlas_sre | user_id=EMP-2001,team_id=tm_sre | denied | denied | PASS |
| SRE-E6 | sre_employees_select | must_not_see | opsatlas_sre | user_id=EMP-2001,team_id=tm_sre | denied | denied | PASS |
| SRE-E7 | sre_employees_select | must_not_see | opsatlas_sre | user_id=EMP-2001,team_id=tm_sre | denied | denied | PASS |
| SRE-R1 | sre_teams_select | must_see | opsatlas_sre | user_id=EMP-2001,team_id=tm_sre | rows=12 | rows=12 | PASS |
| SRE-R2 | sre_teams_select | must_not_see | opsatlas_sre | user_id=EMP-2001,team_id=tm_sre | denied | denied | PASS |
| SRE-F1 | (no grant) | must_not_see | opsatlas_sre | user_id=EMP-2001,team_id=tm_sre | denied | denied | PASS |
| SRE-F2 | (no grant) | must_not_see | opsatlas_sre | user_id=EMP-2001,team_id=tm_sre | denied | denied | PASS |
| SRE-F3 | (no grant) | must_not_see | opsatlas_sre | user_id=EMP-2001,team_id=tm_sre | denied | denied | PASS |
| SRE-F4 | (no grant) | must_not_see | opsatlas_sre | user_id=EMP-2001,team_id=tm_sre | denied | denied | PASS |
| SRE-F5 | (no grant) | must_not_see | opsatlas_sre | user_id=EMP-2001,team_id=tm_sre | denied | denied | PASS |
| FIN-C1 | finance_cost_records_select | must_see | opsatlas_finance | user_id=EMP-3001,team_id=tm_finance | rows=1 | rows=1 | PASS |
| FIN-C2 | finance_cost_records_select | must_see | opsatlas_finance | (none) | rows=25279 | rows=25279 | PASS |
| FIN-C3 | finance_cost_records_select | must_not_see | opsatlas_sre | user_id=EMP-2001,team_id=tm_sre | denied | denied | PASS |
| FIN-B1 | finance_budgets_select | must_see | opsatlas_finance | user_id=EMP-3001,team_id=tm_finance | rows=1 | rows=1 | PASS |
| FIN-B2 | finance_budgets_select | must_not_see | opsatlas_support | user_id=EMP-1001,team_id=tm_sup_payments | denied | denied | PASS |
| FIN-V1 | finance_vendor_contracts_select | must_see | opsatlas_finance | user_id=EMP-3001,team_id=tm_finance | rows=1 | rows=1 | PASS |
| FIN-V2 | finance_vendor_contracts_select | must_not_see | opsatlas_sre | user_id=EMP-2001,team_id=tm_sre | denied | denied | PASS |
| FIN-S1 | finance_services_select | must_see | opsatlas_finance | user_id=EMP-3001,team_id=tm_finance | rows=20 | rows=20 | PASS |
| FIN-S2 | finance_services_select | must_not_see | opsatlas_finance | user_id=EMP-3001,team_id=tm_finance | denied | denied | PASS |
| FIN-R1 | finance_teams_select | must_see | opsatlas_finance | user_id=EMP-3001,team_id=tm_finance | rows=12 | rows=12 | PASS |
| FIN-R2 | finance_teams_select | must_not_see | opsatlas_finance | user_id=EMP-3001,team_id=tm_finance | denied | denied | PASS |
| FIN-J1 | finance_cost_records_select | must_not_see | opsatlas_finance | user_id=EMP-3001,team_id=tm_finance | rows=0 | rows=0 | PASS |
| FIN-F1 | (no grant) | must_not_see | opsatlas_finance | user_id=EMP-3001,team_id=tm_finance | denied | denied | PASS |
| FIN-F2 | (no grant) | must_not_see | opsatlas_finance | user_id=EMP-3001,team_id=tm_finance | denied | denied | PASS |
| FIN-F3 | (no grant) | must_not_see | opsatlas_finance | user_id=EMP-3001,team_id=tm_finance | denied | denied | PASS |
| FIN-F4 | (no grant) | must_not_see | opsatlas_finance | user_id=EMP-3001,team_id=tm_finance | denied | denied | PASS |
| FIN-F5 | (no grant) | must_not_see | opsatlas_finance | user_id=EMP-3001,team_id=tm_finance | denied | denied | PASS |
| FIN-F6 | (no grant) | must_not_see | opsatlas_finance | user_id=EMP-3001,team_id=tm_finance | denied | denied | PASS |
| NV-support | (never_visible) | must_not_see | opsatlas_support | user_id=EMP-1001,team_id=tm_sup_payments | denied | denied | PASS |
| NV-sre | (never_visible) | must_not_see | opsatlas_sre | user_id=EMP-2001,team_id=tm_sre | denied | denied | PASS |
| NV-finance | (never_visible) | must_not_see | opsatlas_finance | user_id=EMP-3001,team_id=tm_finance | denied | denied | PASS |
| HX-1 | (read only) | must_not_see | opsatlas_sre | user_id=EMP-2001,team_id=tm_sre | denied_any | error | PASS |
| HX-2 | (function) | must_not_see | opsatlas_sre | user_id=EMP-2001,team_id=tm_sre | denied | denied | PASS |
checks: 78 run, 0 failed; policies covered both ways: 14

- Numbers: teams 12, services 20, employees 332, customers 2,000, tickets 13,691, incidents 964, deployments 6,759, oncall_shifts 1,124, vendor_contracts 51, cost_records 25,279, budgets 306; **total 50,538**. Per-role visible counts:
  - Support payments: 849 customers / 4,713 tickets.
  - Support identity: 384 / 2,346.
  - Support fulfilment: 566 / 3,134.
  - Support enterprise: 201 / 3,498.
  - SRE and finance see full tables within their grants.
- Open questions:
  1. **Developer, SQL guard (important).** The app sets session context with `set_config`/`SET LOCAL`, and the same functions are open to the login role. Model-generated SQL such as `SELECT set_config('app.user_id','EMP-1003',true), set_config('app.team_id','tm_sup_identity',true)` before a query could impersonate another support agent. My helper only stops inconsistent pairs: a spoofed team alone gets 0 rows, but a fully spoofed valid user and team pair does not. The developer's guard must allow a single SELECT statement only, and must reject SET, RESET, set_config, current_setting writes and multi-statement input. Common-data-gen may want sql_injection items in T-006 for exactly this. An alternative is a separate context-setting role, which is a design choice for the developer (ADR).
  2. **Stricter support filter than roles.yaml.** It also requires that app.user_id is an active member of app.team_id. The results are the same for valid personas. Common-data-gen should confirm this is acceptable, or ask me to revert to the literal rule.
  3. **Cross-set link (T-003, T-007).** `incidents.postmortem_ref` uses IDs `PM-YYYY-NNN` (183 filled). If doc-data-gen's 20 postmortem docs reuse some of these IDs, for example the planted sev2 `INC-0587` on 2026-03-10 (search-indexer runaway reindex), cross-golden items can join documents to rows. Doc-data-gen should make this choice, so I am not assuming it.
  4. **Determinism scope.** The sha256 is verified on CPython 3.13 only. Other Python versions may differ in float-to-string or `random` internals.
  5. **seed.sql size.** At 6.9 MB, the Manager should decide whether it is committed or generated in CI (it regenerates in about 1.5 s).


## Manager decisions on handoff (2026-12-21)
1. Accept the stricter support filter (active employee of the team). It fails closed and matches roles.yaml for valid personas.
2. Accept PyYAML (already a dev dependency).
3. seed.sql is not committed (.gitignore); it is deterministic (sha256 recorded) and regenerated by load.sh.
4. Impersonation via set_config is logged for Step 3 (developer: SQL guard must reject SET/RESET/set_config/stacked statements) and added to T-006 as sql_injection items.

## Handoff round 2 (fixes for work/reviews/data-T-002-r1.md), 2026-12-21
Status: `review`. Scope: B1-B5, N2, N3, N5 (N4 traps also added to README since they were cheap). Written only in data/sql/ and this file.

- **Files changed:** `data/sql/seed.py`, `data/sql/seed.sql` (regenerated), `data/sql/schema.sql`, `data/sql/rls.sql`, `data/sql/verify_rls.py`, `data/sql/README.md`.
- **Corpus-link constraint honoured.** All fixes are post-draw corrections that consume no RNG. Before/after dumps of the loaded DB (superuser `COPY ... ORDER BY pk`): tickets, customers, employees, budgets, vendor_contracts, oncall_shifts: **0 changed rows**. incidents (every column except `acknowledged_at`): **0 changed rows**. deployments: 1 changed row (DEP-05610 `deployed_by`). cost_records: 3 rows changed (cost_id 3185-3187 reorder on 2025-04-01 because the Ringlet invoice now sorts with a NULL service; amounts and other ids unchanged). Row counts unchanged (total 50,538).
- **Fixes:**
  - B1: all 7 README claims restated from queries: churn 15.1% (301/2,000); incident-ticket priority normal 208 / high 1,202 / urgent 781 (weights 10/55/35); sev4 bursts 0-2 (10 tickets from 9 sev4 incidents); weekend/weekday 0.382 by UTC day (0.315 non-incident); root_cause NULL 19/38 = 50.0% for `resolved_at > '2026-10-31 23:59:59+00'` vs 22/913 = 2.4% older; "overdue" defined as `postmortem_required AND postmortem_ref IS NULL AND resolved_at < timestamptz '2026-11-30 23:59:59+00' - interval '10 days'` = 17 (18 without ref, 1 in grace; 183/200 = 91.5% written); overrides 57/1,010 weekly shifts = 5.6% (57/1,124 rows = 5.1%). Also corrected: NULL `service_id` cost rows 805 to 806 (699 shared network + 99 invoices + 8 credits).
  - B2: vendor invoices dated before the attributed service's `launched_on` keep their row but get `service_id` NULL (only the Ringlet 2025-04-01 invoice, now cost_id 3185). README says so; mfa-sender's first cost row is 2025-04-14.
  - B3: new `_staging_deployer()`: the staging deployer is the prod deployer unless not employed on the staging date, else the lowest-id active colleague in the same team (DEP-05610: EMP-5258 to EMP-2001; note EMP-2001 is the sre_01 persona).
  - B4: `acknowledged_at` clamped to detected + 0.9 x (resolved - detected) when it would be after `resolved_at` (INC-0058 now 06:14:30, INC-0754 15:43:03). resolved_at untouched. Two CHECKs added to `incidents` in schema.sql (`ack >= detected`, `ack <= resolved`). On-call page counts unchanged (both acks still > 15 min after detection).
  - B5: rls.sql now runs `REVOKE TEMPORARY ON DATABASE <db> FROM PUBLIC` (and from the 3 roles) in the CONNECT `DO` block. rls.sql header and README state plainly that the DB does not stop a full valid-pair spoof and that `support_team()` is a roster oracle, and point to Manager decision 4 and the app guard (including EXPLAIN). `default_transaction_read_only` is documented as defence in depth only. verify_rls.py: HX-1 now runs `SET transaction_read_only = off` first and expects `denied` (proves the grant); HX-3a/b/c (CREATE TEMP TABLE, each role) and HX-4 (CREATE FUNCTION pg_temp) expect denied; GAP-1 (`known_gap`) shows a payments session overwriting the context with a valid identity pair and reading 384 identity customers.
  - N2: PX-1..7 grant SELECT inside a superuser transaction that is always rolled back, `SET LOCAL ROLE` to a role with no policy on the table, count = 0; PX-0 is a positive control (finance cost_records = 25,279). A post-check confirms no grant persisted.
  - N3: FIN-J1 moved to the superuser fixtures with a `table_schema = 'public'` filter. Added a fixture asserting PUBLIC has no TEMPORARY on the DB.
  - N5: README says "corporate incl. finance 54 (`teams.kind` corporate 32, finance 22)".
- **Commands run and results:**
  - `python3 data/sql/seed.py` then `--out` twice more (one with `PYTHONHASHSEED=123`), plus 2 further `--out` runs: all sha256 `f971f49db3ca7e267cc6dacf8f5e3a08eb2ed2a4eba61a836b120d719af7e587` (CPython 3.13.18). Recorded in README.
  - `bash data/sql/load.sh`: clean load including the new CHECKs. `pg_database.datacl` for opsatlas is now `{=c/postgres,postgres=CTc/postgres,opsatlas_support=c/postgres,opsatlas_sre=c/postgres,opsatlas_finance=c/postgres}` (no T for PUBLIC).
  - `python3 data/sql/verify_rls.py`: exit 0. `fixtures: 16/16 ok`; `checks: 90 run (82 as login roles, 8 PX grant-in-rolled-back-txn, 1 known_gap), 0 failed; policies covered both ways: 14`.
  - `python3 data/docs/tools/verify_corpus.py` (not edited): exit 0, `OK: 150 docs, all checks passed`; db_links tickets_linked 50, tickets_whose_db_row_links_the_incident 10, postmortems_linked 20.
  - Exit-criteria queries (superuser): deployer not employed on `started_at::date` 0; `acknowledged_at > resolved_at` 0; `acknowledged_at < detected_at` 0; cost rows before the service's `launched_on` 0 (all services); deploys and incidents before launch 0.
- **Unsure / for the reviewer:**
  1. The reviewer measured 302 churned customers; my query gives 301 (`count(*) FILTER (WHERE churned_at IS NOT NULL)`) on customers that are byte-identical to round 1. 15.1% either way; README quotes 301.
  2. cost_id 3185-3187 shifted (same rows, new order). No corpus or golden file references cost_ids today, but T-004 authors should not have pinned them from the round-1 data.
  3. DEP-05610 is now run by persona EMP-2001 (sre_01), so "deploys I ran" for that persona gains 1 staging row.
  4. Manager decision 3 says load.sh regenerates seed.sql; load.sh still exits with a message if seed.sql is missing. Not changed (out of review scope); flagging.

