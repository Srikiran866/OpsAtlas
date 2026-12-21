---
task: T-001
round: 2
reviewer: tester
date: 2026-12-21
verdict: pass
---
# Review of T-001 (data/common/roles.yaml, data/common/README.md), round 2 (final)

## Verdict: `pass`

All nine round-1 findings are resolved. The three blocking leak-contract gaps (F1-F3) are now
machine-readable rules, and they hold against data/sql/schema.sql and the live database. No
permission leak was found: every `opsatlas_*` login's effective column privileges equal the
yaml allow-lists exactly. One non-blocking follow-up remains (N1: a name-pattern gap for future
columns). It does not affect the current schema or data, and it is pinned by a strict xfail test.

## What was run

```
$ python3 -m pytest tests/data/test_roles.py -q -p no:cacheprovider
105 passed, 3 xfailed in 0.61s

$ python3 -m pytest tests/data/test_roles.py -p no:cacheprovider -rA -k db
... 11 passed, 94 deselected in 0.43s      # all DB-backed tests ran against -h /tmp/pg, none skipped

$ OPSATLAS_PGHOST=/nonexistent python3 -m pytest tests/data/test_roles.py -q -p no:cacheprovider
95 passed, 10 skipped in 6.24s            # DB tests skip cleanly when Postgres is unreachable
```
The 3 xfails are the strict xfail for N1 (below). Round 1 had 51 tests; the new ones are at
tests/data/test_roles.py:483-976.

### Mutation testing (harness /tmp/t001r2/mutate.py, outside the repo)
Each mutant runs a copy of the test module against mutated copies of roles.yaml, schema.sql or
the corpus manifest. DB mutants run inside a transaction that is always ROLLBACKed, the same
technique as data/sql/verify_rls.py PX-*. Nothing persistent was changed.
```
$ python3 -I /tmp/t001r2/mutate.py
44/44 mutants killed
```
Mutants by area (each killed by at least the named test):
- Column contract: a column added to schema.sql only (CREATE TABLE or ALTER TABLE ADD COLUMN), or a column dropped from the yaml only -> `test_yaml_columns_equal_schema_sql`.
- COL-1..5: salary granted to SRE; customer_id granted to finance (with COL-2 weakened); teams.cost_center granted to support; `except_columns` widened; cost class dropped from COL-1; a table dropped from COL-5; COL-4 removed; `monthly_cost_usd` in services DDL+yaml; `customer_id` in cost_records DDL+yaml -> `test_column_grant_rules_hold`, `test_column_ddl_rules_hold`, `test_column_rules_apr001_minimum`, `test_ddl_rules_cover_every_fully_granted_table`.
- column_classes: list not exhaustive, pattern removed, listed column not real.
- forbidden_columns: one missing, a granted column listed, a free-text entry -> `test_forbidden_columns_exact_complement`.
- C-DOC-7/8: either removed, scope note removed.
- C-LINK-1/2: C-LINK-2 removed, `required: false`, wrong reference, `unique: false`, wrong front-matter key, exception list removed, wrong doc, ref or hazard, non-reciprocal manifest pair, exception added to C-LINK-1.
- DB: column GRANT of salary to SRE; table GRANT of customers to finance; support's tickets grant narrowed; a GRANT to PUBLIC; a new granted column; INSERT granted; RLS disabled on tickets; linked ticket moved to another team; `postmortem_required` cleared; service owner changed -> `test_db_column_privileges_equal_yaml`, `test_db_no_write_privileges`, `test_db_rls_on_filtered_tables`, `test_db_c_link_1/2_*`.

## Round-1 findings

| # | Status | Evidence |
|---|---|---|
| F1 SRE `columns: all` could carry PII/cost | resolved | roles.yaml:216-262 lists explicit columns per table; every grant has an explicit list (roles.yaml:307-337). column_classes (268-280) and COL-1..5 (284-305) are machine-readable. Tests: `test_yaml_columns_equal_schema_sql` (11 tables), `test_column_grant_rules_hold[COL-1..3]`, `test_column_ddl_rules_hold[COL-4/5]` (against schema.sql, not only the yaml), `test_db_column_privileges_equal_yaml` x3. I also checked free text: 0 incident titles and 0 service descriptions contain a customer company_name; 0 incident titles look like an email or phone; `incidents.customer_impact` is boolean. |
| F2 cost/salary in internal docs | resolved | C-DOC-7 at roles.yaml:172-174, with a scope note. `test_c_doc_7_*` show that where C-DOC-7 puts figures, only finance (cost) or no role (salary) can see them. |
| F3 ticket/customer team | resolved | C-DOC-8 at roles.yaml:175. The DB enforces it with a composite FK (schema.sql tickets `FOREIGN KEY (customer_id, team_id)`). `test_db_c_link_1_rows_exist_same_team`: all 50 ticket docs' `db_ticket_id` exist with `tickets.team_id == owner_team`. |
| F4 README counts/kinds | resolved | README.md:28-32. |
| F5 allowed_roles per persona | resolved | roles.yaml:116-123, README.md:51-55. |
| F6 default support persona | resolved | roles.yaml:88-91, 105-109; README.md:42-47. |
| F7 forbidden_columns format | resolved | All three roles use a `table.column` list equal to the exact complement (`test_forbidden_columns_exact_complement` x3). |
| F8 deviations recorded | resolved | README.md:152-167 (8 items). |
| F9 doc-DB links | resolved | C-LINK-1/2 at roles.yaml:179-204, with the amendment's `unique_exceptions` (PM-2026-016 -> PM-001, PM-011). Tests: `test_link_rules_well_formed`, `test_c_link_2_unique_exceptions_well_formed` (reciprocal `near_duplicate_version` pair in the manifest, same owner), `test_link_uniqueness_with_declared_exceptions` (the only shared ref in the corpus is exactly the declared pair), `test_link_required_key_present` (50/50 tickets, 20/20 postmortems carry the key), `test_db_c_link_2_rows_exist_same_owner`. |

## New findings

### Non-blocking

**N1. customer_pii name patterns miss prefixed column names.** roles.yaml:271
`"^customer_(name|email|phone)"` and `"^contact_"` are anchored, so `affected_customer_email`
(the exact example from r1 F1), `primary_contact_phone` and `merchant_contact_email` are not
classed as customer PII. A future column with one of these names, added to both schema.sql and
the yaml, would pass COL-1/COL-4.
Evidence: the probe mutant `future_pii_col_both_sides` (column added to incidents in DDL, yaml
and the SRE grant) gave `94 passed, 11 deselected`, so it survived. The same happened with
`merchant_name`.
It does not block because the current schema has no such column, and the schema-equality and
live-privilege tests force any new column through an explicit yaml change, which gets a review.
It is pinned by `test_patterns_catch_prefixed_pii_columns` (tests/data/test_roles.py:627-634,
strict xfail; it will XPASS and must become a plain test once fixed).
Suggested fix for common-data-gen (a one-line follow-up task): drop the `^` on the customer
patterns, for example `"customer_(name|email|phone)"`, `"contact_"`, and consider
`"merchant_(name|email|phone)"`.

**N2. README "How to verify" is stale.** README.md:169-181 still says the tester should port
the ad hoc check in T-008. That check is now in tests/data/test_roles.py. Cosmetic.

**N3. The C-LINK must_match text checks are not automated.** The merchant name in the body, the
requester PII and the incident date (roles.yaml:187-188, 197) are free text and belong to the
T-003 verifier. This suite automates only the mechanical parts (row exists, team or owner
matches, postmortem_required).

## Notes
- Other agents changed data/docs and data/sql during this review (uncommitted corpus, manifest and
  seed.py edits, new data/sql/pinned_links.yaml). The results above are for the working tree at
  the time of the run. The DB fixture retries probes (3x) and queries (6x with backoff) and waits
  for all 11 tables and 3 roles to exist, so a reload in progress does not show up as a fail.
- Files changed by this review: tests/data/test_roles.py, work/reviews/test-T-001-r2.md.

## Follow-up 2026-12-21: N1 fix verified (no change to the r2 verdict)
common-data-gen unanchored the customer_pii patterns (`contact_`, `customer_(name|email|phone)`),
added `merchant_(name|email|phone)`, and unanchored customer_link (`customer_id$`, `company_name$`)
in data/common/roles.yaml:274,277.
- `test_patterns_catch_prefixed_pii_columns` is now a plain test (strict xfail removed), with
  `merchant_name` and `end_customer_phone` added. New: `test_patterns_catch_prefixed_customer_link_columns`
  and `test_customer_link_patterns_no_false_positive_on_schema` (tests/data/test_roles.py:631-654).
- False-positive review against data/sql/schema.sql (124 columns, 11 tables): every class's
  patterns hit exactly its listed columns, zero unlisted hits. customer_link hits only
  customers.customer_id, customers.company_name, tickets.customer_id; not customer_impact,
  contract_id, vendor_name. Residual risk (hypothetical, not in the schema): `company_name$`
  would class a future `vendor_company_name`, and `contact_` a future `vendor_contact_email` or
  `emergency_contact_phone`, as customer data. That over-classes (fail-safe: it blocks grants)
  but would fail COL-4 on vendor_contracts/employees and force a rename or an explicit exception.
- Mutation harness /tmp/t001r2/mutate.py re-run with 8 new N1 mutants (re-anchor each pattern,
  drop merchant_, over-broad `customer_` / `_id$`, and the two probe mutants that survived in r2,
  future affected_customer_email and merchant_name columns). Stale `^contact_` mutant updated.
  Result: `52/52 mutants killed`.
- `python3 -m pytest tests -q -p no:cacheprovider` -> `138 passed in 0.61s`
  (tests/data/test_roles.py alone: `114 passed in 1.64s`, DB tests ran, none skipped).
