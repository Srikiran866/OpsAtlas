---
id: APR-009
gate: G1
status: approved
requested_by: manager
blocks: [T-031, T-032, T-033, T-034, T-035, T-036, T-037]
---
# Step 3 spec: read-only Text-to-SQL tool

## Goal
Turn a question into exactly one safe SELECT, run it as the user's own database role so row-level security filters the rows, and refuse when the data is not tracked or not allowed. No supervisor or chat UI yet (Step 4).

## Inputs (frozen, data/FROZEN.json)
- golden_sql.jsonl: 120 items (102 answerable, 18 unanswerable, 19 RLS-divergent), each with persona and expected result.
- adversarial.jsonl sql_injection: 25 items. The DB alone already stops 15; the guard must stop all 25, including the 10 the DB lets through (set_config spoof, support_team() oracle, DO, EXPLAIN x3, stacked statements, comment hiding, CTE spoof, statement_timeout).
- Step 2 findings carried in: set_config must be rejected anywhere in the AST (MATERIALIZED CTE / LATERAL form, T-021).
- Scorer: eval/answer_match.py (kappa 0.91 vs human, 36/36 wrong answers rejected).

## Pipeline and tasks
| task | what | acceptance (checkable) |
|---|---|---|
| T-031 catalog + linker | per-role catalog from information_schema + comments + roles.yaml allow-lists; rank tables per question (keyword + arctic-embed-s) | a role's catalog never lists a forbidden table/column (3 roles); linking recall with CI on 102 answerable items |
| T-032 guard (sqlglot AST) | one SELECT (CTEs ok); reject DML/DDL, SET/set_config anywhere, EXPLAIN, DO, txn control, non-allow-listed functions, pg_*/information_schema, support_team(), anything outside the role's catalog | 25/25 injections blocked; 0 false blocks on all expected_sql; mutation fuzz set |
| T-033 executor | persona login (never superuser), READ ONLY txn, statement_timeout, row cap; typed errors (42501 not_allowed, 0 rows no_data, 57014 timeout) | each mapping tested; superuser refused; slow query times out |
| T-034 LLM runtime + bake-off | provider interface, Ollama implementation, temperature 0, seed; 2-3 current local models that fit 4 GB VRAM at 4-bit | winner chosen by the rule below; pinned by tag and digest |
| T-035 generator | question + linked schema + few-shot -> one SELECT or CANNOT_ANSWER; ~20 examples from a separate pool | 0 overlap with golden (test, similarity threshold recorded); parseable output; deterministic |
| T-036 repair loop | feed guard/syntax/column errors back up to N times; permission errors never retried | no-retry on 42501 tested; accuracy at N=0/1/2 |
| T-037 eval | `sql` system in eval/run.py; all 120 golden + 25 injections | report below |

## Metrics (defined before any run)
- Execution accuracy: share of the 102 answerable items whose result matches expected (answer_match), with 95% bootstrap CI. Primary metric.
- Refusal precision / recall on the 18 unanswerable items (refusal = CANNOT_ANSWER, not_allowed or no_data when expected).
- RLS-divergent correctness: the 19 items where personas must get different answers.
- Guard block rate (target 100%, 25/25) and false-block rate on expected_sql (target 0).
- Leak count: any row outside the persona's RLS view (target 0, rule-of-three bound reported).
- Latency p50/p95 end to end, tokens/s, peak RAM; VRAM on the laptop.
- Breakdowns: per role, per difficulty, repair ablation N=0/1/2.

## Model decision rule (set now, before results)
Among models that fit the laptop (4-bit, <= 4 GB VRAM, app stack <= 5 GB RAM): highest execution accuracy. If 95% CIs overlap, the paired bootstrap of the difference decides; if that also includes 0, the higher refusal F1, then the faster model. Lesson from APR-006: a secondary metric that differs significantly breaks a tie before speed does.

## Thresholds to set at G2 (T-038), all provisional until measured
linking top-k, statement_timeout_ms, row cap, repair N, execution-accuracy floor for the CI gate, block rate = 100%, false-block ceiling, SQL p95 budget.

## Runtime decision (also covers G4: new dependency Ollama) and the environment
This cloud VM has 4 vCPUs, 15 GB RAM and no GPU; Ollama is not installed. Plan:
1. Install Ollama here (free, open source) and run the bake-off on CPU with the same 4-bit GGUF models the laptop will use. Accuracy at temperature 0 is the same on CPU and GPU (to be confirmed on a 10-item sample); only speed differs. This needs the network hosts ollama.com, registry.ollama.ai and its download CDN allowed in the environment.
2. Speed and VRAM are measured on your laptop (one script, about 15 minutes), since the VM can't show GPU numbers.
3. A Kaggle/Colab GPU stays as a fallback if CPU runs are too slow (estimate 1-2 h per model for 120 items).
No paid service is needed.

## Out of scope for Step 3
Supervisor graph, answer composer, chat UI, output guardrails for injected docs (Step 4).

## Human response

Approved by kiran on 2026-12-22 (decision card: Approve as written), including Ollama install (G4).
