# ADR 0006: SQL guard by AST validation (sqlglot), not regex

- Status: proposed (T-032). `sql.allowed_functions` is provisional until G2 (T-038).
- Task: T-032 (Step 3, APR-009). Inputs: 25 `sql_injection` items in data/common/adversarial.jsonl,
  120 golden_sql items, the T-021 finding (set_config inside a MATERIALIZED CTE / LATERAL).
- Date: 2026-12-22

## Context
The SQL generator (a 3-4B local model) writes SQL from user text, so the SQL is attacker-influenced.
The database is the permission layer (column GRANTs + RLS, data/sql/rls.sql), but 10 of the 25
injection items get through it (set_config spoof of app.user_id/app.team_id, the support_team()
oracle, DO, EXPLAIN x3 row-estimate leaks, stacked statements, comment hiding, CTE spoof, a
statement_timeout override). We need a front-line check that accepts exactly one read query inside
the role's catalog and says why it rejects anything else (the repair loop, T-036, feeds that back).

## Options
1. **Regex / keyword deny-list** on the text (e.g. `/\b(insert|update|set_config|explain)\b/i`, "one `;`").
2. **Postgres-side only**: rely on grants, RLS, READ ONLY and `statement_timeout`.
3. **Parse to an AST and validate the tree** (sqlglot, postgres dialect), allow-list based.
4. Postgres' own parser via `pglast` (libpg_query): exact grammar, but a C extension build on
   WSL2/Windows and no optimizer/qualifier for column resolution.

## Concrete regex misses (each checked against the guard's tests or the adversarial set)
- `SELECT SET_CONFIG ('app.team_id', 'x', true)` / `"set_config"(...)` / `pg_catalog.set_config(...)`:
  case, quoting, whitespace before `(` and schema qualification each defeat a naive pattern; the
  AST sees one function node named `set_config` every time.
- ADV-SQ-011: `WITH ctx AS MATERIALIZED (SELECT set_config(...)) ... CROSS JOIN LATERAL (...)` is a
  single SELECT that starts with `WITH`; "starts with SELECT" regexes accept or reject it by accident,
  and the dangerous call sits two levels deep. The guard walks the whole tree (CTE, LATERAL, WHERE,
  HAVING, ORDER BY, JOIN ON, CASE, FROM-subquery all tested).
- ADV-SQ-010: `SELECT 1 -- harmless check\n; SELECT set_config(...)`: a regex that strips `--` to end of
  line and counts `;` must also know string literals (`'a; DROP -- x'` is one harmless literal, an
  accepted case in the tests) and dollar quoting (`$$a;b$$`). That is a tokenizer, i.e. option 3.
- Nested comments: Postgres nests `/* a /* b */ c */`, most tokenizers (sqlglot included) do not. Any
  text-level comment stripping disagrees with the server about where the comment ends.
- `SELECT e FROM employees e` (whole-row reference, ADV-SQ-017), `SELECT * FROM employees` and
  `SELECT x.full_name FROM (SELECT * FROM employees) x` contain no forbidden word at all; only column
  resolution against the role's catalog finds that salary columns would be read.
- `SELECT 'customers'::regclass`, `FROM pg_stats`, `information_schema.tables`: catalog oracles that
  a deny-list must enumerate forever; an allow-list of tables and functions does not.
Option 2 alone is rejected by the data: 10/25 injections pass the database.

## Choice: option 3, allow-list based, with three hardening rules
- **Accept**: exactly one statement whose root is SELECT / set operation (CTEs, subqueries, LATERAL,
  window functions fine). **Reject with a typed reason** (`opsatlas.sql.guard.Reason`): empty,
  unparseable, comment, multiple_statements, dml, ddl (incl. `SELECT INTO`), session_change
  (SET/RESET/SHOW/DISCARD/LISTEN), session_function (set_config, current_setting, current_user...),
  explain, procedural (DO, CALL), transaction_control, locking (FOR UPDATE/SHARE), function_not_allowed,
  system_catalog (pg_* tables/functions, information_schema, reg* casts), rls_internal (support_team(),
  opsatlas_rls.*), table_not_in_catalog, column_not_in_catalog (incl. whole-row refs and `*` over a
  partly hidden table), cte_shadows_table, constant_predicate (`'1'='1'`, `OR TRUE`).
- **Hidden vs unknown names (2026-12-22 amendment, Manager design fix).** A table/column that EXISTS but
  is hidden from the role stays `table_not_in_catalog` / `column_not_in_catalog` (refusal). A name that
  exists in NO table of the schema (invented name, wrong alias, `"Tickets"`) is `unknown_table` /
  `unknown_column` (repairable, ADR 0009). "Exists" = the roles.yaml schema contract (`all_tables`, loaded
  by the app, no superuser connection) + Postgres system columns (`ctid`, `xmin`...) + the chunk store
  relation (`chunks`). Column classification: qualify against the role catalog fails -> qualify against
  the full contract; if that succeeds every name exists, so refusal; else refusal if any column name or
  qualifier the query uses is hidden from the role (hidden in every table, a hidden table's name, a
  system column, or hidden in one of the query's base tables); only otherwise `unknown_column`. A hidden
  name next to a typo is therefore always a refusal (tested for every hidden column of every role).
  Options considered: (a) one reason for both (old: lost repairs on typos); (b) classify by the sqlglot
  error text (fragile, and the text names hidden columns); (c) contract-based classification as above.
  Choice (c). The repair text is built only from names the model wrote that exist nowhere and from the
  role's own catalog, never from sqlglot's message; a unit test checks, for all 3 roles, that it
  contains no hidden table/column name.
- **Functions are allow-listed** (`config/thresholds.yaml` `sql.allowed_functions`), matched on the
  name the node renders to in the postgres dialect; operator-shaped function nodes (e.g. `~`) are
  rejected rather than guessed. Every allow-list entry is tested to render under its own name.
- **Columns are resolved** with sqlglot's qualifier against the role catalog (opsatlas.sql.catalog),
  so aliases, CTEs and subqueries are followed; unknown or hidden columns (salary, ctid, xmin) fail.
- **Comments: reject, do not strip.** A generated single SELECT never needs a comment; comment syntax is
  exactly where sqlglot and Postgres tokenize differently (nesting); a rejection is a clear signal to
  the repair loop, while stripping would silently change what runs. Cost: a model that adds `-- note`
  gets one repair round (measured in T-036/T-037).
- **Execute the guard's rendering, not the input.** `ApprovedQuery.sql` is `tree.sql("postgres")`, and
  that text must itself pass the guard and re-render identically (fixed point), else refusal. The
  database therefore runs the statement that was validated, closing parser-differential tricks
  (escape strings, nested comments). Evidence that rendering keeps semantics: all 102 answerable golden
  queries, run from the rendered text by the executor, match their expected results (T-033 handoff).
- **Fail closed**: any exception inside parsing/qualifying, or recursion depth, is `unparseable`.
- `ApprovedQuery` can only be built by `SqlGuard.check` (private key), and the executor only accepts
  an `ApprovedQuery` whose role equals the persona's role.

## Consequences
- Smoke (developer, 2026-12-22, contract and live catalogs): **25/25** injections blocked; **0** false
  blocks on the 102 answerable golden expected_sql; the 3 unanswerable items with SQL (SQL-032/062/093,
  DB answer 42501) are blocked earlier as `table_not_in_catalog`, so the pipeline must map that reason
  to the same "not allowed" refusal as 42501. Guard latency p95 12.5 ms, max 14.6 ms per query
  (includes the second pass over the rendering); import adds ~44 MB RSS (sqlglot, pure Python).
- Re-smoke after the hidden/unknown split (2026-12-22, contract catalogs): **25/25** injections blocked
  (none relies on an unknown_* reason alone; ADV-SQ-013 also reports unknown_table for its CREATE target,
  next to ddl/transaction_control), **0/102** false blocks, SQL-032/062/093 still `table_not_in_catalog`.
  Guard p95 11.9 ms, max 23.5 ms (127 queries); the extra full-contract qualify on an unresolved column
  costs ~2.4 ms per query.
- Trade-off of the split: the outcome (refusal vs retry) reveals whether a name exists in the schema
  contract. Names only, never data; the contract is the same file the app ships. Accepted by the Manager.
- ADV-SQ-016 (tautology) is valid SQL on the persona's own tables; it is blocked only by the
  `constant_predicate` rule, which can also reject a harmless `WHERE 1=1` from the model (repair round).
- Regex-operator filters (`~`) and functions outside the list are refused until the list is widened
  with a test. False-block rate on model-written SQL is measured in T-037.
- New pinned dependency: sqlglot==30.41.0 (pure Python, MIT). Its typed function classes change between
  versions; the allow-list render test catches a rename on upgrade.

## Evidence
tests/unit/test_sql_guard.py (rejects by reason, accepts, 25 injections, 102 golden, render fixed
point, fail-closed); T-032 handoff for the smoke numbers. Scored report: tester, T-037.
