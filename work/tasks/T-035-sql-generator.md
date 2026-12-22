---
id: T-035
title: "SQL generator"
owner: developer
step: 3
status: review
depends_on: []
needs_approval: []
review_round: 0
---
## Acceptance criteria
As in work/approvals/APR-009-step-3-spec.md (approved), task row T-035.
Candidates (Ollama library checked 2026-12-22, <=4B, 4-bit): qwen3.5:4b, qwen2.5-coder:3b, phi4-mini:3.8b.
- [x] (question, persona, linked schema from the linker top-k) -> one SELECT or CANNOT_ANSWER (`SqlGenerator.generate`, `GenerationKind` sql / cannot_answer / no_sql).
- [x] About 20 few-shot examples written over the same schema (23 in src/opsatlas/sql/examples.jsonl) with 0 overlap with golden. A test enforces it: question cosine (arctic-embed-s) <= 0.78 and SQL token Jaccard <= 0.56. Both limits are the golden distinct-pair p99, and the test also checks that each limit still matches that p99. Actual max: cosine 0.777 (EX-23 vs SQL-101), Jaccard 0.552 (EX-06 vs SQL-097). No identical questions.
- [x] The prompt states the guard's rules: one SELECT, catalog only, no comments, no constant predicates, the allow-listed functions verbatim, no now()/current_date. Every example SQL passes the guard for its role (tested).
- [x] Robust extraction: code fences (any or no language tag, unclosed fence), leading or embedded CANNOT_ANSWER, `<think>` blocks, trailing semicolons, bare SQL up to the first blank line. 26 test cases.
- [x] Parseable output and deterministic prompt. Prompt is byte-identical for the same input (tested). Smoke: 39 of 39 first replies across 3 models gave SQL or CANNOT_ANSWER and none was `no_sql`. Model determinism is covered in T-034.

## Decisions made (and the data behind them)
- Few-shot = all of the role's examples whose tables are in the linked set, as chat turns (ADR 0009 §1). Retrieved per-question examples were not chosen: they change the prompt prefix on every question (no KV-cache reuse) and add a second overlap risk.
- Persona (employee_id, team_id) goes only in the last user turn. System, schema and examples are identical across a role's questions, so Ollama reuses the cached prefix.
- Column value hints (src/opsatlas/sql/prompts/value_hints.yaml) come from schema.sql CHECK constraints and notes. They are rendered only for columns in the role's catalog (tested for all 3 roles; finance never sees services.runtime). My first hint used `'DE'` as the country example, which is the literal of golden SQL-011. I changed it to `'FR'` so the prompt carries no golden literal.
- The extractor never strips comments or rewrites SQL (ADR 0006: reject, don't rewrite). The repair loop (T-036) feeds the rejection back instead.
- Reference date 2026-11-30 (the data snapshot end, data/sql/schema.sql) is "today" in the prompt.

## Handoff
- Files changed: src/opsatlas/sql/generator.py, src/opsatlas/sql/examples.jsonl, src/opsatlas/sql/prompts/system.txt, src/opsatlas/sql/prompts/value_hints.yaml, config/thresholds.yaml (`fewshot.max_question_cosine`, `fewshot.max_sql_jaccard`, provisional), tests/unit/test_sql_generator.py, docs/adr/0009-sql-generator-prompt-and-repair-loop.md (§1-2), pyproject.toml (package-data for the prompt files).
- Verified with: `python3 -m pytest -q tests/unit/test_sql_generator.py`: 52 passed. The arctic cosine test ran (model present in build/models/fastembed); it is skipped only if the model is missing. Full suite, ruff and mypy: see T-034.
- Numbers:
  - Pool: 23 examples (support 6 SQL + 2 refusals, SRE 6 + 2, finance 5 + 2).
  - Overlap: the golden distinct-pair p99 is 0.783 for cosine (109 distinct questions, 5,886 pairs) and 0.565 for SQL Jaccard. 12 drafts went over a limit and were rewritten.
  - Prompt size per call: 1.79-1.99k tokens on average, max 2,178.
- ADRs: docs/adr/0009-sql-generator-prompt-and-repair-loop.md.
- Open questions:
  - G2 (T-038): the two `fewshot.*` limits are provisional (evidence: this test plus the numbers above).
  - Smoke failures are model errors, not extraction errors: wrong literal (region 'GER'), extra filters, wrong ordering, hallucinated proxies for unanswerables (qwen2.5-coder answered NPS from CSAT). The scored analysis is T-037.
