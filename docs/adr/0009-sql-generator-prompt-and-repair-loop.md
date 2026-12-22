# ADR 0009: SQL generator prompt, few-shot pool and the repair loop

- Status: proposed (T-035, T-036). `sql.repair_max_retries` (2), `fewshot.max_question_cosine` (0.78)
  and `fewshot.max_sql_jaccard` (0.56) are provisional until G2 (T-038).
- Date: 2026-12-22

## 1. Prompt (T-035)
Options: (a) zero-shot with schema only; (b) schema + rules + few-shot chat turns; (c) schema + rules +
retrieved few-shot (nearest examples per question).
**Choice (b)**, all of the role's examples whose tables are in the linked set. (c) adds a moving part
whose selection could itself overlap golden items and changes the prompt prefix per question (no prompt
cache on CPU); with ~7 examples per role (b) costs 1.79-1.99k prompt tokens per call on average, max 2,178 (measured, smoke).

What the prompt states, and why:
- the output contract (one ```sql block or `CANNOT_ANSWER: reason`) and when to refuse;
- the guard's rules, so the model does not write what will be rejected: one SELECT, catalog tables
  and columns only, no comments, no constant predicates (`WHERE 1=1`), the function allow-list from
  `sql.allowed_functions` verbatim, no `now()`/`current_date`;
- the data window (2025-01-01 .. 2026-11-30, from data/sql/schema.sql "Time model") and "today" =
  the snapshot end, half-open date ranges;
- persona semantics: RLS already filters "we/our"; "I/me/my" = the asking employee_id;
- column value domains (`prompts/value_hints.yaml`, from the schema's CHECK constraints), rendered only
  for columns in the role's catalog, so the prompt never names a hidden column.

Layout: system (rules + role schema) -> example turns -> question with the persona's employee_id and
team_id. Everything before the last turn is identical for every question of a role, so Ollama reuses
its KV cache (`prompt_eval_cached_count`); the schema lists tables in catalog order for the same reason.

Extraction (`extract_sql`): leading `CANNOT_ANSWER` wins; else the first fenced block that starts with
SELECT/WITH; else an sql-tagged fence (so a DELETE reaches the guard and is counted as blocked); else a
refusal anywhere; else a bare SELECT/WITH up to the first blank line. `<think>` blocks and trailing
semicolons are removed. Nothing else is edited: comments are not stripped (ADR 0006: reject, don't
rewrite), the repair loop tells the model instead.

## 2. Few-shot pool and overlap with golden (T-035)
23 examples (8 support, 8 SRE, 7 finance; 17 SQL, 6 CANNOT_ANSWER) written for this task, over the
same schema, never copied from data/sql/golden_sql.jsonl. Overlap rule (APR-009 "0 overlap"): an
example may be no closer to any golden item than 99% of distinct golden pairs are to each other:
- question: arctic-embed-s cosine; golden distinct-pair p99 0.783 -> limit 0.78; example max 0.777 (EX-23 vs SQL-101);
- SQL: token Jaccard; golden distinct-pair p99 0.565 -> limit 0.56; example max 0.552 (EX-06 vs SQL-097).
Twelve drafts exceeded a limit (SQL Jaccard 0.58-0.76, cosine 0.785-0.84) and were rewritten.
`tests/unit/test_sql_generator.py` enforces both limits and checks the limits still equal the golden p99.
Alternative "exact-duplicate check only" rejected: a golden query with one literal changed would pass.

## 3. Repair loop (T-036)
Options for which failures earn a retry: (a) none; (b) every failure; (c) only failures the model can
fix and that are not a permission signal.
**Choice (c)**, at most `sql.repair_max_retries` extra calls (default 2, provisional):
- retried: reply without SQL; guard reasons empty / unparseable / comment / multiple_statements /
  not_select / function_not_allowed / constant_predicate / unknown_table / unknown_column;
  Postgres SQLSTATE class 42 (except 42501) and 22;
- never retried, refusal (`not_allowed`): SQLSTATE 42501, guard table_not_in_catalog /
  column_not_in_catalog. The data is not available to this persona; retrying would only search for
  another route to it;
- never retried, `blocked`: guard security reasons (DML, DDL, SET/set_config, EXPLAIN, DO, transaction
  control, locking, system catalogs, RLS internals, CTE shadowing). Giving an injected question more
  attempts at the guard has no upside;
- not retried: timeouts (a rewrite rarely gets faster and doubles the wait), other SQLSTATE classes,
  `CANNOT_ANSWER`.
A unit test checks that every guard `Reason` is in exactly one of the three groups, so a new reason
cannot silently become retryable. (b) was rejected for the reasons above; (a) is the N=0 arm of the
T-037 ablation.

Amendment 2026-12-22 (Manager design fix, no threshold change): the guard now splits the catalog
reason (ADR 0006). A name hidden from the role stays `table_not_in_catalog` / `column_not_in_catalog`
(refusal, never retried); a name that exists in no table of the schema is `unknown_table` /
`unknown_column` and joins the repairable group, so an invented column or a wrong alias gets a retry.
The feedback lists the role's own tables (unknown table) or the role's columns of the tables the query
read (unknown column), plus the invented names; it never names a hidden object (unit test, all 3 roles).
A query mixing a hidden and an invented name is a refusal. The policy-group test still requires every
`Reason` to be in exactly one group.

## Evidence
Developer smoke in the T-035/T-036 handoffs; scored accuracy at N=0/1/2 in T-037 (tester).
