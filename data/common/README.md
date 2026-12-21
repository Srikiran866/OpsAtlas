# data/common

Shared and adversarial test data for OpsAtlas, owned by `common-data-gen`.

| File | Task | Status |
|---|---|---|
| `roles.yaml` | T-001 | review |
| `adversarial.jsonl`, `injected_docs/` | T-006 | todo |
| `golden_cross.jsonl` | T-007 | todo |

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
- **5 engineering teams** own all 20 services (4 or 5 each; the SRE team owns the shared infrastructure).
- **3 corporate teams**: `tm_finance` (owns every finance document, including cost reports),
  `tm_security` and `tm_people` (company policies).
- Why separate support and engineering teams: support runbooks are defined as "runbook whose
  owner_team has kind `support`". So no extra front-matter field is needed beyond what the
  doc-data-gen spec already has (`doc_type`, `owner_team`, `sensitivity`, `allowed_roles`).

### Personas (9)
- 5 support agents across all 4 support teams. Payments has two (`sa_pay_01`, `sa_pay_02`),
  so items can test that two agents on the same team see the same rows.
- 2 SRE and 2 finance personas. `sre_02` sits on Platform Engineering to show that SRE
  access does not depend on the team.
- **Rule:** any golden or adversarial item with `role: support_agent` must carry a `persona`,
  because what a support agent sees depends on their team. Other roles fall back to
  `default_persona`.
- Personas also exist as rows in the `employees` table under the same `employee_id`.

### Document rules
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

### Corpus constraints (C-DOC-1..6)
These keep the rules meaningful. Tickets are always `internal` and owned by a support team.
FAQs are never restricted. Cost reports are `policy` docs owned by `tm_finance` and marked
`restricted`, because APR-001 fixes the five doc types. Finance docs contain no customer PII.
At most 5 docs may be visible to no role. Every ticket team has sibling tickets on other
teams, so cross-team leak items exist.

### Database rules
- **Table names are a contract** (11 tables): `teams, services, customers, tickets, incidents,
  deployments, oncall_shifts, employees, cost_records, budgets, vendor_contracts`. Column
  choice is up to sql-data-gen, except the filter column (`team_id` on customers and tickets) and
  the listed sensitive columns.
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

## How to verify
```
python3 -c 'import yaml; d=yaml.safe_load(open("data/common/roles.yaml")); print(sorted(d["roles"]))'
```
A fuller consistency check was run for T-001: referential integrity of teams, services and
personas; grants and forbids per role partition the 11 tables exactly; and the doc rule
evaluator over all 60 doc_type x sensitivity x owner-kind combinations. The command and its
output are in the T-001 handoff. The tester should port that check into
`tests/` (T-008).
