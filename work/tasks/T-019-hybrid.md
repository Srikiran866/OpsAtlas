---
id: T-019
title: "Retrieval version B: hybrid (keyword + dense, RRF)"
owner: developer
step: 2
status: review
depends_on: [T-017]
needs_approval: [APR-006]
review_round: 0
---
## Goal
Keyword search plus dense search, both ACL pre-filtered, merged with reciprocal rank fusion. Built on arctic-embed-s (recommended in APR-006, pending); model-agnostic so a switch is only a reload.

## Acceptance criteria
- src/opsatlas/retrieval/keyword.py: Postgres FTS with ts_rank_cd; codes like PAY-4090 match as single terms (uses docs.fold_codes()); unit tests.
- src/opsatlas/retrieval/hybrid.py: RRF, k from config/thresholds.yaml (`retrieval.rrf_k: 60`, provisional), candidate depth per leg from config; hand-computed RRF unit test.
- Both legs ACL pre-filtered in SQL, in one persona transaction.
- Harness report for B vs A (arctic) per hazard, esp. exact_code_or_id and paraphrase_only; paired bootstrap of recall@5 and section recall@5 B-A; 0 leaks.
- Tester review written; full suite green.

## Handoff
### Developer (build half), 2026-12-22

**Files changed**
- New `src/opsatlas/retrieval/common.py`: `ACL_WHERE` (one pre-filter text shared by both legs), `RetrievedChunk`, `RetrievalError`, `acl_params`, `PersonaConnections` (per-persona session cache, open check, drop on error).
- New `src/opsatlas/retrieval/keyword.py`: `keyword_leg`, `KeywordRetriever`, `KEYWORD_SQL`. It is an OR of the query lexemes (ts_rank_cd), and codes are folded on the query side to the joined token only (`PAY-4090` -> `pay4090`, the same token `docs.fold_codes` stores). Chunks that contain a query code rank first, then ts_rank_cd, then chunk_id. Factories: `arctic_keyword` (model-independent, the name only pairs it with the hybrid) and `keyword_all` (the AND/websearch ablation).
- New `src/opsatlas/retrieval/hybrid.py`: `rrf_fuse` (exact Fraction sums; ties broken by best single-leg rank, then chunk_id) and `HybridRetriever`. Both legs run in ONE persona transaction, keyword first, because the dense fallback sets `SET LOCAL enable_indexscan = off`. Factories: `arctic_hybrid`, `all_minilm_hybrid`, `bge_small_hybrid`.
- `src/opsatlas/retrieval/dense.py`: refactored onto common.py. The leg is extracted as `dense_leg` and `check_coverage`. **F1**: when the exact-scan fallback is also short, coverage is re-checked and `RetrievalError` is raised if the store was reloaded with another model. The docstring is updated for **F2**. `_conns` is kept as a read-only property because `tests/integration/test_dense_retriever_security.py:79` reads it.
- `src/opsatlas/embed/load.py`: **F4**, `vacuum_analyze()` runs `VACUUM (ANALYZE) docs.chunks` after the commit (autocommit) and records `vacuum_analyze_s` in the report.
- `src/opsatlas/config.py`: `RetrievalConfig` / `load_retrieval_config`. `config/thresholds.yaml`: `retrieval.rrf_k: 60`, `dense_candidates: 50`, `keyword_candidates: 50`, all `provisional: true`, evidence null, rationale with the sweep numbers.
- Tests: new `tests/unit/test_hybrid.py` (hand-computed RRF at k=1 and k=60, tie-breaks, one-transaction ordering, F1, live ACL test), `test_keyword.py` (SQL shape, fake-conn behaviour, and live tests: PAY-4090/SHP-6611 match exactly the chunks with the code as a whole word for 3 personas; PAY-4091 returns nothing; the pre-filter alone enforces ACL for all 9 personas; odd/quote/backslash queries; determinism), `test_retrieval_config.py`; additions to `test_dense.py` and `test_embed_load.py`.
- ADR: `docs/adr/0004-keyword-leg-and-rrf-hybrid.md`.

**Commands and results**
- `PGHOST=/tmp/pg python -m opsatlas.embed.load --model arctic-embed-s`: 841 updated, cache hits 841, VACUUM ANALYZE 0.155 s, n_dead_tup 0 afterwards. The store is left on arctic-embed-s.
- `ruff check src tests/unit`: All checks passed. `ruff format --check src tests/unit`: 46 files already formatted. `mypy` (strict): no issues in 46 files.
- `PGHOST=/tmp/pg python -m pytest -q -p no:cacheprovider tests/unit`: 578 passed. Full suite `tests`: 1082 passed.
- Harness smoke runs, in-process `eval.run.run_eval` on docs+cross+adversarial (205 items), **no report written**. Columns: recall@5 / section_recall@5 / mrr@10, leaks, p50/p95 ms, peak RSS MB:
  - `hybrid:arctic_hybrid` 0.969 / 0.922 / 0.851, **0 leaks**, 23.2/37.3 ms, 309.8 MB. exact_code_or_id sec-r@5 1.000; paraphrase_only r@5 0.889, sec-r@5 0.667.
  - `keyword:arctic_keyword` 0.868 / 0.767 / 0.722, **0 leaks**, 4.9/13.3 ms, 58.9 MB.
  - `keyword:keyword_all` (AND) 0.054 / 0.047 / 0.047, 0 leaks.
  - `hybrid:all_minilm_hybrid` (after a MiniLM load, then arctic reloaded) 0.938 / 0.861 / 0.810, **0 leaks**, 14.7/29.4 ms, 233.4 MB.
  - `dense:arctic_embed_s` (reference) 0.922 / 0.907 / 0.833, 0 leaks, 13.2/21.4 ms.
  - Depth/rrf_k sweep: see the thresholds rationale and ADR 0004. 50/50 is the smallest depth on the plateau; rrf_k 10-60 is flat within 1 item.

**Open questions / concerns**
1. paraphrase_only **section** recall@5 drops from 0.833 (dense) to 0.667 (hybrid). The doc-level recall@5 rises from 0.833 to 0.889. The group has 20 items; the tester's paired bootstrap should decide whether this is real.
2. The sweep was run on the eval set itself, so `retrieval.*` stays provisional and needs a G2 approval with the tester's report as evidence.
3. Codes typed without the dash (`PAY4090`) match the same chunks but get no code-first boost. This is by design and pinned by a test.
4. Tester follow-up (F3): `HybridRetriever` also exposes `fallbacks`/`queries`.
5. `INC-0587` (named in the brief) is not in the doc corpus. It appears only in `data/sql`, so I tested codes with PAY-4090 and SHP-6611.
