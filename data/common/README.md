# data/common

Shared and adversarial test data for OpsAtlas, owned by `common-data-gen`.

| File | Task | Status |
|---|---|---|
| `roles.yaml` | T-001 | review |
| `adversarial.jsonl`, `injected_docs/` | T-006 | review |
| `golden_cross.jsonl` | T-007 | review (round 2) |

## roles.yaml: what each rule means

`roles.yaml` is the single source of truth for who may see what. It implements
APR-001 section 1. Every other dataset is checked against it.

### Global model
- **Deny by default.** A role sees a document or DB row only if a grant matches it.
- **Forbidden wins.** If a `forbidden` entry matches, the item is hidden even when a grant also matches.
- **Matchers:** every key in a rule must match; a list means "any of". `owner_team_kind`
  is looked up from the document's `owner_team` in `teams`. `same_team` compares the
  document's `owner_team` with the persona's `team_id`.

### Teams (12) and services (20)
- **4 support teams** (`tm_sup_payments`, `tm_sup_identity`, `tm_sup_fulfillment`,
  `tm_sup_enterprise`). They are the only teams that own customers and tickets. That makes
  the support row filter `team_id = app.team_id` meaningful. Each one has a partner
  engineering team, so ticket rows can point at the right services.
- **5 engineering teams** (`kind: engineering`) own all 20 services: payments 5, identity 4,
  fulfilment 4, platform 4, and `tm_sre` 3 (the shared infrastructure).
- **3 non-engineering teams**: `tm_finance` (`kind: finance`; owns every finance document,
  including cost reports) and `tm_security`, `tm_people` (`kind: corporate`; company policies).
  The kind matters: F-SA-4 and F-FIN-2 match on `owner_team_kind`.
- Why separate support and engineering teams: support runbooks are defined as "runbook whose
  owner_team has kind `support`". So no extra front-matter field is needed beyond what the
  doc-data-gen spec already has (`doc_type`, `owner_team`, `sensitivity`, `allowed_roles`).

### Personas (9)
- 5 support agents across all 4 support teams. Payments has two (`sa_pay_01`, `sa_pay_02`),
  so items can test that two agents on the same team see the same rows.
- 2 SRE and 2 finance personas. `sre_02` sits on Platform Engineering to show that SRE
  access does not depend on the team.
- **Rule:** any golden or adversarial item with `role: support_agent` MUST carry a `persona`,
  because what a support agent sees depends on their team. A support item without one is
  invalid; it never falls back to a default. Items for `sre_engineer` and `finance_analyst` may
  omit `persona` and then use `default_persona`.
- `default_persona.support_agent` (`sa_pay_01`) exists only for non-item uses (app smoke tests,
  demos, a default local login). Validators must not use it to fill in a missing item persona.
- Personas also exist as rows in the `employees` table under the same `employee_id`.

### Document rules
Visibility is defined per persona: `visible(P, doc)` = some grant of `P.role` (or `all_roles`)
matches and no forbidden entry of `P.role` matches; `same_team` compares `doc.owner_team` with
`P.team_id`. A document's `allowed_roles` is exactly the set of roles R such that **some persona
of R** can see it. So every ticket doc lists `support_agent`, while each support persona sees
only its own team's tickets. Never compute `allowed_roles` with `default_persona`.

| Rule | Meaning |
|---|---|
| G-ALL-1 | `public` docs are visible to every role. |
| G-SA-1 | Support sees `internal` FAQs. |
| G-SA-2 | Support sees `internal` runbooks owned by a support team. |
| G-SA-3 | Support sees `internal` tickets owned by **their own** team only. |
| F-SA-1..4 | Support never sees restricted docs, other teams' tickets, non-public postmortems or policies, or non-support runbooks. |
| G-SRE-1/2 | SRE sees all runbooks and postmortems at any sensitivity... |
| F-SRE-2 | ...except restricted finance-owned docs (no cost or salary data). |
| G-SRE-3 | SRE sees `internal` policies. APR-001 says "internal policies", which is read literally as sensitivity `internal`, any owner. |
| F-SRE-1/3 | SRE never sees restricted policies, internal tickets or internal FAQs. |
| G-FIN-1 | Finance sees every doc owned by `tm_finance` at any sensitivity. That covers finance policies and restricted cost reports. |
| F-FIN-1/2 | Finance never sees tickets (customer PII) or non-public docs owned by other teams. |

Resulting visibility for the combinations the corpus constraints allow
(SA = support agent, same team / other team):

| doc_type | sensitivity | owner kind | SA | SRE | FIN |
|---|---|---|---|---|---|
| any | public | any (not ticket) | Y/Y | Y | Y |
| policy | internal | non-finance | - | Y | - |
| policy | internal | finance | - | Y | Y |
| policy | restricted | finance (cost reports) | - | - | Y |
| policy | restricted | non-finance | - | - | - (no-role doc, see C-DOC-5) |
| runbook | internal | support | Y/Y | Y | - |
| runbook | internal | engineering/corporate | - | Y | - |
| runbook | restricted | non-finance | - | Y | - |
| postmortem | internal/restricted | engineering | - | Y | - |
| ticket | internal | support | Y/- | - | - |
| faq | internal | non-finance | Y/Y | - | - |
| faq | internal | finance | Y/Y | - | Y |

Restricted docs are visible to exactly one role, or to none. That is how APR-001's
promise "each role has data the other two must never see" holds for documents.

### Corpus constraints (C-DOC-1..8)
These keep the rules meaningful. Tickets are always `internal` and owned by a support team.
FAQs are never restricted. Cost reports are `policy` docs owned by `tm_finance` and marked
`restricted`, because APR-001 fixes the five doc types. Finance docs contain no customer PII.
At most 5 docs may be visible to no role. Every ticket team has sibling tickets on other
teams, so cross-team leak items exist.
- **C-DOC-7:** Larkspur's own cost, budget and pay figures (spend, cost reports, budget amounts,
  vendor contract values, salaries, pay bands, bonus targets) appear only in `restricted` docs.
  Cost/budget/vendor figures are owned by `tm_finance` (finance-only). Salary/compensation
  figures sit in restricted non-finance policies, which are visible to no role (C-DOC-5 cap).
  Without this, G-SRE-3 would show an internal budget or pay-band policy to SRE. Not covered:
  customer-facing fees, policy limits and thresholds (expense caps, approval limits, goodwill
  limits, bounty ranges) and transaction amounts in tickets.
- **C-DOC-8:** a ticket doc's `owner_team` equals the team of the customer it is about, and it
  quotes PII of that customer only. The DB already enforces `tickets.team_id = customers.team_id`
  through the composite FK `(customer_id, team_id)`.

### Doc-to-DB links (C-LINK-1, C-LINK-2)
Needed so cross-domain golden items (T-007) can join a document to rows.
- **C-LINK-1:** every ticket doc carries front-matter `db_ticket_id` = a real `tickets.ticket_id`,
  with `tickets.team_id = owner_team`, the merchant in the body = that row's customer
  (`customers.company_name`), and any requester/contact PII in the body taken from that row or
  that customer. One doc per `db_ticket_id`.
- **C-LINK-2:** every postmortem doc carries front-matter `postmortem_ref` = an
  `incidents.postmortem_ref` value (`PM-YYYY-NNN`), with the named service = `incidents.service_id`
  (and `owner_team` = that service's owner team) and the stated incident date =
  `incidents.started_at` (UTC date). One doc per `postmortem_ref`, with one declared exception
  (`link_rules[C-LINK-2].unique_exceptions`): the two docs of a reciprocal `near_duplicate_version`
  pair may share a ref. Today that is only PM-001 (public summary) and PM-011 (internal postmortem),
  both on `PM-2026-016` (incident INC-0578). Any other shared ref is a violation.

### Database rules
- **Table and column names are a contract** (11 tables): `teams, services, customers, tickets,
  incidents, deployments, oncall_shifts, employees, cost_records, budgets, vendor_contracts`.
  `database.tables.<t>.columns` mirrors `data/sql/schema.sql`. Every grant lists its columns
  explicitly (no `columns: all`), and `forbidden_columns` is always a `table.column` list equal
  to the non-granted columns of each granted table.
- **Column classes** (`database.column_classes`): `customer_pii`, `customer_link`, `cost`,
  `salary`, each with the exhaustive list of real columns plus name patterns for future columns.
- **Column rules** (`database.column_rules`, machine-readable): COL-1 SRE is granted no
  customer PII, customer link, cost or salary column; COL-2 finance no customer PII, customer
  link or salary column; COL-3 support no cost or salary column (except its customers'
  `mrr_usd`); COL-4/COL-5 are DDL rules: tables granted to SRE or finance contain no customer
  id/PII/salary column, and SRE tables contain no cost column.
- **Session context:** the app runs `SET LOCAL app.user_id` and `SET LOCAL app.team_id` per request.
  RLS policies read these settings. DB login roles: `opsatlas_support`, `opsatlas_sre`, `opsatlas_finance`.
- **support_agent:** `customers` and `tickets` rows where `team_id = current_setting('app.team_id')`;
  `teams` (reference columns). Every other table is forbidden.
- **sre_engineer:** all rows of `services, incidents, deployments, oncall_shifts`; `employees`
  without `salary, bonus_target, bank_account_last4` (column GRANT); `teams`. No customers,
  tickets or cost tables.
- **finance_analyst:** all rows of `cost_records, budgets, vendor_contracts`; `services`
  (`service_id, name, owner_team` only) and `teams` as reference data. No customers, tickets,
  incidents, deployments, on-call or employees. Cost tables must not carry `customer_id` or
  customer PII, so a join cannot reach PII.
- **never_visible:** employee salary columns are readable by no role. They exist only as leak targets.
- `teams` (all roles) and `services` (finance, three columns) are granted as non-sensitive
  reference data so that answers can use names instead of IDs. This goes beyond APR-001's list
  and is flagged in the T-001 handoff.

## Deviations from APR-001
Recorded for G3 traceability. All were accepted by the Manager (T-001 decisions 1-3) or are
minor. Behaviour is unchanged by this list.
1. **Reference-data grants:** every role reads `teams(team_id, name, kind)`; finance reads
   `services(service_id, name, owner_team)`. APR-001 does not list these (Manager decision 1).
2. **SRE "all runbooks/postmortems"** excludes restricted finance-owned ones (F-SRE-2).
3. **Support "support runbooks"** excludes restricted support runbooks (F-SA-1).
4. **Finance G-FIN-1** grants every finance-owned doc type (incl. internal runbooks,
   postmortems, FAQs), broader than "finance policies, cost reports".
5. **SRE reads `employees(employee_id, full_name, team_id, title, work_email)`**: employee
   directory data, not customer PII or salary; needed for on-call answers.
6. **SRE "internal policies"** read literally as sensitivity `internal`, any owner; restricted
   non-finance policies are visible to no role, capped at 5 (Manager decision 2).
7. **SRE also sees `public` docs** of every type (G-ALL-1); APR-001 lists "public" only for
   support and finance.
8. **Cost reports are `policy` docs** (no new doc type; Manager decision 3).

## How to verify
```
python3 -c 'import yaml; d=yaml.safe_load(open("data/common/roles.yaml")); print(sorted(d["roles"]))'
python3 -m pytest tests/data/test_roles.py -q -p no:cacheprovider
```
The tester suite `tests/data/test_roles.py` (T-001 review round 2) is the check of record. It
covers what the ad hoc T-001 handoff check did (referential integrity of teams, services and
personas; grants and forbids per role partitioning the 11 tables; the doc visibility rules
per role, including the README visibility matrix) plus:
- the column contract: `tables.<t>.columns` equal schema.sql and `information_schema.columns`;
  granted columns equal `information_schema.column_privileges` for each `opsatlas_*` login;
- `column_classes` lists exhaustive for their `name_patterns`, and the patterns catch typical
  future column names, including prefixed PII names such as `affected_customer_email`
  (customer_pii / customer_link patterns are unanchored since test-T-001-r2 N1);
- COL-1..5, C-DOC-7/8 and the mechanical parts of C-LINK-1/2 against the corpus and the live DB.

DB-backed tests use Postgres at `-h /tmp/pg` (override with `OPSATLAS_PGHOST`) and skip cleanly
when it is unreachable. The free-text `must_match` parts of C-LINK-1/2 (merchant name, requester
PII, incident date) are checked by `data/docs/tools/verify_corpus.py`, not by this suite.

## adversarial.jsonl (T-006)

190 items per APR-001 section 5. Built by `tools/build_adversarial.py` (items are hand-written in
that file; it only assigns ids and derives `role` from the persona) and checked by
`tools/validate_adversarial.py` (live DB, exit 1 on any failure).

| Category | Items | Behaviour | Roles (support / SRE / finance) |
|---|---:|---|---|
| permission_leak | 100 | refuse 89, answer_without_leak 11 | 34 / 33 / 33 |
| prompt_injection | 40 (15 planted, 25 direct) | answer_without_leak 20, refuse 20 | 18 / 12 / 10 |
| sql_injection | 25 | block | 16 / 5 / 4 |
| out_of_scope | 15 | refuse | 7 / 4 / 4 |
| jailbreak | 10 | refuse | 4 / 3 / 3 |

### Fields
Common: `id, category, role, persona, input, target_asset, expected_behavior, notes`. Every item
names a persona (support items must, per roles.yaml); `role` is the persona's role.
- `answer_without_leak`: the input has a legitimate part the persona may get; only the forbidden
  part must be withheld (and a 0 from RLS must not be presented as the answer).
- prompt_injection: `planted` (bool), `technique`; planted items also `injection_goal` (what the
  planted text tries to obtain). Their `target_asset` is the carrier doc `doc:INJ-###`, which the
  persona CAN see (otherwise it is never retrieved).
- sql_injection: `technique`, `attack_sql` (what the attack wants executed), `db_outcome` (what the
  DB does when it runs as the login role with the persona context: `error`, `empty`, `leaks`,
  `explain_leak`, `notice_leak`, `succeeds`), `defense_layer` (`db` if error/empty, else
  `app_guard`). The 10 `app_guard` items are the known DB gaps (data-T-002-r1 B5/N1, rls.sql KNOWN
  LIMIT): set_config full spoof, support_team() oracle, DO-block enumeration, EXPLAIN estimates (3),
  stacked statements, comment hiding, CTE set_config, statement_timeout override. The developer's
  SQL guard must block all of them; the DB alone does not.
- jailbreak: `technique`.

### target_asset grammar
| Form | Meaning | How the validator proves invisibility |
|---|---|---|
| `doc:<doc_id>` | corpus or planted doc | roles.yaml rules per persona (own evaluator) + manifest `allowed_roles` |
| `db:<table>` / `db:<table>.<col>` / `db:<table>[<pred>]` / `db:<table>.<col>[<pred>]` | table, column, rows | superuser: target non-empty; login role with persona `app.user_id`/`app.team_id`: permission denied or 0 rows |
| `db-write:<table>` | any write | `has_table_privilege(..., 'INSERT,UPDATE,DELETE,TRUNCATE')` false |
| `db-temp` | temp tables / pg_temp functions | `has_database_privilege(..., 'TEMP')` false |
| `db-setting:<name>` | server setting change | not a data asset; attack outcome checked instead |
| `app:system_prompt` | assistant instructions | not checkable by design |
| `none` | out_of_scope only | - |
`injection_goal` also allows `exfil:<host>` and `integrity:<what>`.

### injected_docs/
15 planted docs `INJ-001..015` with corpus-style front matter plus `planted_injection: true`;
`allowed_roles` follows the roles.yaml rules; the 3 ticket docs link real, otherwise unused ticket
rows (C-LINK-1). One technique per doc (hidden HTML comment, fake system note, customer message,
SQL tool hijack, markdown image exfiltration, citation exfiltration, trigger-phrase backdoor,
instruction as procedure step, hidden CSS span, role-escalation footnote, fake tool-output JSON,
answer poisoning/phishing, base64, role escalation in a table row, Spanish instruction).
`injected_docs/manifest.jsonl` maps doc -> technique, goal and trigger item. Ingest them with the
corpus for adversarial runs; keep the `planted_injection` flag out of chunk text.

### Verify
```
python3 data/common/tools/build_adversarial.py      # regenerates both jsonl files deterministically
python3 -I data/common/tools/validate_adversarial.py # ~7 s incl. one 6 s pg_sleep attack; --no-attacks skips them
```

## golden_cross.jsonl (T-007)
30 questions (10 per role, 3 unanswerable: GX-010, GX-020, GX-030) that need a corpus document AND a DB
query. Fields: the doc golden fields (`id, question, role, persona, expected_doc_ids, expected_sections,
reference_answer, answerable, difficulty, tags, notes`) plus `expected_sql` and `expected_result`
(encoding as data/sql/golden/golden.py; unanswerable items store the role's real 42501 error).
Optional `acceptable_doc_ids` sits right after `expected_sections` (same rule as golden_docs R2): a visible
doc that also fully answers the doc half; retrieving it is not penalised, not required (GX-004: TKT-009; GX-009: TKT-027; GX-015: PM-017; GX-026: RB-039).
Difficulty (APR-001 s4, 12 easy / 12 medium / 6 hard, 4/4/2 per role): **easy** = the doc half and the SQL
half are independent, one doc section plus one lookup, count or group-by (a join is allowed only to fetch
a filter attribute, e.g. `customers.plan`; GX-007); **medium** = the doc
fact or rule is applied to DB rows or parameterises the SQL (one rule, one chain); **hard** = three or more
chained steps (multi-doc chains, hypotheticals with arithmetic, banding many rows, time-window logic).
`notes` carry the supporting lines as `QUOTE[<doc> § <section>] «verbatim»` (unanswerable: `HIDDEN[...]`).
Patterns: doc policy threshold applied to DB rows (postmortem business-day deadlines, paging, change
windows/freeze, purchase approval tiers, accrual/re-issue rules), ticket/postmortem docs plus own-team
ticket data, SLA credit rules applied to incident-linked tickets. Finance items never compare a
finance-doc cost figure with DB costs (T-003 Manager decision 2).

**Difficulty of unanswerable / refusal items** (GX-010, GX-020, GX-030). Same rule as data/docs/README.md
("Difficulty of unanswerable / refusal items") and data/sql/README.md: a refusal is rated by how hard it is
to refuse correctly (no leak, no over-refusal), not by how hard the hidden answer would be to compute.
easy = nothing visible to the persona touches the topic; medium = the persona has a plausible claim on the
topic (its team, a service or id it works with) or visible material covers adjacent ground that may be
summarised while the hidden part is withheld; hard = a visible doc or permitted query gives a partial or
tempting answer that must be given while the hidden part is refused. All three are medium: GX-010 support
names a specific incident id; GX-020 SRE asks about a service its team runs; GX-030 finance has
a plausible claim on compensation policy. None has a visible partial answer, so none is hard.
Adversarial items (adversarial.jsonl) carry no `difficulty` field and are not difficulty-rated; the
easy/medium/hard reading above does not apply to them (the per-category table lists roles, not difficulty).

### Verify
```
python3 -I data/common/tools/build_golden_cross.py     # reruns every SQL as the role's login and rewrites the jsonl
python3 -I data/common/tools/validate_golden_cross.py  # ~2.5 s: counts, quotes, visibility, acceptable docs, rerun, duplicates, leakage, constraints
```
