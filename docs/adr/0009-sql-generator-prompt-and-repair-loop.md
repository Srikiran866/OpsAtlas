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

## Addendum 2026-12-22: post-refusal reasoning (review test-step3-r1 F4)

Context: in the bake-off qwen3.5:4b hit `num_predict` (384) on 6 attempts (SQL-057, 076, 113 x2, 114,
115): five replies start `CANNOT_ANSWER: ...`, then reason, reconsider and sometimes begin a query;
`extract_sql` let the leading refusal win. Thinking was really off (ADR 0008 addendum): the reasoning
is in the answer text.

Reply-length evidence (all attempts, eval/reports/step3-runs/*-n2.jsonl): qwen3.5:4b p50 60 / p95 186
tokens, longest uncapped reply 202, 6/130 at the cap; qwen2.5-coder p95 136, max 269; phi4-mini p95
178, max 375. With the old prompt and `num_predict` 1024 on the five F4 items (LLM only), SQL-076 still
ran to 1,024 tokens (150.9 s) without an answer, and two others ended in a refusal. A larger cap buys
latency, not answers, so **`num_predict` stays 384**.

Options: (a) raise `num_predict`; (b) a stop sequence (none is safe: a SQL block may contain blank lines
and any marker after `CANNOT_ANSWER` also cuts legitimate replies); (c) tighten the output contract and
make extraction prefer a finished query.

Choice: (c).
- Prompt: `2. a single line: CANNOT_ANSWER: <reason in at most 15 words>` and `Write nothing after the
  code block or the CANNOT_ANSWER line.` A stricter variant ("Decide first ... no reasoning, no second
  thoughts") was measured and rejected: on the 7 F4/false-refusal items it produced a query on 1/7
  (the model refuses decisively instead of working it out), the chosen text on 5/7 with 0 at the cap,
  the old text on 2/7 (five of the seven run with `num_predict` 1024; one runaway). LLM-only runs on the
  laptop-snapshot prompts, qwen3.5:4b-text (byte-identical replies to qwen3.5:4b, ADR 0008 addendum).
- Extraction precedence (generator docstring): `<think>` blocks removed and an unterminated `<think>`
  drops the rest; the LAST closed fence holding a query wins, also after a leading refusal; then a
  leading refusal (beats a non-query fence and a fence cut off by the cap); then the old fallbacks.
  Choosing a query over a retracted refusal never widens access: the guard and the database decide.

Smoke (2026-12-22, VM CPU, `python3 -m opsatlas.sql.predict --model qwen3.5:4b --max-repairs 2`, the 20
laptop-check items plus the other 15 unanswerable golden items, scored with eval/sql_eval.item_correct),
compared with the same 35 items of eval/reports/step3-runs/qwen3.5-4b-n2.jsonl:

| | answerable correct (17) | unanswerable refused (18) | false refusals | attempts at the cap | p50 / p95 s |
|---|---|---|---|---|---|
| bake-off run | 3 | 14 | 7 | 6 | 13.5 / 57.5 |
| after F4 | 3 | 14 | 3 | 0 | 14.9 / 40.3 |

SQL-057, 076 and 105 now answer instead of refusing, but not yet correctly under the strict scorer
(057 returns 2 of the label's 3 columns; 076 and 105 row counts differ); SQL-114 now writes a CTE
named `budgets` and is `blocked` (cte_shadows_table) instead of refused. The prompt applies to every
item, so the effect on the other 85 answerable items is unmeasured: a full 120-item re-run is needed
before any accuracy claim (tester, T-037 runner).

## Addendum 2026-12-22: prompt lines reverted (review test-step3-r2 F4, Manager decision)

Context: the two prompt lines chosen in the addendum above were measured on the full 120 items (N=2) by
the tester: execution accuracy 33/102 vs 38/102 before, 5 answerable items lost (SQL-002, 003, 019, 077,
106) and 0 gained, paired bootstrap -0.049 [-0.098, -0.010], McNemar exact p = 0.0625 (0 vs 5
discordant). None of the 5 capped items became correct; capped attempts went from 6/130 to 3/136
(SQL-113 only). The attribution run (eval/reports/step3-runs/attribution.json) puts the loss on the
prompt lines, not on the `-text` tag (12/12 identical replies across tags).

Options: (a) keep the lines; (b) reword and re-measure on all 120 items; (c) revert to the bake-off
wording and keep the `extract_sql` precedence change. Choice: (c), decided by the Manager on the numbers
above. The 35-item smoke that chose (a) was too small to see a 5-item loss; full-run evidence wins.

Consequences: the prompt is again `2. a single line: CANNOT_ANSWER: <short reason>` with no
"write nothing after" line, so the three bake-off models were all scored with the prompt now in
production. Post-refusal reasoning can return; `extract_sql` still prefers a closed query fence over a
leading refusal and drops an unterminated `<think>`. `llm.num_predict` stays 384, provisional, with the
expected cap rate back at the bake-off's 6/130 until the next full run. The laptop snapshot was rebuilt
(prompt_sha256 440d8cc382fe).

Evidence (developer, 2026-12-22): LLM-only smoke on the 12 attribution items, qwen3.5:4b-text, messages
built by the product generator (opsatlas.tools.laptop_snapshot, item list patched), VM CPU: 12/12 replies
byte-identical to the attribution run's `old/text` column; the 5 lost items (002, 003, 019, 077, 106)
return the bake-off reply again (5/5 equal to the bake-off first attempt). Overall 8/12 equal the
recorded bake-off first attempt; the 4 that differ (057, 076, 113, 114, the formerly capped items) also
differed in the tester's attribution `old/text` run, so this is not caused by the revert.
