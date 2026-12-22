---
id: T-017
title: "Embedding model bake-off"
owner: developer
step: 2
status: review
depends_on: [T-014, T-016]
needs_approval: null
review_round: 0
---
## Goal
Choose the embedding model from measured numbers (APR-004, runtime fastembed/ONNX per APR-005).

## Acceptance criteria (each must be checkable)
- [ ] src/opsatlas/embed/ Embedder interface + fastembed implementation for 3 candidates (bge-small-en-v1.5, all-MiniLM-L6-v2, and a third fastembed-supported small English model; e5-small-v2 is unavailable in fastembed), pinned names; on-disk cache
- [ ] Embeddings loaded into docs.chunks; embedding dim config set from the chosen model
- [ ] Dense-only retriever usable by eval/run.py for each candidate
- [ ] tester: eval/reports/step2-embed-bakeoff.md with recall@5, MRR (CIs), corpus embed time, query p95, peak RAM, model size; winner by rule (highest recall@5; within CI -> faster/smaller wins; exclude >1.5 GB RAM)
- [ ] ADR for the model choice; FAQ-014 512-token table truncation impact reported
- [ ] thresholds.yaml store.* evidence pointers set (T-016 review F1); rls.sql notes EXPLAIN ANALYZE and catalog-count gaps (F2)

## Handoff (filled by owner)
Build half done (developer). The bake-off report, winner and model-choice addendum are the tester's half.

- Files changed:
  - new: src/opsatlas/embed/{__init__,base,registry,cache,fastembed_impl,load}.py,
    src/opsatlas/retrieval/{__init__,dense}.py, docs/adr/0003-embedding-models-and-dense-retrieval.md,
    tests/unit/{fake_embed,test_embed,test_embed_load,test_fastembed_impl,test_dense,test_integration_dense}.py
  - changed: src/opsatlas/config.py (EmbedConfig/load_embed_config), config/thresholds.yaml (F1: store.hnsw_* evidence ->
    eval/reports/step2-hnsw-bench.md, efc marked WEAK; new embed.batch_size, provisional; embedding_dim and
    chunking.max_tokens rationales updated with T-017 measurements), src/opsatlas/store/rls.sql (F2: EXPLAIN ANALYZE and
    catalog row-count gaps), docs/adr/0002 (F3: short results not finance-specific), pyproject.toml (fastembed==0.10.0,
    onnxruntime==1.32.0, tokenizers==0.23.3), tests/unit/test_store_config.py (evidence may now be a file; F1 test),
    tests/unit/test_integration_store.py (fixture restores embeddings it resets: corpus+planted load changes FAQ-001 and
    TKT-050 chunks, which used to wipe 2 vectors on every test run).
- Third candidate: snowflake/snowflake-arctic-embed-s (384-d, 512 tok, retrieval-trained, different family; full list
  and rejections in ADR 0003). Prefixes: bge-v1.5 and arctic-s query "Represent this sentence for searching relevant
  passages: ", passages none; MiniLM none.
- Storage: single embedding column reloaded per model (`python -m opsatlas.embed.load --model KEY`, cached); the
  retriever filters on embedding_model and fails closed if any visible chunk has another model (ADR 0003 D3).
- Verified with (command + result):
  - `PGHOST=/tmp/pg python -m pytest -q tests/unit` -> 498 passed (incl. 19 live-DB dense tests: results visible per
    roles.yaml for all 9 personas, pre-filter alone == visibility with RLS bypassed, plan uses chunks_embedding_hnsw)
  - `ruff check src tests/unit` -> clean; `ruff format --check src tests/unit` -> clean; `mypy` (strict) -> 0 issues, 40 files
  - `run_eval('opsatlas.retrieval.dense:bge_small_en_v15', docs,cross,adversarial, subset='ci')` in-process -> 205 items,
    0 leaks (no report written; scoring is the tester's)
- Numbers (4-vCPU cloud VM; `--cold`, 841 chunks):
  | model | embed time | size on disk | peak RSS | query p50/p95 (120 golden, warm) | longest chunk vs max | truncated |
  |---|---|---|---|---|---|---|
  | bge-small-en-v1.5 | 13.5 s | 67.2 MB | 391 MB | 15.0 / 27.4 ms | 591 / 512 | 1 (FAQ-014) |
  | all-MiniLM-L6-v2 | 5.8 s | 91.1 MB | 320 MB | 9.2 / 22.3 ms | 591 / 256 | 8 |
  | arctic-embed-s | 12.8 s | 133.8 MB | 436 MB | 16.4 / 29.5 ms | 591 / 512 | 1 (FAQ-014) |
  FAQ-014 table: 591 real tokens (chunker estimate 497). 512 models lose 4 of 23 rows (RET-9101, GW-0429, NTF-1402,
  SRX-3008); MiniLM loses 14 of 23 incl. MFA-3301, the code golden GD-002 asks about.
  HNSW short results on real vectors (120 golden items, k 10): bge ef40/100/200 -> 12/4/0 short queries; MiniLM and
  arctic 0 at ef100. Retriever now re-runs a short query as an exact scan in the same transaction (ADR 0003 D4).
- Open questions:
  1. G2: store.hnsw_ef_search=100 is not enough for bge on real vectors (4/120 short). The exact-scan fallback covers
     correctness; tester should re-run `python -I eval/bench_hnsw.py --keep-embeddings` per model and the Manager
     decide: raise ef_search, keep fallback, or drop the index (exact scan ~2 ms at 841 rows).
  2. chunking.max_tokens: the words*1.3 estimate undercounts code/number tables (8 chunks > 256 real tokens). If
     MiniLM wins, those 8 chunks are truncated; consider a real-tokenizer limit (T-015 follow-up).
  3. bge-small-en-v1.5 in fastembed is Qdrant's quantised ONNX export, not the original fp32 weights; its quality
     may differ slightly from published numbers.
  4. Store state: docs.chunks currently holds bge-small-en-v1.5 vectors. Tester runs, per candidate:
     load then eval:
     `PGHOST=/tmp/pg python -m opsatlas.embed.load --model bge-small-en-v1.5 && PGHOST=/tmp/pg python -m eval.run --system opsatlas.retrieval.dense:bge_small_en_v15`
     `PGHOST=/tmp/pg python -m opsatlas.embed.load --model all-minilm-l6-v2 && PGHOST=/tmp/pg python -m eval.run --system opsatlas.retrieval.dense:all_minilm_l6_v2`
     `PGHOST=/tmp/pg python -m opsatlas.embed.load --model arctic-embed-s && PGHOST=/tmp/pg python -m eval.run --system opsatlas.retrieval.dense:arctic_embed_s`
     (add `--cold` to the load to re-measure embedding time; default datasets docs,cross,adversarial.)
