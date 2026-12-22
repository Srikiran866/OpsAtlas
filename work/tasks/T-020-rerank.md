---
id: T-020
title: "Retrieval version C: hybrid + cross-encoder reranker"
owner: developer
step: 2
status: review
depends_on: [T-019]
needs_approval: [APR-006]
review_round: 0
---
## Goal
A small CPU cross-encoder re-orders the top-N hybrid results. It never adds chunks, so it cannot leak.

## Acceptance criteria
- src/opsatlas/retrieval/rerank.py; candidates Xenova/ms-marco-MiniLM-L-6-v2 and BAAI/bge-reranker-base via fastembed TextCrossEncoder (pinned); N from config (provisional).
- Test: output is always a subset (and permutation prefix) of input, for any scores.
- eval/reports/step2-rerank-depth.md: recall@5, section recall@5, MRR, p95 latency, peak RAM for both rerankers at N=10/20/30/50, paired bootstrap vs B.
- Harness report for C at chosen N; 0 leaks. Specifically report paraphrase_only section recall vs A and B.
- Also fix T-019 review F3-F6 and add a public accessor replacing DenseRetriever._conns use.

## Handoff
### Build half (developer, 2026-12-22)

**Files changed**
- New `src/opsatlas/retrieval/rerank.py`: `RerankRetriever`, `rerank_order` (permutation, ties keep hybrid order, NaN last), `FastCrossEncoder` (fastembed 0.10.0 `TextCrossEncoder`, pinned HF snapshot, refuses another), registry `RERANKERS`, `resolve_candidates` (arg > env `OPSATLAS_RERANK_N` > `rerank.candidates`), factories `arctic_hybrid_msmarco`, `arctic_hybrid_bgerr` (optional `candidates=` arg). Name carries N, e.g. `hybrid-arctic-embed-s+rerank-msmarco-minilm-l6@30`.
- `src/opsatlas/retrieval/hybrid.py`: `retrieve_with_text` (fused chunks + text via `TEXT_SQL`, same transaction, same ACL_WHERE, unreadable ids dropped); F3 docstring; F5 `keyword_candidates <= keyword.MAX_K`; F6 cap; `conns`.
- `src/opsatlas/retrieval/dense.py`: F3 docstring; F4 `DENSE_EXACT_SQL` (`ORDER BY distance, chunk_id`) for the fallback + `tie_break` (Python re-sort by score desc, chunk_id) on both paths; F6 cap; public `conns`; `_conns` kept as deprecated alias.
- `src/opsatlas/retrieval/keyword.py`, `common.py`: F6 `cap_query`, `conns`; `PersonaConnections.conns` now a read-only `MappingProxyType`.
- `src/opsatlas/config.py`: `load_max_query_chars`, `RerankConfig`, `load_rerank_config`.
- `config/thresholds.yaml`: `retrieval.max_query_chars` 2000 (provisional), `rerank.candidates` 30 (provisional).
- Tests: new `tests/unit/test_rerank.py`; additions in `test_dense.py`, `test_hybrid.py`, `test_keyword.py`, `test_retrieval_config.py`.
- ADRs: new `docs/adr/0005-cross-encoder-reranker.md`; addendum in `docs/adr/0004-keyword-leg-and-rrf-hybrid.md` (F3-F6, accessor).

**Commands**
- `PGHOST=/tmp/pg python -m pytest -q -p no:cacheprovider tests/unit` -> 1024 passed (11 s)
- `PGHOST=/tmp/pg python -m pytest -q -p no:cacheprovider tests` -> 1548 passed (56 s; tester suites unchanged and green)
- `ruff check src tests/unit` -> All checks passed; `ruff format --check src` clean; `mypy` (strict) -> no issues in 48 files
- F3 check: EXPLAIN `DENSE_SQL` as sa_pay_01 (386 visible chunks): HNSW index at LIMIT 10/20/30, Seq Scan + Sort at LIMIT 50.

**Smoke numbers (developer, in-process run_eval, 205 items, k=10, one run each, not the scored report)**

| system | recall@5 | section r@5 | MRR@10 | paraphrase_only section r@5 (n=18) | p50 / p95 ms | peak RSS MB | leaks |
|---|---:|---:|---:|---:|---:|---:|---:|
| B hybrid | 0.969 | 0.922 | 0.851 | 0.667 | 23 / 40 | 308 | 0 |
| C msmarco-minilm-l6 N=30 | 0.938 | 0.930 | 0.899 | 0.778 | 580 / 833 | 515 | 0 |
| C bge-reranker-base N=30 | 0.961 | 0.915 | 0.891 | 0.667 | 3310 / 4724 | 2063 | 0 |

Model sizes on disk: MiniLM 88 MB, bge-reranker-base 1.1 GB. CE-only micro-bench (MiniLM, 25 queries x 30 candidates): p50 578 / 454 / 524 ms at ONNX batch 30 / 8 / 4 (not tuned).

**For the tester (measurement half)**
- Sweep: `OPSATLAS_RERANK_N=10|20|30|50 python -m eval.run --system opsatlas.retrieval.rerank:arctic_hybrid_msmarco ...` (same for `:arctic_hybrid_bgerr`; bge takes ~12 min per 205-item run on 4 vCPUs).
- MiniLM loses 4 doc recall@5 items vs B while gaining MRR and 2 paraphrase_only items: please list the flipped items.
- `retrievers.conns` (public, read-only) now exists on dense/keyword/hybrid/rerank; please switch `tests/integration/test_dense_retriever_security.py:79` from `_conns`, then I remove the alias.
- New counters for `eval/run.py` runtime if wanted: `truncated_queries` (all retrievers), `reranked_queries` (rerank).

**Open questions**
- G2: `rerank.candidates` 30 and `retrieval.max_query_chars` 2000 are provisional (no eval report yet).
- bge-reranker-base: 2 GB RSS and ~3.3 s/query on 4 vCPUs; probably fails the laptop budget whatever its quality.
