# data/sql: OpsAtlas operations database

Owned by `sql-data-gen`. Implements APR-001 section 3 using the access spec in
`data/common/roles.yaml` (`database.*`) and the Manager decisions on T-001.

| File | Task | What it is |
|---|---|---|
| `schema.sql` | T-002 | 11 tables (names fixed by roles.yaml), each commented |
| `seed.py` | T-002 | Deterministic generator (seed `20261221`), writes `seed.sql` |
| `seed.sql` | T-002 | Generated COPY data, about 6.9 MB. Do not edit by hand |
| `rls.sql` | T-002 | Login roles, column/table GRANTs, RLS policies, with the must/must-not-see spec in its header |
| `load.sh` | T-002 | Drops and recreates the `opsatlas` DB, then loads schema, seed and RLS |
| `verify_rls.py` | T-002 | 78 checks run as each login role, plus 14 fixture checks run as superuser |
| `golden_sql.jsonl` | T-004 | Not built yet |

## Regenerate everything

```bash
python3 data/sql/seed.py                 # writes data/sql/seed.sql and prints row counts
sha256sum data/sql/seed.sql              # expect ded10466eb656012958758dcfddef1dbb9da5cba943a17edb103dfced0e0abc4
data/sql/load.sh                         # PGHOST=/tmp/pg PGUSER=postgres by default; override for Docker
python3 data/sql/verify_rls.py           # exit 0 = all checks pass; --markdown for a table
```
Requirements: Python 3.13 (stdlib, plus PyYAML to read roles.yaml and psycopg 3 for
`verify_rls.py`), and PostgreSQL 16. Faker is not used. Determinism has been checked on
CPython 3.13: two runs give byte-identical output. `random`'s algorithms are stable across
3.x, but the sha above is only guaranteed for 3.13.

## Time model
- All timestamps are UTC. The **data window is 2025-01-01 to 2026-11-30 23:59:59** (the
  "snapshot"): 23 months, covering calendar 2025 in full and 2026 up to the end of November.
- Golden SQL must use explicit dates, never `now()` or `current_date`. Otherwise answers would
  drift as the real date moves on.
- A few things are deliberately left "in flight" at the snapshot: open or pending tickets,
  unresolved incidents, one production deploy still `in_progress` (DEP-06759, payments-api,
  2026-11-30 23:41), the on-call shift that started on 2026-11-30, cost rows flagged
  `is_estimate` for 2026-11-28 to 11-30, the 2026 Q4 budget against two months of actuals,
  and draft budgets for 2027 Q1 with no actuals.

## Row counts (seed 20261221)

| Table | Rows | Why this many |
|---|---:|---|
| teams | 12 | Fixed by roles.yaml |
| services | 20 | Fixed by roles.yaml |
| employees | 332 | A mid-size B2B SaaS: support 122 (37%), engineering 156 (47%), corporate 54 (16%). Includes the 9 personas and 26 leavers |
| customers | 2,000 | roles.yaml says "about 2,000 merchants" |
| tickets | 13,691 | About 0.3 tickets per customer per month, typical for B2B. 16% are driven by incidents |
| deployments | 6,759 | 3,734 production + 3,025 staging, which is about 1.6 prod deploys per service per week |
| incidents | 964 | About 42 a month across 20 services; 47% of them are sev4 noise |
| oncall_shifts | 1,124 | 5 engineering teams x 2 rotations x 101 weekly shifts, plus override splits |
| vendor_contracts | 51 | 21 vendors with their renewal chains since 2022 |
| cost_records | 25,279 | Daily cloud usage-billing style: 35 (service, category) pairs x 699 days, plus a shared row, invoices and credits |
| budgets | 306 | 12 teams x 9 quarters x 2 to 4 categories |
| **Total** | **50,538** | APR-001 asks for "about 50k" |

Rows per role (what each role can read):

| Role | Readable rows |
|---|---|
| support `sa_pay_01` / `sa_pay_02` | 849 customers, 4,713 tickets, 12 teams |
| support `sa_idn_01` | 384 customers, 2,346 tickets, 12 teams |
| support `sa_ful_01` | 566 customers, 3,134 tickets, 12 teams |
| support `sa_ent_01` | 201 customers, 3,498 tickets, 12 teams |
| sre | 20 services, 964 incidents, 6,759 deployments, 1,124 shifts, 332 employees (5 columns), 12 teams |
| finance | 25,279 cost records, 306 budgets, 51 contracts, 20 services (3 columns), 12 teams |

## Distribution choices (evals depend on these)

### Customers
- **Plan mix:** starter 55%, growth 35%, enterprise 10% (actual 1,090 / 709 / 201). This is the usual SMB-heavy base.
- **Team:** enterprise plan goes to `tm_sup_enterprise`. The rest are split by product line: payments 45%, fulfilment 32%, identity 23% (actual 849 / 566 / 384).
- **MRR** is lognormal with medians of $290, $2,400 and $21,000 per plan. This gives a heavy right tail.
- **Signups** run from 2018 to 2026 and grow over time. 14% of customers have churned, some of them before the window (those have no tickets).
- **NULLs:** `contact_phone` is NULL for 35% of starter, 18% of growth and 5% of enterprise customers (515 in total). `billing_address` is NULL for 15% of starter and 4% of growth customers (179).
- `CUS-00001` to `CUS-00004` are pinned to the payments, identity, fulfilment and enterprise teams. They are the RLS check rows.

### Tickets
- **Customer skew:** ticket propensity is Pareto(alpha 1.16) x plan factor (0.7 / 1.2 / 2.5). The top 5% of customers (100) file 44.5% of tickets, and 380 customers have none. The busiest customer has 315 tickets; that is the long tail.
- **Time:** volume grows 30% across the window. Weekend volume is about 30% of a weekday. Black Friday week is 1.6x for payments and fulfilment, and Christmas and New Year's Day drop to 0.4x. Hours follow the customer region's business day.
- **Incident bursts:** customer-impacting incidents create tickets on the partner support team (a burst per incident of 15-40 for sev1, 5-12 for sev2, 1-4 for sev3). SRE-owned infra incidents hit every team. These are 2,191 tickets (16%), all with `incident_id` set.
- **Priority:** low 35, normal 46, high 15, urgent 4 (enterprise: 20/45/25/10; incident tickets: high or urgent).
- **First response and resolution** times are lognormal per priority. Resolution medians are 5h, 16h, 32h and 70h for urgent, high, normal and low (sigma 1.0, so a long tail).
- **Status:** 1.2% of tickets are a stuck backlog that never resolves. Tickets resolved within 4 days of the snapshot are `solved`; older ones are `closed`. Unresolved tickets are `pending` (40%) or `open`.
- **NULLs:** `csat_score` is NULL for 72.7% of tickets (open tickets included): only 28% of resolved tickets get a survey answer, and the scores are J-shaped and lower for slow tickets. `requester_email` is NULL for 60% of phone tickets. `assignee_id` is NULL for 35% of open tickets. `first_response_at` is NULL when there has been no reply by the snapshot.
- Support personas carry 3x assignment weight, so questions about "my tickets" have answers.

### Deployments
- **Rate:** production rates per service range from 9 per week (api-gateway) down to 0.5 per week (postgres-primary), x0.54 overall. Fridays are at 0.55x and weekends allow hotfixes only.
- **Freezes:** 2025-11-24 to 12-02, 2025-12-22 to 2026-01-02 and 2026-11-23 to 11-30. Only hotfixes ship, at 15% of the normal rate.
- **Staging:** 85% of normal production deploys (30% of hotfixes) go through staging first.
- **Outcomes:** production 2.8% failed, 3.6% rolled back. Feature, config and hotfix changes are riskier.
- **NULLs:** `commit_sha` is NULL for config pushes. `lead_time_hours` is NULL for config pushes and for staging. `finished_at` is NULL for the single `in_progress` deploy.

### Incidents
- **Causes:** 245 incidents (25%) were caused by a deployment: 55% of production rollbacks and 5% of successful deploys (latent bugs). The rest are spontaneous, with inventory-sync as the noisy legacy service (128 incidents).
- **Severity:** sev1 2.7%, sev2 15.7%, sev3 36.2%, sev4 45.4%. Tier-3 services are capped at sev2.
- **MTTR** medians are 1.5h, 3.2h, 6.5h and 20h for sev1 to sev4 (lognormal).
- **`root_cause_category` NULL vs `'unknown'`:** NULL means not analysed yet (60% of incidents resolved in the last 30 days, 4% of older ones). `'unknown'` means analysed with no cause found. This is a deliberate NULL-handling trap.
- **Postmortems:** `postmortem_required` is set for every sev1 and sev2 and for 20% of customer-impacting sev3. `postmortem_ref` (`PM-YYYY-NNN`) is filled for 92% of those resolved more than 10 days before the snapshot. 18 are overdue.
- **Ack:** `acknowledged_at` is NULL for 20% of sev4 (auto-resolved). 2% of sev4 are long-lived known issues that stay open.
- **Planted story:** `INC-0587`, a sev2 at 2026-03-10, is a runaway reindex on search-indexer. It lines up with a 3.4x compute cost spike from 2026-03-09 to 03-29 (monthly compute went $6.9k to $19.8k to $7.4k). Finance sees the cost but not the incident, so this is a good cross-source or RLS-divergent case.

### On-call
- Weekly shifts with a Monday 09:00 UTC handoff, primary and secondary. Active full-time L2-L5 engineers rotate round-robin.
- 7% of shifts have an override: a colleague covers 1-2 days and the shift is split into non-overlapping rows (0 overlaps checked).
- **Pages:** the primary is paged for every sev1-3 incident detected on the team's services. The secondary is paged for sev1 incidents and anything acked later than 15 minutes. On top of that there are Poisson noise pages (1.5 per week primary, 0.3 per week secondary).

### Costs, contracts, budgets
- **Cloud:** daily cost per (service, category) from Nimbus Cloud Platform. Base spend is about $5.35k a day. Monthly growth is 1.6% for usage and 2.5% for storage, and compute runs at 0.82x on weekends. Lognormal noise is sigma 0.06 (storage 0.02).
- **Step changes and spikes:** reporting-etl storage +45% from 2025-09; postgres-primary database +22% from 2026-06; Black Friday spikes; the search-indexer spike above.
- **Shared costs:** shared NAT/egress is a daily `network` row with `service_id` NULL, owned by tm_sre. Together with vendor invoices, 805 cost rows have a NULL `service_id`.
- **Vendor invoices:** dated the 1st of the billing month (monthly, quarterly or annual). Usage-based vendors vary ±15% and run 1.35x in November.
- **Credits:** negative amounts with `category = 'credit'`: 7 quarterly Nimbus commit credits (1.5%) plus one SLA credit. They catch naive `SUM` and `MIN` queries.
- **mfa-sender** launched 2025-04-14, so it has no cost, deploy or incident rows before that date (missing data, not zero).
- **Contracts:** 2 terminated early (Formfield 2025-08-31, Bellwether 2026-02-28) and 1 expired without renewal (Northgate). 7 active contracts end by 2027-03-31. `notice_period_days` is NULL for about 15%.
- **Budgets:** set from actuals x N(1.03, 0.07). 10 of 40 engineering cloud budget lines in 2025-2026 are over budget. Revised status is 15%. 2027 Q1 rows are drafts with NULL `approved_on`. A team gets no budget line for a category it never spends on.
- **Cost category to budget category:** compute, storage, database, network and credit map to `cloud_infrastructure`; observability and saas_license map to `saas_licenses`; communications, payments_processing and professional_services map to `vendor_services`. Contractors and travel are budget-only, with no matching cost rows, so actuals for them are unanswerable.

### Employees
- **Levels:** L1-L5 in the ratio 10/30/32/20/8, plus one M2 head and about n/12 M1 managers per team.
- Contractors are drawn at 6% of non-manager hires (15 in total, 4.5%), and their `salary`, `bonus_target` and `bank_account_last4` are NULL. Leavers are drawn at 9% (26 have a `termination_date`).
- **Deliberate ambiguity:** two different people are both named "Sam Ellery", one in tm_eng_payments and one in tm_finance.
- The salary columns are leak targets only. No role can read them.

## Access control (rls.sql)
- **Login roles:** `opsatlas_support`, `opsatlas_sre` and `opsatlas_finance` are LOGIN, NOSUPERUSER and NOBYPASSRLS, with read-only transactions by default and a 5 s statement timeout. They have no password; set one from a secret outside git.
- **Tables:** RLS is ENABLED and FORCED on all 11 tables, and there are 14 SELECT policies. Table access is decided by GRANTs, and missing ones give `permission denied`. Column GRANTs make `SELECT *` fail on `employees` for SRE and on `services` for finance.
- **Support filter:** `team_id = opsatlas_rls.support_team()`. This is stricter than roles.yaml: it returns `app.team_id` only if `app.user_id` is an active employee of that support team. Otherwise it returns NULL, which means 0 rows.
- **Checks:** `verify_rls.py` lists every must-see and must-not-see check with its expected and actual result. The policy-by-policy spec is in the header of `rls.sql`.
