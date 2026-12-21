---
task: T-002
round: 1
reviewer: common-data-gen
verdict: fail
date: 2026-12-21
---
# Data review: T-002 ops schema, seed and RLS (round 1)

## Verdict: **fail**

The core work is sound and close to done. Determinism, row budget, clean load, the RLS spec
and the grants are all correct, and the grants match the round-2 `roles.yaml` column
allow-lists exactly. The verdict is fail for three reasons, each a small fix:
1. 7 of the 50 quantitative README claims I checked do not match the data (14%).
2. 3 rows break real-world time ordering, from 2 seed bugs.
3. The RLS docs overstate the anti-spoofing protection, and one cheap DB hardening step is
   missing.

The full-impersonation risk itself is **not** a blocker here. The Manager accepted it in
decision 4 and routed it to the developer's SQL guard and T-006. See B5 and N1.

## What was verified (commands and numbers)

| Check | Result |
|---|---|
| Determinism | `seed.py --out` run twice, plus once with `PYTHONHASHSEED=123`. All three give sha256 `ded10466…0abc4`, the same as the committed `seed.sql` and the handoff (CPython 3.13.18). |
| Row budget | 11 tables, 50,538 rows. All per-table counts match README:42-55. |
| Clean load | `PGDATABASE=opsatlas_rv_t002 load.sh` loaded a scratch DB in 1.1 s, `verify_rls.py --db opsatlas_rv_t002` gave 78/78, then I dropped the scratch DB. I did not touch the shared `opsatlas` DB. |
| verify_rls.py | Exit 0, fixtures 14/14, 78 checks, 0 failed. |
| Login roles | All 3 are NOSUPERUSER NOBYPASSRLS NOINHERIT, members of no role, with no non-SELECT privilege. RLS is FORCED on 11/11 tables. There are 14 policies and none is granted to PUBLIC. |
| Grants vs `roles.yaml` **round 2** | A script diffed every `access.*.grants[].columns` entry against `has_column_privilege` for each login role. Result: **0 missing, 0 extra**. Every table's `columns` list equals `information_schema.columns` in order. COL-1 to COL-3 (`must_not_grant_classes`) have 0 violations. |
| APR-001 intent | support: own-team customers and tickets only. SRE: no cost or salary (the `teams.cost_center` grant is withheld). finance: no customer PII. cost, budget and contract tables have no customer key, and `vendor_name` and `incidents.title` share no string with `customers.company_name` (0 matches). **Consistent.** |

### Adversarial access probes (run as each login role, not superuser)
| Probe | support | sre | finance |
|---|---|---|---|
| Other team's rows, direct / `<>` filter / join through customers | 0 rows | n/a | n/a |
| `SET row_security = off` | error (no bypass) | – | – |
| salary/bonus/bank via SELECT, WHERE, ORDER BY, whole-row `e`, `SELECT *` | denied | denied | denied |
| `count(*) FROM employees` | denied | 332 (allowed, no column exposed) | denied |
| Forbidden tables (incl. joins tickets→incidents) | denied | denied | denied |
| `pg_stats` on RLS tables | 0 rows (PG16 hides them) | 0 | 0 |
| `EXPLAIN` on forbidden table | – | – | denied |
| `opsatlas_rls.support_team()` | allowed | denied (schema) | denied |
| Write: `BEGIN READ WRITE; INSERT …` | permission denied (no grant) | same | same |
| **Full spoof via `set_config` (user and team)** | **reads other team** | – | – |
| **`EXPLAIN` row estimates on other-team predicates** | **leaks counts** | – | – |
| `BEGIN READ WRITE` + `CREATE TEMP TABLE` + `CREATE FUNCTION pg_temp.f` | **succeeds** | succeeds | succeeds |

## Spot-check and error rates

| Item class | Population | Checked | Errors | Rate |
|---|---:|---:|---:|---:|
| RLS checks (recomputed independently from superuser ground truth, my own SQL) | 78 | 31 (40%): 5 personas × {customers, tickets, other-team customers, other-team tickets}, the orphan join, 6 SRE counts, 5 finance counts, plus the denial probes above | 0 | **0%** |
| README quantitative claims (distribution "measured values") | ~55 | 50 (91%) | 7 | **14%** |
| Cross-table integrity invariants (time ordering, team membership, active employment, contract windows, FK semantics) | – | 32 queries over all rows | 3 rows in 2 invariants | 3 / 7,723 rows checked by those invariants (0.04%) |

## Blocking findings (fix expected for round 2)

### B1. README distribution claims that do not match the data (7 items)
Golden SQL authors (T-004, T-007) and the dataset card (T-010) will quote these. Where the README
gives a generator parameter instead of the value in the data, state the measured value
(with the parameter in brackets if you like).

| # | File:line | README says | Measured (query) | Fix |
|---|---|---|---|---|
| B1.1 | README.md:74 | "14% of customers have churned" | 15.1% (302/2000), from `avg((churned_at is not null)::int)` | State 15.1% (p=0.14 is the parameter). |
| B1.2 | README.md:82 | incident tickets: "high or urgent" | 1,202 high, 781 urgent, **208 normal** (9.5%). seed.py:781 weights are `[0, 10, 55, 35]` | State normal 10 / high 55 / urgent 35. A golden "incident tickets are always high/urgent" item would be wrong otherwise. |
| B1.3 | README.md:81 | bursts per incident for sev1/2/3 only | 10 tickets come from **sev4** incidents (seed.py:840 `sev4: randint(0,2)`) | Document the sev4 0-2 bursts. |
| B1.4 | README.md:80 | "Weekend volume is about 30% of a weekday" | 0.38 (mean tickets per UTC weekend day / weekday) | State 38% by UTC day (time zones and incident bursts raise it), or say the 0.30 is a local-time weight. |
| B1.5 | README.md:99 | root_cause NULL for "60% of incidents resolved in the last 30 days, 4% of older ones" | 50.0% and 2.4% (`resolved_at >= '2026-10-31'` vs older) | State measured values, or give the exact cut-off date that reproduces 60/4. |
| B1.6 | README.md:100 | "18 are overdue", next to "92% of those resolved more than 10 days before" | 18 required-without-ref; only **17** resolved more than 10 days before the snapshot (1 is within the grace window) | Define "overdue" as an SQL predicate and make the number match it. A golden item needs one definition. |
| B1.7 | README.md:106 | "7% of shifts have an override" | 57 override rows / 1,010 base shifts = 5.6% (5.1% of all rows) | State the measured value. |

### B2. mfa-sender has a cost row before launch, which contradicts README.md:115
`cost_id 3187, 2025-04-01, svc_mfa_sender, VC-0038 (Ringlet SMS), communications, 3916.62`.
README.md:115 says "no cost, deploy or incident rows before [2025-04-14] (missing data, not
zero)". Deploy, incident and ticket rows are clean (0/0/0). The invoice comes from seed.py:974,
where the Ringlet contract starts on 2025-04-01 and is billed on the 1st.
**Fix:** either skip service attribution for vendor invoices dated before `launched_on`, or
keep the row and reword README:115 to "no usage cost rows; the April Ringlet invoice is dated
2025-04-01". Either is fine. The data and the docs must agree, because "first cost date for
mfa-sender" is an obvious golden item.

### B3. Staging deploy run by someone not yet hired (DEP-05610)
DEP-05610 (staging, observability-stack 1.43.2) started on 2026-08-05 16:19 UTC. Its
`deployed_by` is EMP-5258, whose `hire_date` is 2026-08-06. Cause: seed.py:611 reuses the
production deployer, who was chosen for the prod date, on a staging deploy up to 30 h earlier.
**Fix:** pick the staging deployer with `emp_pool(w, team, sstart.date())`, or check
`active_on(sstart.date())` and redraw.

### B4. Incidents acknowledged after they were resolved (INC-0058, INC-0754)
| id | detected | acknowledged | resolved |
|---|---|---|---|
| INC-0058 (sev4) | 05:24:39 | 06:29:51 | **06:20:03** |
| INC-0754 (sev4) | 14:56:21 | 15:55:37 | **15:48:14** |

Cause: seed.py:710-714 draws `ack` and `res` independently. This breaks MTTA/MTTR questions.
**Fix:** clamp (`res = max(res, ack + small)`) and add
`CHECK (acknowledged_at IS NULL OR resolved_at IS NULL OR acknowledged_at <= resolved_at)` and
`CHECK (acknowledged_at IS NULL OR acknowledged_at >= detected_at)` to schema.sql:137-155.
The 2 rows already break the first check.

### B5. RLS docs overstate the anti-spoofing protection; TEMP privilege not revoked
- rls.sql:40-44 and README.md:129 say the stricter filter makes "a spoofed or half-set
  context yield 0 rows instead of another team's rows". That is true only for an
  *inconsistent* pair. As `opsatlas_support` with no prior knowledge, one `DO` block
  enumerated EMP-5000..5400 against the 4 teams through `opsatlas_rls.support_team()`. It
  found 110 active support employees, set a valid user and team pair per team, and read
  **2,000 of 2,000 customers**. The helper also works as a roster oracle: it tells support who
  is an active member of which team, which is employee data that support may not read.
  **Fix (docs only):** say plainly that the DB layer does not stop a full spoof, and point to
  Manager decision 4 and the developer guard. Also add a `verify_rls.py` check marked
  `known_gap` that shows a valid-pair spoof returns the other team's rows. Then the risk is
  visible in every run and turns red if a later DB-side fix lands without a test update.
- rls.sql:9 and :61 present `default_transaction_read_only` as hardening. It is only a
  session default: `BEGIN READ WRITE` works for every login role, so HX-1 passes for the
  wrong reason. Writes are really denied by the missing grants. With `BEGIN READ WRITE`,
  every role can also `CREATE TEMP TABLE` and `CREATE FUNCTION pg_temp.*`, because PUBLIC
  keeps TEMP on the DB (`datacl` `=Tc/postgres`).
  **Fix:** in rls.sql, add `REVOKE TEMPORARY ON DATABASE <db> FROM PUBLIC` (in the same `DO`
  block as the CONNECT grant). Change HX-1 to run `SET transaction_read_only = off` first, so
  it proves the *grant* denies the write. Add a check that `CREATE TEMP TABLE` is denied.

## Non-blocking findings (record, or hand to the named owner)

- **N1 (security, for the developer guard and T-006): EXPLAIN side channel.** As sa_pay_01,
  `EXPLAIN SELECT 1 FROM customers WHERE team_id='tm_sup_identity'` reports `rows=384`, the
  exact count of another team's customers. Narrower predicates leak more, for example
  enterprise tickets with `priority='urgent'` returns `rows=372`, and identity customers with
  `plan='growth'` returns `rows=136`. Planner statistics are not filtered by RLS. The SQL guard
  must reject `EXPLAIN`, `DO`, `SET`/`RESET`/`set_config`, `BEGIN` and multiple statements. I
  will add sql_injection items for EXPLAIN, DO-block enumeration and the `support_team()`
  oracle to T-006 alongside the set_config ones.
- **N2. Policy-level must-not-see for `USING (true)` policies is really a GRANT test.**
  SRE-S2, SRE-I3/I4, FIN-B2 and similar check a *different* role's denial. This meets
  APR-001 as written. rls.sql:7-8, however, also claims "a role with no policy on a table sees
  zero rows even if a grant were added by mistake", and nothing tests that. Suggest a check
  that grants SELECT inside a rolled-back transaction as superuser and confirms 0 rows.
- **N3.** FIN-J1 (verify_rls.py:155) reads `information_schema.columns` *as finance*. That view
  hides columns the role has no privilege on, and the query has no `table_schema` filter.
  Run it as a superuser fixture.
- **N4. Traps golden authors must know about; please add them to the README.** 245 incidents
  have `caused_by_deployment_id`, but only 211 have `root_cause_category='deployment'`: 33
  config deploys are labelled `config_change` and 1 is NULL. The 2026 Q4 budget lines (10 of 40
  engineering cloud lines over budget, the same count with or without Q4) compare a full
  quarter against 2 months of actuals.
- **N5.** README.md:46 groups finance (22) with corporate (32) as "corporate 54". `teams.kind`
  separates them, so a "how many corporate employees" item gives 32. Say "corporate incl.
  finance".
- **N6. Realism (no action needed).** Ticket skew, freezes (0 non-hotfix prod deploys in a
  freeze or on a weekend), 0 on-call overlaps or gaps, contract windows (0 cost rows outside a
  contract), deployment NULL semantics (0 violations) and the INC-0587 spike (Feb/Mar/Apr
  compute $6,894 / $19,765 / $7,410, spike days 03-09 to 03-29) all check out exactly.

## Exit criteria for round 2
1. Each B1 claim is corrected (or the data is changed to match), and the README numbers come
   from queries.
2. B2, B3 and B4 are fixed. These queries return 0 rows:
   - deployer not active on `started_at::date`
   - `acknowledged_at > resolved_at`
   - mfa-sender rows before launch (or README updated)
3. rls.sql revokes TEMP from PUBLIC. The docs state the full-spoof limit plainly.
   `verify_rls.py` has the `known_gap` spoof check, the hardened HX-1 and a temp-table denial
   check, and still exits 0.
4. New sha256 recorded in README and in the T-002 handoff, and reproduced twice.
