---
task: T-001
round: 1
reviewer: tester
date: 2026-12-21
verdict: fail
---
# Review of T-001 (data/common/roles.yaml, data/common/README.md), round 1

## Verdict: `fail`

The structure is sound. All four acceptance criteria are met, and every mechanical consistency
check passes (51/51 tests). It fails on one theme: the leak contract has gaps. Three places let
an in-spec generator put customer PII, cost data or salary data in front of a role that APR-001
says must not see it. T-002 and T-003 are running in parallel and need these rules now, which is
why this is a fail and not a note. The fixes are small, about six lines of YAML.

## What was run

```
$ python3 -m pytest tests/data/test_roles.py -q -p no:cacheprovider
...................................................                      [100%]
51 passed in 0.10s
```

Mutation check: each change was applied to a temporary copy of roles.yaml and the suite was run
against that copy. This shows the tests can actually fail.
```
fin_customers     (grant customers to finance)          5 failed, 45 passed
sre_salary        (add salary to SRE employees columns)  4 failed, 46 passed
bad_persona_team  (persona on a non-existent team)       4 failed, 46 passed
drop_FSRE2        (remove F-SRE-2)                       2 failed, 48 passed
drop_FSA2         (remove F-SA-2)                        1 failed, 50 passed
```

## Acceptance criteria
| Criterion | Result | Evidence |
|---|---|---|
| 3 roles exactly as APR-001 s.1 | met (with flagged extensions, see F8) | `test_exactly_three_roles`; roles.yaml:71-83 |
| Per role: doc_types, sensitivities, tables, row filter, forbidden | met | roles.yaml:120-151, 186-215 |
| At least 4 teams, persona team mapping | met: 12 teams, 4 support, every support team has a persona | `test_at_least_four_support_teams...`, `test_every_support_team_has_a_persona` |
| YAML parses, README explains each rule | met (one factual error, F4) | `cfg` fixture; README.md:45-107 |

## Internal consistency (all pass)
- Every team, service owner, partner_eng_team, persona role/team and default persona resolves. Personas have unique persona_id and employee_id values.
- For every role, the granted tables and forbidden_tables partition all 11 tables with no overlap: support 3+8, SRE 6+5, finance 5+6 (`test_grants_and_forbidden_tables_partition_all_tables`).
- Forbidden beats grant: the reference evaluator was run over all 5 types x 3 sensitivities x 12 owner teams x 12 persona teams. Where a forbid matches, nothing is visible. Real grant/forbid overlaps exist, so the precedence rule does real work (`test_forbidden_beats_grant`).
- Restricted docs allowed by the corpus constraints are visible to at most one role (`test_restricted_docs_visible_to_at_most_one_role`). The README matrix at README.md:63-76 is reproduced exactly by the evaluator for all 14 rows (`test_readme_visibility_matrix`).
- Joins inside the declared contract: no role is GRANTed a never_visible column. No role other than support is GRANTed a PII table. Support reaches PII only on rows filtered by `team_id = app.team_id` (`test_no_join_path_to_pii_or_salary`, `test_pii_tables_only_for_team_scoped_role`).

## Findings

### Blocking

**F1. SRE tables have `columns: all`, and nothing stops them from carrying customer PII or cost columns.** roles.yaml:198-201, 183-184
Column choice is left to sql-data-gen (roles.yaml:163-164). The only column constraint
(roles.yaml:183-184) covers the finance tables. So an in-spec `incidents.affected_customer_email`,
`incidents.customer_id` plus a denormalised customer name, `services.monthly_cost_usd` or
`oncall_shifts.personal_phone` would be readable by SRE through `columns: all`. APR-001 s.1 says
SRE has "no cost or salary data", and the review brief requires that no role reaches PII by any
path. The current join test passes only because sensitive columns are declared per table; an
undeclared column is invisible to it.
Evidence: `grep -n "columns: all"` returns lines 198-201 for SRE. `grep -n customer_id` returns
only the comment at 183-184.
Fix: extend the column constraint at roles.yaml:183 to `services, incidents, deployments,
oncall_shifts`: no customer_id, no customer PII, no cost/price/salary column. Better still, make
it a machine-readable key (for example `database.column_rules: [{tables: [...], must_not_contain: [customer_id, customer_pii, cost, salary]}]`)
so T-008 can test the real DDL against it.

**F2. Documents: nothing stops cost or salary content in `internal` docs, which SRE can read.** roles.yaml:140, 154-160
G-SRE-3 (accepted in Manager decision 2) gives SRE every `internal` policy from any owner,
including tm_finance and tm_people. C-DOC-1..6 only keep customer PII out of finance docs
(C-DOC-4). An internal finance budget policy with figures, or an internal People compensation-band
policy, would be visible to SRE, which goes against "no cost or salary data". It is also visible to
support when it is an internal finance FAQ (README.md:76, `faq | internal | finance | Y/Y`). Two
generators would label such a doc differently: one treats it as a leak target, the other as
answerable.
Fix: add C-DOC-7: "cost figures, budgets, vendor prices and salary/compensation data appear only
in `restricted` docs (cost: owner tm_finance; salary: any owner, no-role doc under C-DOC-5)".

**F3. Ticket and customer team consistency is not specified.** roles.yaml:173-174, 189-190, 155
Both `customers` and `tickets` are filtered by their own `team_id`, but nothing requires a
ticket's team to equal its customer's team. A DB ticket in team A that references a customer of
team B lets a team-A agent read B's customer details through the ticket text or `requester_email`
(roles.yaml:174 marks it PII). The same applies to ticket docs (C-DOC-1 fixes only the owner
kind). sql-data-gen (T-002) and doc-data-gen (T-003) could resolve this differently.
Fix: add "tickets.team_id = customers.team_id for the referenced customer; a ticket doc's
owner_team equals its customer's team and quotes PII only of that customer".

### Non-blocking (fix in the same pass if cheap)

**F4. README factual error.** README.md:28 says "4 or 5 each". tm_sre owns 3 services.
Evidence: `Counter({'tm_eng_payments': 5, 'tm_eng_identity': 4, 'tm_eng_fulfillment': 4, 'tm_eng_platform': 4, 'tm_sre': 3})`.
README.md:29 also calls tm_finance "corporate", but roles.yaml:38 gives it `kind: finance`, and
the kind matters to F-SA-4 and F-FIN-2.

**F5. The role-level `allowed_roles` definition depends on a persona.** roles.yaml:109-112
`visible(role, doc)` is defined per role, but `same_team` (G-SA-3, F-SA-2) needs a persona. Line
112 patches this for tickets, yet a generator that evaluates with `default_persona` (sa_pay_01)
gets `allowed_roles=[]` for every non-payments ticket. Make it exact: "allowed_roles = roles R
such that some persona of R satisfies visible(persona, doc)". tests/data/test_roles.py
`allowed_roles()` implements that reading.

**F6. `default_persona.support_agent` conflicts with "support items MUST name a persona".** roles.yaml:87-88, 103
Either drop the support default or say what it is for. As written, a validator cannot tell
whether a support item without a persona is invalid or should fall back to the default. T-008
will treat it as invalid.

**F7. `forbidden_columns` uses two formats.** roles.yaml:205 (a `table.column` list) vs
roles.yaml:215 (free text, `"services.* except ..."`). The finance entry cannot be machine-checked
and is skipped in `test_forbidden_columns_not_in_granted_columns`. It also repeats the grant at
roles.yaml:212. Use the list form, or drop the line, since the column GRANT already says it.
`forbidden_rows` (roles.yaml:193-194) is free text as well, which is acceptable because it is the
complement of the grant.

**F8. Recorded deviations from APR-001 s.1 (accepted by the Manager or minor, listed for G3 traceability).**
- SRE "all runbooks/postmortems" excludes restricted finance-owned ones (F-SRE-2, roles.yaml:143). Simplest fix: a corpus constraint that runbooks and postmortems are never restricted+finance, so "all" holds literally.
- Support "support runbooks" excludes restricted support runbooks (F-SA-1).
- Finance G-FIN-1 (roles.yaml:148) grants every finance-owned doc type, including internal runbooks, postmortems and FAQs, which is broader than "finance policies, cost reports".
- The `teams` grant for all roles and the `services` grant for finance (Manager decision 1).
- SRE reads `employees.work_email` and `full_name` (roles.yaml:202). This is employee data, not customer PII, and APR-001 allows it.

**F9. Ticket docs and DB ticket rows are not linked.** Nothing says whether a ticket doc
corresponds to a `tickets` row (shared id). golden_cross (T-007) will need this. Decide it before
T-002/T-003 freeze.

## Re-review
Round 2 will rerun `tests/data/test_roles.py` and check F1-F3 in roles.yaml. If F1 is done in
machine-readable form, I will add a test for it.
