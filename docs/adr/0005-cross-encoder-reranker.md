# ADR 0005: Cross-encoder reranking of the hybrid top N (retrieval version C)

- Status: proposed (T-020 build half). `rerank.candidates` (N) and `retrieval.max_query_chars` are
  provisional until the tester's `eval/reports/step2-rerank-depth.md` and a G2 approval.
- Task: T-020 (Step 2 version C). Builds on ADR 0004 (hybrid B).
- Date: 2026-12-22

## Context
Hybrid B (arctic-embed-s + FTS, RRF) has high recall but RRF only sees ranks: T-019 review F1 shows
paraphrase_only section recall@5 0.833 (A) -> 0.667 (B), because chunks in the middle of both legs
outrank a single-leg rank 1. A cross-encoder reads (query, chunk text) jointly and can fix the order
inside the candidate set. Constraints: CPU only, runs next to Ollama on an 8 GB laptop (<= ~5 GB for
the whole app stack), no new dependency (fastembed 0.10.0 is already pinned, APR-005), no leak path.

## Decision 1: where the reranker sits, and why it cannot leak
The reranker only re-orders the hybrid output: `HybridRetriever.retrieve_with_text` returns the
top max(N, k) fused chunks and their text, read in the SAME persona transaction with the same
`ACL_WHERE` pre-filter (a chunk whose text row is not visible is dropped, fail closed). The
cross-encoder scores the first N; `rerank_order` is a permutation of its input (property test, 400
seeded random cases incl. NaN, +-inf, ties, plus fake-retriever property tests). Chunks below N
(only when k > N) keep their hybrid order after the reranked head. Tie-break: equal scores keep the
hybrid order, NaN sorts last; the hybrid order is itself deterministic (ADR 0004).

Options considered: (a) rerank inside SQL (impossible, no model there), (b) re-fetch text in a
second transaction (an ACL change between the two could expose text of a chunk the persona just
lost; same transaction avoids it), (c) carry text in both legs' SQL (more bytes per leg for 100
rows when only N are needed). **Choice: one extra `TEXT_SQL` statement in the hybrid transaction.**

## Decision 2: candidate models
fastembed 0.10.0 `TextCrossEncoder.list_supported_models()` offers ms-marco-MiniLM-L-6/L-12,
bge-reranker-base, bge-reranker-v2-m3 (+int8), jina-reranker v1 tiny/turbo, jina v2 multilingual
(cc-by-nc, excluded). T-020 names two, registered and pinned by Hugging Face snapshot in
`opsatlas.retrieval.rerank.RERANKERS` (loading another snapshot raises):

| key | HF repo | snapshot | size on disk | max tokens | license |
|---|---|---|---:|---:|---|
| msmarco-minilm-l6 | Xenova/ms-marco-MiniLM-L-6-v2 | a0914435... | 88 MB | 512 | apache-2.0 |
| bge-reranker-base | BAAI/bge-reranker-base | 2cfc18c9... | 1.1 GB | 512 | mit |

Developer smoke runs (in-process `eval.run.run_eval`, 205 docs+cross+adversarial items, k=10,
arctic-embed-s store, 4-vCPU cloud VM, one run each, 2026-12-22, NOT the scored report). Each system
in its own process, so peak RSS is the whole process incl. embedder and reranker:

| system | recall@5 | section recall@5 | MRR@10 | paraphrase_only section r@5 (n=18) | p50 ms | p95 ms | peak RSS MB | leaks |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| B hybrid (no rerank) | 0.969 | 0.922 | 0.851 | 0.667 | 23 | 40 | 308 | 0 |
| C msmarco-minilm-l6, N=30 | 0.938 | 0.930 | 0.899 | 0.778 | 580 | 833 | 515 | 0 |
| C bge-reranker-base, N=30 | 0.961 | 0.915 | 0.891 | 0.667 | 3310 | 4724 | 2063 | 0 |

Reading (one item = 0.0078 recall@5, 0.056 of paraphrase_only; no significance test here):
- MiniLM raises MRR by 0.048 and paraphrase_only section recall by 2 of 18 items, but LOSES 4 items
  of doc recall@5 vs B. That trade-off is the main question for the tester's report (which items,
  and does it hold at N=10/20).
- bge-reranker-base is no better than MiniLM on these numbers at 5.7x the latency and 4x the RAM:
  ~3.3 s per query on 4 vCPUs and a 2 GB process would not fit next to Ollama on the 8 GB laptop
  with comfort, and the laptop i5-10300H is slower than this VM.
- Cross-encoder cost dominates: hybrid ~23 ms, MiniLM over 30 candidates ~560 ms. A micro-bench
  on 25 docs queries (scoring only, same VM) gave p50 578 / 454 / 524 ms at ONNX batch size
  30 / 8 / 4; the code uses one batch of N. Not tuned (one run, small gain); see follow-ups.

**Choice: no model choice in the build half.** Both factories are provided
(`opsatlas.retrieval.rerank:arctic_hybrid_msmarco`, `:arctic_hybrid_bgerr`); the tester's depth
sweep decides. Developer expectation from the numbers above: MiniLM at the smallest N that keeps
recall, or no reranker if the recall@5 loss is real.

## Decision 3: N, and how to sweep it
`rerank.candidates` = 30 (provisional; middle of the T-020 grid 10/20/30/50). Resolution order:
factory argument `candidates`, then env `OPSATLAS_RERANK_N` (for `python -m eval.run`, which calls
factories without arguments), then config. N must be <= `store.hnsw_ef_search` (the hybrid k limit).
The system name carries N (`hybrid-arctic-embed-s+rerank-msmarco-minilm-l6@30`), so reports from a
sweep cannot be mixed up.

## Consequences
- Latency is linear in N and dominated by the cross-encoder; with MiniLM, N=30 costs ~0.6 s per
  query on 4 vCPUs. The answer step (Ollama, Step 3) will cost more, but this budget must be set
  in the Step 3 latency target.
- The reranked chunks' `score` is the cross-encoder logit (unbounded, model-specific); chunks below
  N keep their RRF score, so scores are not comparable across that boundary (only when k > N).
- The cross-encoder truncates (query + chunk) at 512 tokens; the query is capped at
  `retrieval.max_query_chars` first (ADR 0004 addendum).
- Model files: 88 MB / 1.1 GB under `build/models/fastembed` (gitignored), downloaded on first use.
- Follow-ups (not done): ONNX batch size / length-sorted batching for the cross-encoder (~20% in
  the micro-bench), the int8 bge-reranker-v2-m3 and jina tiny as cheaper alternatives if MiniLM's
  recall loss holds.

## Evidence
Developer smoke runs only (table above; reproducible with `OPSATLAS_RERANK_N=30` and
`eval.run.run_eval("opsatlas.retrieval.rerank:arctic_hybrid_msmarco", ["docs","cross","adversarial"])`).
Evidence of record: the tester's `eval/reports/step2-rerank-depth.md` (pending).
