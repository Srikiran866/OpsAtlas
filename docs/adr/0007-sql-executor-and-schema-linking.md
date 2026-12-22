# ADR 0007: Role catalog, schema linking and the safe SQL executor

- Status: proposed (T-031, T-033). `sql.linker_top_k`, `sql.linker_keyword_weight`,
  `sql.statement_timeout_ms`, `sql.row_cap` are provisional until G2 (T-038).
- Date: 2026-12-22

## 1. Role catalog (T-031)
Options: (a) roles.yaml allow-lists only; (b) the database's view only (information_schema as the
role's login, which lists only granted columns); (c) the intersection of both.
**Choice (c).** Either source alone can be wrong (a typo in roles.yaml, an accidental GRANT); the
intersection is never wider than either. Grants roles.yaml lists but the DB does not show are kept in
`Catalog.missing` (0 for all 3 roles on the live DB). The catalog is read on the persona's own login
(checked: `current_user` must equal the role's login), never as the owner. Table comments come from
`COMMENT ON TABLE`; there are no column comments in data/sql/schema.sql today.

## 2. Schema linking (T-031)
Options: (a) send the whole catalog; (b) dense similarity (arctic-embed-s, the approved embedder,
APR-006) between question and a table document (name, comment, column names); (c) keyword overlap
(table-name terms weight 2, column terms weight 1, max-normalised); (d) b + c fused.
**Choice (d)**, score = cosine + w * keyword, and **top_k = 6 (whole catalog) for now**. Developer
smoke on the 102 answerable golden items (expected tables parsed from expected_sql):

| k | 1 | 2 | 3 | 4 | 5 | 6 |
|---|---|---|---|---|---|---|
| mean table recall (w=0.5) | 0.729 | 0.868 | 0.917 | 0.951 | 0.979 | 1.000 |
| all tables found (w=0.5) | 0.578 | 0.755 | 0.843 | 0.902 | 0.951 | 1.000 |
| all tables found (w=0, dense only) | 0.539 | 0.716 | 0.824 | 0.873 | 0.951 | 1.000 |

The misses are mostly lookup tables in joins (teams, services). Catalogs hold 3/5/6 tables and render
to 264/295/448 WordPiece tokens, so the whole catalog is cheap; the ranking still orders the tables
for the prompt and becomes a filter if the schema grows. w in {0.25, 0.5, 1.0} gives identical recall.
Linker latency p95 7 ms (one query embedding); RSS with the model loaded 318 MB (the same model the
document search already loads).

## 3. Executor (T-033)
Decisions and alternatives:
- **Connection**: the persona session from opsatlas.store.session (login role, app.user_id/team_id).
  The executor re-checks inside its own transaction: not superuser / BYPASSRLS (by membership), login
  equals the persona's login role, app.user_id/app.team_id equal the persona's values, transaction is
  read-only; otherwise `UnsafeConnectionError` and nothing runs. Alternative "trust the caller" rejected:
  a superuser connection would bypass RLS silently.
- **Transaction**: `BEGIN; SET TRANSACTION READ ONLY;` then `set_config('statement_timeout', ..., true)`
  and `set_config('search_path', 'public', true)` (transaction-local), always rolled back
  (`force_rollback`). The login roles are also `default_transaction_read_only` (rls.sql): two layers.
- **Limits**: statement_timeout 2000 ms (golden p95 5.5 ms, max 15.7 ms; role default 5 s);
  row cap 100 with `fetchmany(cap + 1)` and a `truncated` flag rather than wrapping the SQL in
  `LIMIT` (wrapping would change ORDER BY/LIMIT semantics of the model's query and the text the
  guard approved). Golden max result is 17 rows.
- **Typed results**: ok, no_data (0 rows), not_allowed (42501), timeout (57014), error (any other
  SQLSTATE, message kept for the repair loop). Programming errors (wrong role, open transaction, closed
  connection, unsafe connection) raise instead of returning a result.

## Consequences
- The guard rejects forbidden tables before the DB sees them; the 42501 path stays as defense in depth
  (tested with a deliberately wrong catalog).
- Smoke: 102/102 answerable golden queries, guard-rendered and executed per persona, match the
  expected results (eval/answer_match.py); p50 1.83 ms, p95 5.52 ms, max 15.7 ms over 306 runs.

## Evidence
tests/unit/test_sql_catalog.py, test_sql_linker.py, test_sql_executor.py; T-031 / T-033 handoffs.
The tester's scored linking and executor reports replace the developer smoke as threshold evidence.

## Addendum 2026-12-22: review test-step3-r1 F2, multi-statement strings (developer)
Context: `cur.execute(sql)` used the simple query protocol, which runs every statement in a string; the
guard (exactly one statement, fixed-point rendering) was the only stop.
Options: (a) keep relying on the guard; (b) split/inspect the string again in the executor; (c) send
the text through the extended query protocol, where PostgreSQL itself refuses more than one command.
Choice: (c), `cur.execute(sql, prepare=True)`. It is an independent check by the server's own parser,
needs no SQL parsing in the executor, and `%` in the SQL is not treated as a placeholder (no params).
Consequence: a stacked string reaching `_run_sql` returns `error` with SQLSTATE 42601 ("cannot insert
multiple commands into a prepared statement") and nothing runs; psycopg keeps up to 100 prepared
statements per connection (its default cache), released when the connection closes.
Evidence: tests/unit/test_sql_executor.py (`test_multi_statement_string_is_rejected_by_postgres`: 42601,
`app.team_id` unchanged, session reusable; `%` literal; repeated text). Cost, 102 answerable golden
expected_sql x 3 runs per mode on the persona sessions: simple protocol p50 1.05 / p95 4.81 ms, prepared
p50 1.19 / p95 4.98 ms (+0.14 ms p50). The tester's
`test_known_gap_executor_runs_stacked_statements_without_guard` now fails as the review predicted and
should be inverted.
