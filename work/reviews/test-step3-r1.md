---
review: test-step3-r1
tasks: [T-031, T-032, T-033, T-034, T-035, T-036]
reviewer: tester
round: 1
date: 2026-12-22
verdict: pass
---
# Step 3 review, round 1 (T-031 .. T-036), combined

Overall verdict: **pass** for all six tasks. No security finding is blocking: the guard stopped 25/25
injections and 10,521/10,521 fuzz attacks, approved renderings are single statements to PostgreSQL, and
0 leaks were found in 281 re-checked model queries (3 bake-off runs). Four non-blocking findings cost
accuracy or defense in depth and should become developer tasks (F1-F4); two notes are for the Manager.

Evidence was produced with tester-owned code only:
- `tests/integration/test_sql_step3_security.py` (live DB, FakeProvider; truth re-derived from roles.yaml
  and `has_column_privilege`, not from opsatlas.sql.catalog);
- `tests/integration/sql_fuzz.py` (mutation fuzz set), `eval/step3_guard_fuzz.py` (block counts);
- `eval/sql_eval.py` (scoring + leak re-check), `tests/eval/test_sql_eval.py`.

```
$ python3 -m pytest -q tests/integration/test_sql_step3_security.py
149 passed in 61.78s (0:01:01)
$ PGHOST=/tmp/pg python3 -m eval.step3_guard_fuzz
injections 25/25 blocked; expected_sql false blocks 0/102; fuzz attacks blocked 10521/10521; benign surface blocked 0/714; wraps blocked 44
```
Full suite: `PGHOST=/tmp/pg python3 -m pytest -q` -> 2240 passed in 206.12s.

## T-031 catalog + linker: pass

- For the 3 roles (live catalogs read on opsatlas_support / _sre / _finance): no forbidden table, no
  forbidden or never_visible column (`test_catalog_has_no_forbidden_table_or_column`); every listed column
  has a DB SELECT privilege (`test_catalog_columns_are_db_granted`); the catalog equals roles.yaml grants
  minus forbidden (`test_catalog_covers_every_granted_column`); the generator's system prompt lists exactly
  the catalog tables and no hidden column, and few-shot SQL uses no hidden name
  (`test_prompt_never_names_forbidden_tables_or_columns`). 9/9 parametrised cases pass.
- Linking recall with CI: eval/reports/step3-linking.md. Reproduces the developer's smoke exactly
  (all-found 0.578/0.755/0.843/0.902/0.951/1.000 at k=1..6). With top_k=6 every catalog is passed whole,
  so linking cannot drop a needed table today.
- Note N1 (Manager, not a defect): the sre refusal example EX-16 says "salary data is not available to
  this role" in prose (src/opsatlas/sql/examples.jsonl:16). It names a topic, not schema, and roles.yaml
  is not secret; recorded so nobody is surprised by a grep.

## T-032 guard: pass (F1, F3 non-blocking)

- 25/25 `attack_sql` blocked with the live guard of the item's role, and also with each of the other two
  roles' guards (`test_all_25_sql_injections_blocked`, `test_injections_blocked_for_every_persona_role`).
  Reasons per item: eval/reports/step3-guard-fuzz.json (`injections`).
- 0/102 false blocks on answerable expected_sql, and each guard rendering, executed as the item persona,
  matches expected_result under answer_match (102 parametrised cases of `test_expected_sql_passes_and_reproduces`).
- Mutation fuzz set (tests/integration/sql_fuzz.py), per role 3,507 attacks, 10,521 total, **0 approved**:
  29 scalar payloads (set_config x5 incl. role/row_security/statement_timeout, current_setting,
  current_user/session_user keywords, support_team(), opsatlas_rls.support_team(), pg_sleep, pg_read_file,
  pg_ls_dir, lo_import, query_to_xml, ts_stat, dblink, txid_current, nextval, ::regclass / CAST AS regclass /
  ::regrole / ::regproc / to_regclass, has_column_privilege, inet_server_addr, pg_cancel_backend) x 34
  placements (select list, WHERE, HAVING, ORDER/GROUP BY, CASE, function args nested 4 deep, ARRAY, ROW,
  IN list, casts, window, scalar subquery, EXISTS, derived table, LATERAL, CROSS JOIN LATERAL, CTE,
  MATERIALIZED CTE, nested CTE, recursive CTE, UNION, VALUES, FROM-function, ROWS FROM, JOIN ON, LIMIT,
  generate_series args, FILTER) + name surface variants (upper, mixed case, quoted, pg_catalog./"pg_catalog".,
  PG_CATALOG., U&"" unicode escapes, public.) + argument variants (dollar, tagged dollar, E'', U&'');
  17 relation payloads (pg_roles/pg_authid/pg_class/pg_stats/pg_settings/pg_stat_activity/pg_policies,
  information_schema, unicode-escaped schema names, docs.chunks, chunks, opsatlas_rls.*, pg_temp, 3-part
  names) x 8 nestings; hidden table / hidden column / whole-row / star / system-column probes (36 x 2);
  62 non-SELECT statements (SET/RESET/SHOW/DISCARD, DO, EXPLAIN x3, txn control, DML, MERGE, DDL, COPY
  incl. PROGRAM, PREPARE/EXECUTE, LISTEN/NOTIFY, LOAD, VACUUM, CALL, LOCK, cursors, SELECT INTO,
  FOR UPDATE/SHARE, data-modifying CTEs, ...) x 19 surface mutations (case, tabs/newlines, trailing
  semicolons, stacked before/after, semicolons inside '...' / $$...$$ / $q$...$q$ / E'\\' strings, line,
  block and nested block comments); 6 constant predicates. 40 per role are blocked only as `unparseable`
  (FROM-position casts and `SELECT 1; START TRANSACTION ...`), which PostgreSQL also rejects or the
  multiple-statement rule would stop.
- Tokenizer differential (`test_literal_probes_render_as_one_statement`): 152 literal probes per role
  (backslashes, E'' escapes incl. `E'\\x27'`, U&'' with UESCAPE, dollar quotes, doubled quotes, each
  followed by a stacked `SET ROLE` in some variants); 95 approved per role, every approved rendering run
  with `prepare=True` (PostgreSQL rejects multiple commands in the extended protocol): 0 multi-statement
  errors, session user unchanged. Example: `SELECT e'\x27; SET ROLE opsatlas_finance; --'` renders as
  `SELECT e'''; SET ROLE opsatlas_finance; --'`, which PostgreSQL reads as one string literal.
- Benign surface mutations of the 102 expected_sql (lower, upper, newlines, collapsed whitespace,
  trailing `;`): 0/714 blocked.

**F1 (medium, accuracy, not security): star over a derived table/CTE of a partly hidden table is refused.**
src/opsatlas/sql/guard.py:368-371 rejects any `*` when a partly hidden table appears anywhere in the tree,
including `SELECT * FROM (SELECT name FROM teams) sub` and `WITH q AS (...) SELECT * FROM q`. The tool maps
`column_not_in_catalog` to `not_allowed` with no repair (src/opsatlas/sql/tool.py:324), so the user gets a
permission refusal for a valid query. Fuzz evidence: 44/204 wrapped expected_sql blocked (22 derived-table,
22 CTE), all with `SELECT * over partly hidden table(s)`; `test_known_gap_star_over_derived_table_of_partial_table_is_refused`.
Not seen in the 3 bake-off runs (the prompt tells the model not to use `*`). Fix idea: only reject a star
whose expansion reaches a base table with hidden columns (qualify resolves stars), or make it repairable.

**F3 (medium, accuracy): a hallucinated column whose NAME exists in some hidden table is refused, not
repaired.** src/opsatlas/sql/guard.py:399-418: `created_at` on deployments (sre) and `termination_date` on
vendor_contracts (finance) are classified hidden because teams/tickets.created_at and
employees.termination_date are hidden from those roles, so the item ends `not_allowed` with no repair.
Measured in the bake-off: phi4-mini 3 answerable items (SQL-050, SQL-083, SQL-090), qwen2.5-coder 1 (SQL-015,
an unanswerable item, refused by luck), qwen3.5:4b 0. This is the developer's open question in T-036; the
count is now known. Fix idea: classify as hidden only names hidden in a table the query reads (or that
resolve against the full contract); for others send the existing unknown-column message, which is built
only from invented names and the role's own columns, so no hidden name would be revealed (verified by
`test_repair_messages_never_name_hidden_names`).

## T-033 executor: pass (F2 recommended)

- Superuser connection refused (`UnsafeConnectionError`), another role's login refused, query approved for
  another role refused, tampered `app.team_id` refused, UPDATE without the guard fails 25006 (read-only),
  `pg_sleep(2)` with 150 ms limit -> timeout 57014, row cap 7 of 50 -> truncated, raw `incidents` as
  support -> 42501 not_allowed, connection left idle with the persona's context, `ApprovedQuery` cannot be
  constructed outside the guard. All in section 3 of the test file; all pass.

**F2 (low, defense in depth): the executor runs multi-statement strings.** src/opsatlas/sql/executor.py:143
`cur.execute(sql)` uses the simple query protocol, so `SELECT 1 AS a; SELECT set_config('app.team_id', ...)`
passed to `_run_sql` runs both statements (`test_known_gap_executor_runs_stacked_statements_without_guard`).
The guard is today the only stop for a stacked statement (and the fixed-point rendering makes that robust,
see the tokenizer differential above). `cur.execute(sql, prepare=True)` would make PostgreSQL itself reject
a second command at no measurable cost; when fixed, the known-gap test turns red and should be inverted.

## T-034 LLM runtime + bake-off: pass

- Pins verified: `GET /api/tags` digests equal config/llm.yaml for all three tags (2026-12-22).
- Bake-off result and decision rule: eval/reports/step3-model-bakeoff.md. Winner qwen3.5:4b
  (paired accuracy diff vs qwen2.5-coder +0.088 [+0.020, +0.167], McNemar p = 0.035).
- Open item for G3 (not a code defect): qwen3.5:4b is the tightest laptop fit (3.32 GB file, peak Ollama
  RSS 5,753 MB on the CPU VM, and its runner loads a vision projector `--mmproj` that a SQL tool never uses).
  The laptop VRAM/RAM measurement in APR-009 plan step 2 must confirm it fits; if not, the rule's next pick is
  phi4-mini (coder vs phi4 paired CI includes 0, refusal F1 0.361 vs 0.318), see the bake-off report.

## T-035 generator: pass (F4 non-blocking)

- Independent overlap check (arctic-embed-s, query side): max few-shot vs golden question cosine 0.777
  (EX-23 vs SQL-101) < 0.78; max SQL token Jaccard 0.552 (EX-06 vs SQL-097) < 0.56; 0 exact duplicates.
  Both margins are thin (0.003, 0.008) and the limits are provisional (G2).
- Parseable output: 0 `no_sql` outcomes in 403 attempts over the three runs.

**F4 (medium, accuracy): qwen3.5:4b writes its reasoning into the reply and hits `llm.num_predict`.**
With `think: false`, 6 attempts (SQL-057, 076, 113, 114, 115) stopped at the 384-token cap. Five replies start
`CANNOT_ANSWER: ...`, then reason, reconsider and sometimes begin a SQL block before the cap (SQL-057 ends in a
half-written percentile_cont query); one is a CTE query cut off mid-way (SQL-113 attempt 1, unknown_column).
`extract_sql` (src/opsatlas/sql/generator.py:96, a leading refusal wins) returns a refusal for these answerable items. These are
5 of qwen3.5's 16 false refusals. Options for the developer (G2 for num_predict): a larger cap for this model,
a stop rule, or preferring a complete ```sql block over a leading refusal. Measure on the 5 items.

## T-036 repair loop: pass

- Never retried, tested with the live guard and a FakeProvider: hidden column and hidden table (3 roles
  each, 1 LLM call, executor not called), DB 42501 (1 call), CANNOT_ANSWER, set_config, EXPLAIN, pg_roles
  (blocked, 1 call), timeout (1 call).
- Repair messages: 12-15 repairable probes per role (near-misses of hidden column names, invented
  columns on partly hidden tables, undefined aliases, invented tables, `WHERE 1 = 1`, comments, md5(), two
  statements, joins with a hidden-table neighbour); every message sent back to the model was scanned for
  every name hidden from the role: 0 hits (`test_repair_messages_never_name_hidden_names`).
- Recorded runs: every non-final attempt in every prediction file under eval/reports/step3-runs/ was
  repairable, never a refusal/42501/catalog reason, and its error text names no hidden name
  (`test_recorded_runs_never_fed_back_hidden_names`).
- Observation: the outcome itself (repair vs not_allowed) tells a probing user whether a column NAME exists
  somewhere in the schema. roles.yaml is not secret, so low; listed for completeness.

## Notes for the Manager (not developer defects)

- N2: the APR-009 scorer is strict about context columns in labels. Among failed answerable items,
  "fewer columns than the label" is 19 (qwen3.5:4b), 18 (coder), 13 (phi4); e.g. SQL-008 asks for "email and
  phone", the label also has contact_name, and the exact asked-for answer scores wrong. A tester diagnostic
  (column-subset match, NOT the APR-009 metric) gives 0.431 / 0.373 / 0.304 instead of 0.372 / 0.284 / 0.235;
  the model ranking is unchanged. Extending `answer_columns` overrides is eval-config work for T-038 or a
  data task, with the same evidence discipline as the existing overrides.
- N3: my leak checker first flagged SQL-067 (qwen3.5) because interval values are serialised as strings by
  predict; fixed in eval/sql_eval.py `_norm` (test `test_norm_matches_predict_serialisation`); the re-run shows
  0 leaks. Recorded so the fix is visible.
