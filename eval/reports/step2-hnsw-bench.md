# Step 2 vector index bench: docs.chunks under RLS (T-016 review)

> **RANDOM-VECTOR EVIDENCE, PROVISIONAL.** Embeddings are random unit vectors (dim 384) because the
> embedder is chosen in T-017. Real embeddings cluster, and recall on clustered data can be lower
> at the same ef_search. **Re-run in T-017** with `python -I eval/bench_hnsw.py --keep-embeddings`
> after real embeddings are loaded; until then `store.hnsw_*` stay `provisional: true`.

- Generated 2026-12-22 by the tester with `python -I eval/bench_hnsw.py --seeds 3` (29 s wall).
  Raw numbers: `eval/reports/step2-hnsw-bench.json`. Supersedes the developer's `/tmp/t016/bench.py`
  (outside the repo; same method, one seed; it also dropped `chunks_embedding_hnsw` without
  re-creating it, the eval script restores it).
- Data: 841 chunks (corpus, no planted docs), pgvector 0.6.0, PostgreSQL 16.15, local socket.
- Method: per seed, random unit vectors for every chunk; 50 queries (25 = a chunk vector + N(0, 0.05)
  noise, 25 = random); each query run as each of the 9 personas through its login role with app.*
  set, so RLS filters rows (450 persona-queries per seed, 1350 total). Ground truth = exact top-10 for
  that persona (`enable_indexscan = off`). Index configs forced with `enable_seqscan = off`.
  recall@10 = |approx ∩ exact| / 10; "short" = queries returning fewer than 10 rows (post-filtering
  starves the result when ef_search is small relative to the hidden fraction).
- Visible rows per persona: sa_pay_01/02 386, sa_idn_01 361, sa_ful_01 376, sa_ent_01 391,
  sre_01/02 506, fin_01/02 325 (finance sees 39 % of rows, the most selective).

## Results (3 seeds x 450 persona-queries; ranges are over seeds)

| Config | Build ms | Size KB | mean recall@10 | worst persona mean | worst single query | short (of 450) | p50 ms | p95 ms |
|---|---|---|---|---|---|---|---|---|
| exact (seq scan) | - | - | 1.000 | 1.000 | 1.0 | 0 | 1.55-1.93 | 2.36-2.93 |
| HNSW m16 efc64 ef10 | 179-301 | 1696 | 0.44-0.48 | 0.36-0.41 | 0.0 | 450 | 0.52-0.77 | 1.08-1.25 |
| HNSW m16 efc64 ef20 | | | 0.76-0.78 | 0.70-0.73 | 0.2 | 207-248 | 0.77-0.91 | 1.20-1.42 |
| HNSW m16 efc64 ef40 (pgvector default) | | | 0.931-0.948 | 0.920-0.946 | 0.6 | **2-4** | 0.93-0.94 | 1.33-1.48 |
| HNSW m16 efc64 ef64 | | | 0.982-0.987 | 0.978-0.982 | 0.8 | 0 | 1.02-1.10 | 1.46-1.70 |
| **HNSW m16 efc64 ef100 (configured)** | | | **0.9967-0.9996** | **0.994-0.998** | 0.9 | **0** | 1.14-1.21 | 1.78-1.85 |
| HNSW m16 efc64 ef200 | | | 1.000 | 1.000 | 1.0 | 0 | 1.59-1.85 | 2.27-2.59 |
| HNSW m8 efc32 ef40 | 81-126 | 1696 | 0.744-0.758 | 0.732-0.740 | 0.4 | 2-3 | 0.76-0.92 | 1.25-1.34 |
| HNSW m8 efc32 ef100 | | | 0.934-0.958 | 0.924-0.950 | 0.7 | 0 | 0.89-1.02 | 1.33-1.47 |
| HNSW m32 efc128 ef40 (*) | 729-783 | 1728-1744 | 0.945-0.996 | 0.934-0.994 | 0.6 | 0-4 | 0.96-1.13 | 1.57-1.67 |
| HNSW m32 efc128 ef100 (*) | | | 0.994-1.000 | 0.992-1.000 | 0.9 | 0 | 1.18-1.69 | 2.10-2.34 |
| IVFFlat lists30 probes1 | 20-30 | 1488-1504 | 0.09-0.10 | 0.08-0.09 | 0.0 | 60-97 | 0.42-0.61 | 0.78-0.95 |
| IVFFlat lists30 probes10 (*) | | | 0.59-0.94 | 0.57-0.93 | 0.2 | 0-241 | 0.61-1.08 | 1.04-1.81 |

(*) In seed 20261223 (m32) and some IVFFlat runs the planner did not use the bench index for at
least one persona even with seqscan disabled (`uses_index: false` in the JSON), so those cells mix
exact and approximate results; do not read them as index quality. All m16 rows used the index for
every persona in every seed.

## What this supports (per threshold)

| Threshold | Value | Evidence here | Verdict |
|---|---|---|---|
| `store.hnsw_ef_search` | 100 | ef40 (default) gives 2-4 short results per 450 and worst persona recall 0.920; ef64 removes short results but worst persona 0.978; ef100 is the smallest tested value with worst persona >= 0.994 and 0 short in all 3 seeds, for +0.2-0.3 ms p50 over ef40. ef200 reaches 1.000 at +0.5 ms. | Supported (random vectors). Behavioural edges: ef40 -> short > 0; ef100 -> short 0, persona recall >= 0.99. |
| `store.hnsw_m` | 16 | m8 at ef100 loses recall (worst persona 0.924-0.950); m32 doubles-to-quadruples build time (0.73-0.78 s vs 0.18-0.30 s) for <= 0.006 recall at ef100. Index size is the same (~1.7 MB) at this row count. | Supported (random vectors). |
| `store.hnsw_ef_construction` | 64 | Not isolated: varied together with m (32/64/128). Only shows the pair m16/efc64 is adequate. | Weak: pgvector default, adequate; isolate in T-017 if the real-embedding recall is short of 0.99. |
| IVFFlat rejected (ADR 0002) | - | lists30 probes1-10 recall 0.09-0.59 where the index is used. | Supported. |

## Caveats

1. Random vectors are the worst case for the graph's local structure but the best case for
   uniform spread; real embeddings can behave differently. T-017 must re-run this report.
2. At 841 rows exact search is p50 1.6-1.9 ms with recall 1.0, only ~0.5 ms slower than HNSW ef100.
   The index buys latency headroom for growth, not recall; the ADR's fallback (drop the index if
   real-embedding recall < 0.99) is cheap.
3. Latency is the DB round trip on a local Unix socket on the dev box, not the laptop in Docker.
4. 912-row (corpus + planted) numbers were not re-run here; the developer's single-seed
   `/tmp/t016/bench912.json` reports ef100 min persona recall 1.000, 0 short, consistent with this.
