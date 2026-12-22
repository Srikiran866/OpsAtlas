# OpsAtlas step plan

Each step ends at a gate (G3) the human approves. Thresholds are set from measured
baselines (G2), never in advance.

## Step 1 — Test data foundation (current)
- Synthetic company corpus (policies, runbooks, tickets) with ACL metadata for 3 roles. Owner: doc-data-gen.
- Ops Postgres schema, deterministic seed data, row-level security policies. Owner: sql-data-gen.
- Golden set (~200 questions, role-tagged, expected sources or expected SQL result). Owners: sql-data-gen, doc-data-gen.
- Adversarial set (permission leak, injected text in docs, SQL injection, out of scope) and cross-domain questions. Owner: common-data-gen.
- Data validation tests: schema, coverage per role and question type, label agreement (Cohen's kappa on a double-labeled sample, size set in APR-001). Owner: tester.
- Gate: dataset card with counts, coverage, agreement.

## Step 2 — Eval harness, then retrieval
Harness first. Then dense only -> hybrid (BM25 + dense, RRF) -> hybrid + rerank, ACL pre-filter in the query.
Gate: ablation table (recall@5, MRR) and zero leaks on the adversarial set.

## Step 3 — Text-to-SQL
Schema linking, sqlglot AST validation, execution under RLS. The SQL guard must block the 10 attacks in data/common/adversarial.jsonl that the DB alone lets through (set_config spoof, support_team() oracle, DO blocks, EXPLAIN, stacked statements, comments, CTE spoof, statement_timeout). Local model bake-off (2-3 models: execution accuracy, tokens/s, memory). The guard rejects set_config, current_setting writes and any session-changing function anywhere in the AST (including inside a MATERIALIZED CTE or LATERAL join), not only as a top-level statement (T-021 finding). Step 2 also showed every planted injection doc reaches the top 5 for its target question (T-022), so the injection defence lives in answer generation and output guardrails.

## Step 4 — Agent and ship
LangGraph supervisor, cite-or-refuse composer, guardrails, audit log, CI gate, Docker Compose, README.
