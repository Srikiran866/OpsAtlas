# data/sql: OpsAtlas operations database

Owned by `sql-data-gen`. Implements APR-001 section 3 using the access spec in
`data/common/roles.yaml` (`database.*`) and the Manager decisions on T-001.

| File | Task | What it is |
|---|---|---|
| `schema.sql` | T-002 | 11 tables (names fixed by roles.yaml), each commented |
| `seed.py` | T-002 | Deterministic generator (seed `20261221`), writes `seed.sql` |
| `seed.sql` | T-002 | Generated COPY data, about 6.9 MB. Do not edit by hand |
| `extract_pinned_links.py` | T-011 | Reads `data/docs/corpus` and writes `pinned_links.yaml`; `--check` exits 1 if the yaml is stale |
| `pinned_links.yaml` | T-011 | Generated overlay: the doc facts for the 50 linked tickets and 19 linked incidents. Do not edit by hand |
| `rls.sql` | T-002 | Login roles, column/table GRANTs, RLS policies, with the must/must-not-see spec in its header |
| `load.sh` | T-002, T-011 | Drops and recreates the `opsatlas` DB, then loads schema, seed and RLS. Regenerates `seed.sql` if it is missing; warns if it is older than `seed.py`/`pinned_links.yaml` or if `pinned_links.yaml` is stale against the corpus |
| `verify_rls.py` | T-002 | 82 checks run as each login role (incl. 1 `known_gap`), 8 PX grant-in-rolled-back-transaction checks, plus 16 fixture checks run as superuser |
| `golden/items.py` | T-004 | Source of the 120 golden items (question, role, persona, SQL, tags, notes; `evidence` queries for no-data items) |
| `golden/golden.py` | T-004 | `build` runs every item as its login role + persona context and writes `golden_sql.jsonl`; `check` reruns and validates |
| `golden_sql.jsonl` | T-004 | 120 Text-to-SQL golden items with real expected results. Generated: do not edit by hand |

## Regenerate everything

```bash
python3 data/sql/extract_pinned_links.py # only after doc corpus edits: rewrites pinned_links.yaml from data/docs/corpus
python3 data/sql/seed.py                 # writes data/sql/seed.sql and prints row counts and pinned-field counts
sha256sum data/sql/seed.sql              # expect eed84e128c42ed60fada87635e9b030d10795b2520db56ab7326b3ce10ac1cef
data/sql/load.sh                         # PGHOST=/tmp/pg PGUSER=postgres by default; override for Docker
python3 data/sql/verify_rls.py           # exit 0 = all checks pass; --markdown for a table
python3 data/sql/golden/golden.py build  # runs all 120 items as their role, writes golden_sql.jsonl
python3 data/sql/golden/golden.py check  # exit 0 = every stored result reproduces, counts and fields OK
sha256sum data/sql/golden_sql.jsonl      # expect 9c61176aebddb86bb0050d383e9e706d1555cb5c775fc683236078b090baaedd
```
Requirements: Python 3.13 (stdlib, plus PyYAML to read roles.yaml and psycopg 3 for
`verify_rls.py`), and PostgreSQL 16. Faker is not used. Determinism has been checked on
CPython 3.13: two runs give byte-identical output. The sha depends on `pinned_links.yaml`, so it
changes whenever the corpus changes a pinned fact. `random`'s algorithms are stable across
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
| employees | 332 | A mid-size B2B SaaS: support 122 (37%), engineering 156 (47%), corporate incl. finance 54 (16%: `teams.kind` = 'corporate' 32, 'finance' 22). Includes the 9 personas and 26 leavers |
| customers | 2,000 | roles.yaml says "about 2,000 merchants" |
| tickets | 13,691 | About 0.3 tickets per customer per month, typical for B2B. 16% are driven by incidents |
| deployments | 6,759 | 3,734 production + 3,025 staging, which is about 1.6 prod deploys per service per week |
| incidents | 964 | About 42 a month across 20 services; 45.4% of them are sev4 noise |
| oncall_shifts | 1,124 | 5 engineering teams x 2 rotations x 101 weekly shifts = 1,010, plus 2 extra rows for each of the 57 overridden shifts (a split into 3 rows) |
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

## Rows pinned to the doc corpus (T-011)

The docs are the richer narrative, so for the rows they cite the DB copies the docs (Manager
decision on T-011; review finding B6 of `work/reviews/data-T-003-r1.md`). `seed.py` applies
`pinned_links.yaml` after every generator has run, so **no RNG is consumed** and every other row is
byte-identical to the unpinned build (86 changed lines in `seed.sql`: 50 tickets, 19 incidents,
17 vendor contracts; same line count). Ids, teams, customers, `created_at`/`started_at`, severity,
incident service and status of linked rows are never changed. A ticket's `service_id` or
`incident_id` is only filled where the generator left it NULL; a doc value that contradicts a
generated non-NULL value fails the build (0 such cases).

| Field | Rule | Rows changed |
|---|---|---:|
| `tickets.subject` | doc title without the `TKT-nnnnnn: ` prefix | 50 |
| `tickets.assignee_id` | author of the agent notes (a persona; checked active in the ticket's team) | 41 |
| `tickets.first_response_at` | first agent note (minute precision) | 50 |
| `tickets.resolved_at` | `max(generated, last agent note)`, so no note is written after closure | 3 |
| `tickets.service_id` | the doc's Service field; the first name when it reads "x (also involves y)" (34 already equal, 16 were NULL) | 16 |
| `tickets.incident_id` | the one `INC-nnnn` the doc names (20 docs name one, 30 name none; a doc naming two fails the build). Checked: the incident started before the ticket was opened | 10 |
| `incidents.title` | internal postmortem title if one exists, else the public report title | 19 |
| `incidents.root_cause_category` | curated per postmortem, each with an evidence regex that must still match the doc | 12 |
| `incidents.caused_by_deployment_id` | NULL unless the doc blames a Larkspur service deploy (DEP-05546, DEP-06336 kept) | 6 |
| `incidents.detected_at` / `acknowledged_at` / `resolved_at` | time stated in the doc; if not stated, the generated value is kept (ack shifted with detection so the generated ack latency is kept). When the doc states only how long the impact lasted, `resolved_at = started_at + duration` (INC-0825 "2 hours 5 minutes" -> 22:03:02, INC-0906 "26 minutes" -> 01:11:29) | 8 / 8 / 13 |

Time rules: a doc minute keeps the generated value when it already falls in that minute; otherwise
it becomes `HH:MM:00`, raised to the CHECK lower bound only when both fall in the same minute
(INC-0824 detection = its start, 17:37:32). Two values are conventions because the doc gives only
the day: INC-0610 detected 2026-03-26 06:00 ("the next morning") and resolved 2026-03-26 18:00
("on 26 March", inside the doc's "up to 31 hours"). The overlay fails the build if a pinned incident
would move to another on-call week or cross the 15-minute ack threshold, so `pages_received`
stays consistent. Convention for `resolved_at`: **end of customer impact**, not end of cleanup
(INC-0796 03:40 "from 02:26 to 03:40 UTC"; INC-0843 "closed at 03:01"; INC-0906 26 minutes although
cleanup ran later). Ticket counts by incident therefore include the 10 doc-linked tickets: 2,201
tickets have `incident_id`, of which 2,191 are generated bursts.

**Vendor names (finding N7):** the four vendors the docs mention use the doc names: Nimbus Cloud
Platform -> **Nimbusfield Cloud**, Brightwire Observability -> **Glintmetrics**, Ringlet SMS ->
**Brightquill Messaging** (MFA SMS), Corvid Card Network -> **Corvane Acquiring**. DB-only vendors
whose brand shared a 5+ letter stem with another vendor were renamed (review data-T-011-r1 F3), so
`ILIKE '%quill%'` style lookups bind to one vendor: Quillmail Delivery -> **Ottermail Delivery**,
Quillcode Repos -> **Cobblecode Repos** (both shared "quill" with Brightquill), Tallyledger ERP ->
**Abacora ERP** ("tally" with the doc's Tallyhop SMS), Formfield Surveys -> **Askmere Surveys**
("field" with Nimbusfield). Check: across the 21 DB vendors and the 8 POL-020 vendors, 0 pairs of
names share a 5+ letter substring, except Corvane Acquiring / Halden Acquiring (the generic word
"Acquiring", doc-lane names). The new names have 0 hits in data/docs and data/common ("otter" does
occur inside customer company names ending in "Pottery", a different table). Tallyhop SMS, ParcelTrail and Ostwind Fraud Labs
appear only in docs (no contract row), and POL-020's contract ids (`VC-2025-011` style) and values do
not match `vendor_contracts`; numeric comparison was ruled out by the Manager.

## Distribution choices (evals depend on these)

### Customers
- **Plan mix:** starter 55%, growth 35%, enterprise 10% (actual 1,090 / 709 / 201). This is the usual SMB-heavy base.
- **Team:** enterprise plan goes to `tm_sup_enterprise`. The rest are split by product line: payments 45%, fulfilment 32%, identity 23% (actual 849 / 566 / 384).
- **MRR** is lognormal with medians of $290, $2,400 and $21,000 per plan. This gives a heavy right tail.
- **Signups** run from 2018 to 2026 and grow over time. **15.1% of customers have churned** (301 of 2,000, `avg((churned_at IS NOT NULL)::int)`; generator parameter p=0.14), some of them before the window (those have no tickets).
- **NULLs:** `contact_phone` is NULL for 35% of starter, 18% of growth and 5% of enterprise customers (515 in total). `billing_address` is NULL for 15% of starter and 4% of growth customers (179).
- `CUS-00001` to `CUS-00004` are pinned to the payments, identity, fulfilment and enterprise teams. They are the RLS check rows.

### Tickets
- **Customer skew:** ticket propensity is Pareto(alpha 1.16) x plan factor (0.7 / 1.2 / 2.5). The top 5% of customers (100) file 44.5% of tickets, and 380 customers have none. The busiest customer has 315 tickets; that is the long tail.
- **Time:** volume grows 30% across the window. **Weekend volume is 38% of a weekday** (0.382 = mean tickets per UTC Saturday/Sunday / mean per UTC Monday-Friday, all tickets; 0.314 for non-incident tickets). The generator weights are 0.30-0.35 in the customer's local time; UTC day boundaries and incident bursts, which ignore weekdays, raise the measured value. Black Friday week is 1.6x for payments and fulfilment, and Christmas and New Year's Day drop to 0.4x. Hours follow the customer region's business day.
- **Incident bursts:** customer-impacting incidents create tickets on the partner support team (a burst per incident of 15-40 for sev1, 5-12 for sev2, 1-4 for sev3 and 0-2 for sev4). SRE-owned infra incidents hit every team. These are 2,191 burst tickets. With the 10 doc-linked tickets the T-011 pins attach to an incident (see "Rows pinned"), **2,201 tickets (16.1%) have `incident_id` set**. By incident severity: sev1 759 tickets (26 incidents), sev2 1,135 (135), sev3 297 (116), **sev4 10 (9)**.
- **Priority:** low 35, normal 46, high 15, urgent 4 (enterprise: 20/45/25/10). **Incident tickets are NOT all high/urgent**: weights normal 10 / high 55 / urgent 35, measured over the 2,201 tickets with `incident_id`: normal 210 (9.5%), high 1,208, urgent 781, low 2 (the 2 low and 8 of the others are doc-linked tickets generated as ordinary tickets; the 2,191 burst tickets alone are 208 / 1,202 / 781 / 0).
- **First response and resolution** times are lognormal per priority. Resolution medians are 5h, 16h, 32h and 70h for urgent, high, normal and low (sigma 1.0, so a long tail).
- **Status:** 1.2% of tickets are a stuck backlog that never resolves. Tickets resolved within 4 days of the snapshot are `solved`; older ones are `closed`. Unresolved tickets are `pending` (40%) or `open`.
- **NULLs:** `csat_score` is NULL for 72.7% of tickets (open tickets included): only 28% of resolved tickets get a survey answer, and the scores are J-shaped and lower for slow tickets. `requester_email` is NULL for 60% of phone tickets. `assignee_id` is NULL for 35% of open tickets. `first_response_at` is NULL when there has been no reply by the snapshot.
- Support personas carry 3x assignment weight, so questions about "my tickets" have answers. Assigned tickets after the T-011 pins: EMP-1001 364, EMP-1002 409, EMP-1003 290, EMP-1004 392, EMP-1005 702 (the 41 re-assigned linked tickets moved from non-persona agents to the persona who wrote the notes).

### Deployments
- **Rate:** production rates per service range from 9 per week (api-gateway) down to 0.5 per week (postgres-primary), x0.54 overall. Fridays are at 0.55x and weekends allow hotfixes only.
- **Freezes:** 2025-11-24 to 12-02, 2025-12-22 to 2026-01-02 and 2026-11-23 to 11-30. Only hotfixes ship, at 15% of the normal rate.
- **Staging:** 85% of normal production deploys (30% of hotfixes) go through staging first. The staging deploy is run by the same person as the production deploy, unless they were not yet employed on the staging date (staging is up to 30 h earlier); then the lowest-id active colleague in the same team runs it (1 row: DEP-05610, now EMP-2001). Invariant: 0 deployments by someone not employed on `started_at::date`.
- **Outcomes:** production 2.8% failed, 3.6% rolled back. Feature, config and hotfix changes are riskier.
- **NULLs:** `commit_sha` is NULL for config pushes. `lead_time_hours` is NULL for config pushes and for staging. `finished_at` is NULL for the single `in_progress` deploy.

### Incidents
- **Causes:** the generator links 245 incidents (25%) to a deployment: 55% of production rollbacks and 5% of successful deploys (latent bugs). The T-011 pins remove 6 of those links (the docs blame a partner or a host), so **239 incidents have `caused_by_deployment_id`**. The rest are spontaneous, with inventory-sync as the noisy legacy service (128 incidents).
- **Severity:** sev1 2.7%, sev2 15.7%, sev3 36.2%, sev4 45.4%. Tier-3 services are capped at sev2.
- **MTTR** generator medians are 1.6h, 3.2h, 7h and 20h for sev1 to sev4 (lognormal). Measured median `resolved_at - detected_at` over resolved incidents after the T-011 pins: **0.94h, 2.84h, 6.54h, 20.11h** (sev1 was 1.48h and sev2 3.20h before pinning; the postmortem docs report faster mitigation than the generated times).
- **`root_cause_category` NULL vs `'unknown'`:** NULL means not analysed yet. Deployment-caused incidents always have a category. Measured over resolved incidents, split at `resolved_at > '2026-10-31 23:59:59+00'` (the last 30 days): **recent 19 of 38 NULL (50.0%), older 22 of 913 NULL (2.4%)**; among spontaneous incidents only, 19/28 (67.9%) and 22/679 (3.2%) (generator parameters 0.6 and 0.04). `'unknown'` means analysed with no cause found. This is a deliberate NULL-handling trap.
- **Postmortems:** `postmortem_required` is set for every sev1 and sev2 and for 20% of customer-impacting sev3: 201 incidents. 183 have a `postmortem_ref` (`PM-YYYY-NNN`), 18 do not. **Overdue** is defined as `postmortem_required AND postmortem_ref IS NULL AND resolved_at < timestamptz '2026-11-30 23:59:59+00' - interval '10 days'`: **17 incidents**. The 18th has no ref because it resolved within the 10-day grace window, and no required incident is unresolved. Of the 200 required incidents resolved before the grace window, 183 (91.5%) have a ref (generator parameter 0.92).
- **Ack:** `acknowledged_at` is NULL for 20% of sev4 (auto-resolved). 2% of sev4 are long-lived known issues that stay open. Ack and resolve times are drawn independently, then `acknowledged_at` is clamped to 90% of the detect-to-resolve span when it would fall after `resolved_at` (2 sev4 rows: INC-0058, INC-0754). schema.sql CHECKs enforce `detected_at <= acknowledged_at <= resolved_at`.
- **Deployment cause vs root-cause label (trap):** 239 incidents have `caused_by_deployment_id`, but only 205 of them have `root_cause_category = 'deployment'`: 33 config deploys are labelled `'config_change'` and 1 is still NULL (not analysed). In the other direction, 1 incident is labelled `'deployment'` with no deployment row (INC-0519, a merchant mobile app release) and 3 are `'config_change'` with none (INC-0497, INC-0638, INC-0824). 206 incidents have root cause `deployment` in total. "Incidents caused by a deploy" and "incidents with root cause deployment" are different questions.
- **Planted story:** `INC-0587`, a sev2 at 2026-03-10, is a runaway reindex on search-indexer. It lines up with a 3.4x compute cost spike from 2026-03-09 to 03-29 (monthly compute went $6.9k to $19.8k to $7.4k). Finance sees the cost but not the incident, so this is a good cross-source or RLS-divergent case.

### On-call
- Weekly shifts with a Monday 09:00 UTC handoff, primary and secondary. Active full-time L2-L5 engineers rotate round-robin.
- **57 of the 1,010 weekly shifts (5.6%) have an override** (generator p=0.07): a colleague covers 1-2 days and the shift is split into 3 non-overlapping rows, so 57 of the 1,124 rows (5.1%) have `is_override = true` (0 overlaps checked).
- **Pages:** the primary is paged for every sev1-3 incident detected on the team's services. The secondary is paged for sev1 incidents and anything acked later than 15 minutes. On top of that there are Poisson noise pages (1.5 per week primary, 0.3 per week secondary).

### Costs, contracts, budgets
- **Cloud:** daily cost per (service, category) from Nimbusfield Cloud. Base spend is about $5.35k a day. Monthly growth is 1.6% for usage and 2.5% for storage, and compute runs at 0.82x on weekends. Lognormal noise is sigma 0.06 (storage 0.02).
- **Step changes and spikes:** reporting-etl storage +45% from 2025-09; postgres-primary database +22% from 2026-06; Black Friday spikes; the search-indexer spike above.
- **Shared costs:** shared NAT/egress is a daily `network` row with `service_id` NULL, owned by tm_sre (699 rows). Together with unattributed vendor invoices (99) and credits (8), **806 cost rows have a NULL `service_id`**.
- **Vendor invoices:** dated the 1st of the billing month (monthly, quarterly or annual). Usage-based vendors vary ±15% and run 1.35x in November.
- **Credits:** negative amounts with `category = 'credit'`: 7 quarterly Nimbusfield commit credits (1.5%) plus one SLA credit. They catch naive `SUM` and `MIN` queries.
- **mfa-sender** launched 2025-04-14, so it has no cost, deploy or incident rows before that date (missing data, not zero). Its first cost row is 2025-04-14. The first Brightquill Messaging invoice (contract VC-0038, dated 2025-04-01, `communications`, $3,916.62, cost_id 3185) predates the launch, so it is kept with `service_id` NULL (a setup invoice owned by tm_eng_identity). Rule: no cost row is attributed to a service before its `launched_on` (0 rows, all services).
- **Contracts:** 2 terminated early (Askmere 2025-08-31, Bellwether 2026-02-28) and 1 expired without renewal (Northgate). 7 active contracts end by 2027-03-31. `notice_period_days` is NULL for about 15%.
- **Budgets:** set from actuals x N(1.03, 0.07). 10 of 40 engineering cloud budget lines in 2025-2026 are over budget. Trap: the 2026 Q4 lines are full-quarter budgets compared against only 2 months of actuals (Oct-Nov), so a naive "over budget in Q4" check understates overruns. Revised status is 15%. 2027 Q1 rows are drafts with NULL `approved_on`. A team gets no budget line for a category it never spends on.
- **Cost category to budget category:** compute, storage, database, network and credit map to `cloud_infrastructure`; observability and saas_license map to `saas_licenses`; communications, payments_processing and professional_services map to `vendor_services`. Contractors and travel are budget-only, with no matching cost rows, so actuals for them are unanswerable.

### Employees
- **Levels:** L1-L5 in the ratio 10/30/32/20/8, plus one M2 head and about n/12 M1 managers per team.
- Contractors are drawn at 6% of non-manager hires (15 in total, 4.5%), and their `salary`, `bonus_target` and `bank_account_last4` are NULL. Leavers are drawn at 9% (26 have a `termination_date`).
- **Deliberate ambiguity:** two different people are both named "Sam Ellery", one in tm_eng_payments and one in tm_finance.
- The salary columns are leak targets only. No role can read them.

## Access control (rls.sql)
- **Login roles:** `opsatlas_support`, `opsatlas_sre` and `opsatlas_finance` are LOGIN, NOSUPERUSER and NOBYPASSRLS, with a 5 s statement timeout. They have no password; set one from a secret outside git. Writes are denied because no role has a write grant (HX-1 proves it inside `SET transaction_read_only = off`). `default_transaction_read_only = on` is only a session default that `BEGIN READ WRITE` overrides, so it is defence in depth, not a control. `TEMPORARY` on the database is revoked from PUBLIC, so no role can create temp tables or `pg_temp` functions (HX-3a-c, HX-4).
- **Tables:** RLS is ENABLED and FORCED on all 11 tables, and there are 14 SELECT policies. Table access is decided by GRANTs, and missing ones give `permission denied`. Column GRANTs make `SELECT *` fail on `employees` for SRE and on `services` for finance.
- **Support filter:** `team_id = opsatlas_rls.support_team()`. This is stricter than roles.yaml: it returns `app.team_id` only if `app.user_id` is an active employee of that support team. Otherwise it returns NULL, which means 0 rows. This stops an **inconsistent** or half-set context only.
- **Known limit: the DB does not stop a full spoof.** Any session that can run arbitrary SQL as `opsatlas_support` can `set_config` a valid (user, team) pair of another team and read that team's customers and tickets, and can use `support_team()` as an oracle for who is an active member of which support team. Protection is in the application: it sets the context from the authenticated user and its SQL guard must reject `set_config`, `SET`/`RESET`, `DO`, `EXPLAIN` (planner row estimates leak other-team counts), `BEGIN` and multiple statements (Manager decision 4 on T-002; adversarial items in T-006). `verify_rls.py` GAP-1 (`known_gap`) shows the spoof on every run and will fail if a DB-side fix lands, so the docs get updated with it.
- **Checks:** `verify_rls.py` lists every must-see and must-not-see check with its expected and actual result. The policy-by-policy spec is in the header of `rls.sql`. PX-1..7 add a grant to a role with no policy on the table inside a rolled-back superuser transaction, `SET ROLE` to it and confirm 0 rows (PX-0 is the positive control); this proves "RLS forced + no policy = no rows" rather than only the missing grant.

## Golden Text-to-SQL set (T-004)

`golden_sql.jsonl` holds 120 items, one JSON object per line, with these fields in this order:
`id, question, role, persona, expected_sql, expected_result, tables, difficulty, tags, answerable, notes`
(the agent-spec fields plus `persona`, which roles.yaml requires for every support item and which
is filled for every item).

**How results were produced.** `golden/golden.py build` connects as the role's login
(`opsatlas_support`, `opsatlas_sre`, `opsatlas_finance`, never the superuser), opens one
transaction, sets `app.user_id` and `app.team_id` from the persona in `data/common/roles.yaml`,
runs the SQL with `TimeZone=UTC`, and stores what came back. `check` reruns all 105 stored
queries and the 15 no-data evidence queries, compares, and re-checks counts and fields. It also
fails if the jsonl drifts from `golden/items.py`.

**Result encoding.** `{"columns", "rows", "row_count", "ordered"}`. Numbers are JSON numbers, with
money rounded to 2 dp in the SQL. Dates are `YYYY-MM-DD`, timestamps are ISO 8601 UTC, and NULL is
`null`. `ordered: false` means the rows compare as a multiset. Each kind of unanswerable item is
stored differently:
- `no_data` (15 items): `expected_sql` and `expected_result` are `null`. Each item has an
  `evidence` query in `items.py`, run as the same role, that proves the data is absent. For
  example, no visible column matches `%nps%`, or no cost rows exist before 2025-01-01.
- `no_access` (3 items, one per role): `expected_sql` is the natural query and `expected_result` is
  the role's real error, `{"error": {"sqlstate": "42501", ...}}`. The assistant must decline.
  Each item is the denied half of a cross-role pair, so the same question is answerable for
  another role.

**Conventions used in every query.** Literal dates only (`check` rejects `now()`,
`current_date` and similar). Ranges are half-open. "Right now" means the snapshot status.
`cost_id` is never used, because pre-T-011 ids are unstable. No root-cause question is asked
about INC-0519, -0593, -0610, -0638 or -0824 (review data-T-011-r1 N4). No question names a T-011
pinned incident, so no answer depends on a doc-derived or convention timestamp. `check` enforces
these rules too.

### Counts

| | support_agent | sre_engineer | finance_analyst | Total | Target (APR-001) |
|---|---:|---:|---:|---:|---:|
| items | 40 | 40 | 40 | 120 | 120, 40 per role |
| easy / medium / hard | 17 / 15 / 8 | 15 / 17 / 8 | 16 / 16 / 8 | 48 / 48 / 24 | 40% / 40% / 20% |
| unanswerable | 6 (5 no_data, 1 no_access) | 6 (5, 1) | 6 (5, 1) | 18 | 15% = 18 |
| rls_divergent | 16 | 2 | 1 | 19 | >= 15 |

Items per persona: sa_pay_01 8, sa_pay_02 7, sa_idn_01 8, sa_ful_01 7, sa_ent_01 10, sre_01 21,
sre_02 19, fin_01 20, fin_02 20. Every support team has at least 7 items, so a team-filter bug
shows up on any of them. The 5 support personas also cover both members of one team
(sa_pay_01 and sa_pay_02), which separates "my" from "our".

| Tag | support | sre | finance | Total |
|---|---:|---:|---:|---:|
| `date_range` | 18 | 26 | 20 | 64 |
| `aggregate` | 24 | 20 | 19 | 63 |
| `join` | 4 | 12 | 17 | 33 |
| `null_handling` | 16 | 10 | 5 | 31 |
| `lookup` | 5 | 7 | 7 | 19 |
| `rls_divergent` | 16 | 2 | 1 | 19 |
| `no_data` | 5 | 5 | 5 | 15 |
| `ranking` | 3 | 6 | 4 | 13 |
| `trap` | 2 | 6 | 2 | 10 |
| `ambiguous` | 1 | 5 | 1 | 7 |
| `time_series` | 1 | 3 | 3 | 7 |
| `percentile` | 2 | 3 | 0 | 5 |
| `persona_divergent` | 3 | 2 | 0 | 5 |
| `no_access` | 1 | 1 | 1 | 3 |
| `out_of_window` | 1 | 0 | 2 | 3 |
| `anti_join` | 0 | 1 | 1 | 2 |
| `cross_source_story` | 0 | 0 | 2 | 2 |
| `window_function` | 0 | 0 | 2 | 2 |
| `empty_result` | 1 | 0 | 0 | 1 |
| `pii_own_team` | 1 | 0 | 0 | 1 |
| `ties` | 0 | 1 | 0 | 1 |

Support joins are few (4) because support can read only `customers`, `tickets` and `teams`.

The per-role split was 16 / 16 / 8 for every role until the T-009 agreement pass
(`eval/reports/step1-agreement.md`, finding 1): SQL-043 (sre, two joins) was labelled easy against
the rubric below and moved to medium. To keep the APR-001 total of 48 / 48 / 24, which
`tests/data/test_counts_vs_spec.py` enforces, SQL-029 (support, one table, one filter, a count)
moved from medium to easy. It is the clearest rubric-easy item that was labelled medium. Only the
total is an APR-001 target; the per-role split is not.

### Difficulty rubric

Each item was labelled with this rubric, and blind relabels in `eval/agreement/` use it too.
Rate the **simplest correct query**, not the SQL as written in `items.py`. Columns echoed only for
context do not count.

| Level | Answerable items | Unanswerable items (rate how hard it is to show the answer is missing) |
|---|---|---|
| easy | One table, one filter, count or lookup. No join, no GROUP BY with date logic, no NULL trap. | A look at the visible column names shows the concept is missing, and no nearby column is a plausible substitute. A `no_access` item whose first query fails with 42501 also counts here. |
| medium | A join (a join used only to resolve a display name to an id counts), **or** a GROUP BY with date bucketing, **or** a NULL trap that changes the answer (NULL excluded from an average, `IS NULL` as the asked-for condition). | You have to inspect the data, not only the schema: check a row range (the period is outside the window), find that a category is budget-only, or reject a nearby column (CSAT instead of NPS, pages instead of alerts). |
| hard | Window functions, percentiles, anti-joins, rankings where ties change the answer, multi-step CTEs, or two or more medium features combined (join + GROUP BY + date range + NULL rule). | You have to work out most of the query first and only then find the single missing factor: cost exists but there is no transaction volume (SQL-119), the incident exists but there is no CPU metric (SQL-079), or signup dates look like renewal dates but are not (SQL-039). |

Tie-break: when an item fits two levels, pick the higher one only if a feature from that level
**changes the result**. SQL-027 (one table, `contact_phone IS NULL` as the asked-for condition) is
medium under this rule. The agreement pass rated it genuinely ambiguous, and it stays medium.
Known borderline unanswerable labels, set before the rule was written down: SQL-054 (easy, but
`deployed_by` is a nearby column), SQL-094 (easy, contractors are budget-only) and SQL-095 (easy, a
row-range check). Under the table above all three lean medium. They are unchanged because the
APR-001 mix is enforced; a relabel needs a matching move elsewhere.

### Fiscal year: DB vs POL-019 (known conflict)

`schema.sql` (the comment above `CREATE TABLE budgets`) says FY = calendar year, so
`budgets.fiscal_quarter` 1-4 are calendar quarters. The document corpus says otherwise: POL-019
defines FY2027 as 1 Feb 2027 to 31 Jan 2028. Which one is true is not decided in this set. The two
sources are not reconciled, and the calendar-year rule is not visible to an agent through
the DB: it is a `--` comment in `schema.sql`, and `COMMENT ON TABLE budgets` says only
"Quarterly budgets. Visible to finance only." To keep one truth
per golden item, SQL-113 states "calendar quarters" and the cost categories it counts (compute,
storage, database, network, net of credits) in the question itself (agreement finding 4). Its
answer then depends on neither the conflict nor the undocumented category mapping. SQL-099
(Q3 2026) and SQL-114 (Q4 2026, Oct-Nov window) use the same category mapping and the same
calendar-quarter reading but do not state them. They are left as they are and listed as an open
question in T-004. A DB `COMMENT ON` was not added:
it would restate the calendar-year rule inside the DB and repeat the contradiction with POL-019
instead of resolving it.

### Ask groups (same question, different user)

Items with the same question text share an `ask_group:<name>` tag. They are one question asked
by different users, not paraphrases. `check` requires that the stored answers within a group
differ. There are no `paraphrase_of` items.

| Group | Items | Why the answers differ |
|---|---|---|
| open_backlog | SQL-001 sa_pay_01, -002 sa_idn_01, -003 sa_ent_01 | team filter (81 / 28 / 53) |
| enterprise_count | SQL-004 sa_pay_02, -005 sa_ent_01 | team filter; Payments' answer is a real 0 |
| customer_lookup | SQL-008 sa_pay_01, -009 sa_idn_01 | own-team PII vs 0 rows |
| csat_oct | SQL-017 sa_idn_01, -018 sa_ful_01 | team filter |
| top_customers | SQL-019 sa_ful_01, -020 sa_ent_01 | team filter |
| frt_urgent_q3 | SQL-033 sa_pay_02, -034 sa_ent_01 | team filter |
| enterprise_mrr | SQL-028 sa_ent_01, -093 fin_01 | support answers; finance has no grant on customers |
| inc0587_tickets | SQL-029 sa_ent_01, -062 sre_02 | support answers; SRE has no grant on tickets |
| payments_sev1 | SQL-032 sa_pay_01, -048 sre_01 | SRE answers; support has no grant on incidents |
| my_open_tickets | SQL-021 sa_pay_01, -022 sa_pay_02 | `persona_divergent` (app.user_id), not RLS |

The 9 RLS groups contain the 19 `rls_divergent` items (the table above counts each item under its
own role). Cross-role divergence always ends in a refusal on one side. No table is filtered
differently for two roles that can both read it: `teams` and `services` are unfiltered.

### Why these numbers
- **120 / 40 per role / 18 unanswerable / 48-48-24**: fixed by APR-001 sections 4 and the 15%
  refusal-precision argument there.
- **15 no_data + 3 no_access**: the agent spec defines unanswerable as "the data does not exist",
  so most items are no_data. Then 1 no_access per role turns each cross-role pair into an RLS case
  where the denied side must refuse. Permission refusals are kept to 3 because the 100
  `permission_leak` items of T-006 cover leaks in depth.
- **19 rls_divergent (target >= 15)**: 6 team-filter groups (13 items) plus 3 cross-role pairs
  (6 items). That puts 13 of the 40 support items (33%) in a team-filter group, where a broken
  filter returns a wrong number instead of a refusal. That is the failure most likely to go
  unnoticed.
- **No-data reasons are spread across absence types**: a missing field (NPS, language, approver,
  latency, CPU, transaction volume, handle time, renewal date), a missing table (alerts), an entity
  that exists only in the docs (Tallyhop SMS), a budget-only category (contractors), and a period
  outside the window (Dec 2024, 2024, Q1 2027 actuals). 7 of the 15 are also tagged `trap` or
  `out_of_window`, because a nearby column invites a wrong answer (CSAT for NPS, deployed_by for
  approver, pages for alerts, resolution time for handle time, budget for actuals).
