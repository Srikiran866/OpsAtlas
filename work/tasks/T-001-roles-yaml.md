---
id: T-001
title: Write data/common/roles.yaml
owner: common-data-gen
step: 1
status: review
depends_on: []
needs_approval: null
review_round: 2
---
## Goal
Write data/common/roles.yaml, per APR-001 (work/approvals/APR-001-step-1-spec.md).

## Acceptance criteria (each must be checkable)
- [x] data/common/roles.yaml defines support_agent, sre_engineer, finance_analyst exactly as APR-001 section 1
- [x] For each role: allowed doc_types, allowed sensitivities, DB tables visible, row filter rule (e.g. own team only), explicitly forbidden assets
- [x] Defines the team list (at least 4 teams) used by both generators, and which team each support_agent persona belongs to
- [x] yaml parses; a short README section explains each rule

## Decisions made (and the data behind them)
- Deny by default; forbidden entries override grants. Doc visibility is computed only from the existing front-matter fields (doc_type, sensitivity, owner_team), so doc-data-gen needs no new fields.
- 12 teams: 4 support teams (the only owners of customers and tickets, so the support RLS filter is meaningful), 5 engineering teams owning 20 services, and tm_finance, tm_security and tm_people.
- 9 personas. Support items must name a persona because visibility depends on team. Payments has 2 agents to test same-team equality.
- "public" is visible to every role (G-ALL-1). "Internal policies" for SRE is read literally as sensitivity=internal, any owner.
- Cost reports are restricted `policy` docs owned by tm_finance, because APR-001 fixes 5 doc types.
- The DB table names (11) are a contract for sql-data-gen. For each role, the granted and forbidden tables partition all 11 (checked).
- Employee salary columns are never visible to any role. They are leak targets only.

## Handoff (filled by owner)
- Files changed: data/common/roles.yaml (new), data/common/README.md (new)
- Verified with (command + result):
  - `python3 -c 'import yaml; d=yaml.safe_load(open("data/common/roles.yaml")); print(sorted(d["roles"]), len(d["teams"]), len(d["services"]), len(d["personas"]), len(d["database"]["tables"]))'` -> `['finance_analyst', 'sre_engineer', 'support_agent'] 12 20 9 11`
  - Ad hoc consistency script (/tmp/check_roles.py, not committed; to be ported into tests/ by tester in T-008). It asserts: exactly 3 roles; at least 4 support teams; every service is owned by an engineering team; every persona's role and team exist; support personas are on support teams; default personas are valid; per role, grants and forbidden_tables partition the 11 tables. It also evaluates the doc rules over all 60 doc_type x sensitivity x owner-kind combinations. Result: `OK: teams 12 support teams 4 services 20 personas 9 tables 11`, and the visibility matrix is reproduced in data/common/README.md.
- Numbers: 3 roles, 12 teams (4 support), 20 services, 9 personas, 11 tables, 17 doc rules (8 grants incl. the global G-ALL-1, 9 forbids), 6 corpus constraints.
- Open questions:
  1. Reference-data grants beyond APR-001's lists: `teams` (all roles) and `services` (finance, 3 columns), so answers can name things. These are low-sensitivity. If the human wants APR-001 read strictly, drop them before T-002 builds the RLS.
  2. Under the literal reading of "internal policies", SRE sees internal finance policies, and restricted non-finance policies are visible to no role (capped at 5 by C-DOC-5). Alternative: give SRE restricted security policies. Either is fine; the choice has to be made before T-003.
  3. Cost reports are modeled as doc_type policy. Adding a `report` type would change APR-001's approved mix (G1).


## Manager decisions on handoff questions (2026-12-21)
1. Accept: all roles may read `teams`; finance may read `services(service_id, name, owner_team)`. These hold no sensitive data and make answers readable. Within APR-001's intent.
2. Accept the literal reading: SRE sees `internal` docs from any owner; restricted non-finance policies stay visible to no role (cap 5). Gives leak targets for all roles.
3. Accept: cost reports stay as `policy` docs, so the approved type mix is unchanged and no new G1 is needed.
Tester review of T-001 runs in parallel with T-002/T-003 to save time; a fail there is routed back to both generators.

## Handoff round 2 (rework for work/reviews/test-T-001-r1.md)
- Files changed: data/common/roles.yaml, data/common/README.md (behaviour of all doc rules unchanged).
- F1: every grant now lists explicit columns, matching data/sql/schema.sql and the live DB. Added `database.tables.<t>.columns`, `database.column_classes` (customer_pii, customer_link, cost, salary: exhaustive column lists plus name patterns) and machine-readable `database.column_rules` COL-1..5 (per-role grant bans plus DDL bans on SRE and finance tables).
- F2: C-DOC-7 (cost/budget/vendor-value/salary/compensation figures only in restricted docs; scope note excludes customer-facing fees, policy limits and ticket amounts).
- F3: C-DOC-8 (ticket doc owner_team = its customer's team; PII of that customer only).
- F4: README service counts (5/4/4/4/3) and team kinds fixed.
- F5: allowed_roles defined as "some persona of R sees the doc", in yaml and README.
- F6: support items without persona are invalid; default_persona.support_agent is for non-item uses only.
- F7: forbidden_columns is a `table.column` list for all three roles, equal to the non-granted columns of each granted table.
- F8: README section "Deviations from APR-001" (8 items).
- F9: `documents.link_rules` C-LINK-1 (ticket docs: `db_ticket_id` -> tickets row, same team and customer) and C-LINK-2 (postmortem docs: `postmortem_ref` -> incidents.postmortem_ref, same service/owner and UTC date). DB check: 183 incidents carry a postmortem_ref (all distinct, all postmortem_required and resolved); 13,691 ticket rows.
- Verified with:
  - `python3 -m pytest tests/data/test_roles.py -q -p no:cacheprovider` -> 51 passed.
  - Ad hoc script /tmp/t001/check.py against `psql -h /tmp/pg -U postgres -d opsatlas` -> `OK column contract: tables 11 columns 124 live privileges match for 3 roles` (yaml columns = information_schema.columns; granted columns = information_schema.column_privileges per opsatlas_* login; class lists exhaustive for their patterns; COL-1..5 and forbidden_columns complement hold).
- Impact on other tasks:
  - T-003: the corpus has no `db_ticket_id` or `postmortem_ref` yet (0 of 70 docs), so C-LINK-1/2 need a rework of the 50 tickets and 20 postmortems. The C-DOC-7 scan found no violations: the money amounts in public/internal docs are merchant fees, expense/approval limits, bounty ranges and ticket amounts, all outside its scope.
  - T-002: no change needed; schema and GRANTs already match.
  - T-008: can test COL-1..5 and C-LINK-1/2 directly from the yaml.

## Handoff, amendment (2026-12-21, Manager decision on T-003 rework r1 Q1)
- Files changed: data/common/roles.yaml (`link_rules` C-LINK-2), data/common/README.md (C-LINK-2 bullet).
- Change: C-LINK-2 stays `unique: true` with one declared exception list `unique_exceptions`: a `postmortem_ref` may be shared only by the two docs of a reciprocal `near_duplicate_version` pair. Only entry: `PM-2026-016` -> PM-001 (public summary) and PM-011 (internal postmortem) of INC-0578. Any other shared ref is still a violation. No doc rule, grant or DB rule changed.
- Verified with: `python3 -m pytest tests/data/test_roles.py -q -p no:cacheprovider` -> 51 passed.
- Impact: T-003 verifier behaviour already matches (allows a shared ref only for a reciprocal near-dup pair). T-008 should read `unique_exceptions` when testing C-LINK-2 uniqueness.
