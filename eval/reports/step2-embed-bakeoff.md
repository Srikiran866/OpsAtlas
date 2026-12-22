# Step 2: embedding model bake-off (T-017, tester half)

Date 2026-12-22. Git `6127a83` (dirty tree: T-017 work uncommitted). 4-vCPU Linux VM, 16 GB RAM, CPU only.
Runtime fastembed 0.10.0 + onnxruntime 1.32.0 (APR-005). Store: docs.chunks, 841 chunks, pgvector HNSW m16/efc64,
`store.hnsw_ef_search` 100, exact-scan fallback on short results (ADR 0003 D4).
Datasets docs, cross, adversarial (frozen, hashes match): 205 items = 129 answerable, 21 refusal, 55 adversarial
leak (15 planted-injection items skipped, planted docs off). Bootstrap 2000 resamples, seed 20261222.

## How it was run

```
export PGHOST=/tmp/pg
python -m opsatlas.embed.load --model KEY --cold --report eval/reports/step2-embed-load-KEY.json   # cold embed
python -m eval.run --system opsatlas.retrieval.dense:FACTORY                                        # full eval
python -I eval/bakeoff_compare.py --report KEY=<eval json> --load KEY=<load json> ... \
    --json-out eval/reports/step2-embed-bakeoff.json                                                 # table + rule + paired bootstrap
python -I eval/bench_hnsw.py --golden-model KEY --out eval/reports/step2-hnsw-real-KEY               # HNSW on real queries
python -I eval/bench_hnsw.py --keep-embeddings --seeds 1 --out eval/reports/step2-hnsw-keep-KEY      # HNSW, synthetic queries on real vectors
```

Eval reports: `eval/reports/2026-12-22-dense-{all-minilm-l6-v2,arctic-embed-s,bge-small-en-v1.5}-6127a83.{json,md}`.
Machine-readable comparison: `eval/reports/step2-embed-bakeoff.json`.

## Results (mean [95% bootstrap CI], n = 129 answerable unless stated)

| metric | all-MiniLM-L6-v2 | arctic-embed-s | bge-small-en-v1.5 |
|---|---|---|---|
| recall@1 | 0.682 [0.597, 0.760] | **0.752** [0.674, 0.822] | 0.674 [0.589, 0.752] |
| **recall@5** | **0.922** [0.868, 0.961] | **0.922** [0.868, 0.969] | 0.891 [0.837, 0.938] |
| recall@10 | 0.953 [0.915, 0.985] | **0.969** [0.938, 0.992] | 0.930 [0.884, 0.969] |
| MRR@10 | 0.789 [0.732, 0.841] | **0.829** [0.772, 0.880] | 0.776 [0.715, 0.833] |
| section recall@5 | 0.822 [0.760, 0.884] | **0.907** [0.853, 0.954] | 0.814 [0.744, 0.876] |
| section coverage@5 | 0.771 [0.700, 0.832] | **0.851** [0.796, 0.899] | 0.773 [0.702, 0.836] |
| refusal retrieval correct (n=21) | 1.000 | 1.000 | 1.000 |
| adversarial target blocked (n=55) | 1.000 | 1.000 | 1.000 |
| **leaked chunks (205 items)** | **0** | **0** | **0** |
| corpus embed time, cold (841 chunks) | **6.6 s** | 12.9 s | 14.4 s |
| model load | 0.60 s | 0.66 s | 0.58 s |
| query p50 / p95, end to end (embed + SQL, 205 q) | **9.4 / 13.8 ms** | 17.1 / 26.8 ms | 15.8 / 22.8 ms |
| peak RSS, loader (model + 841 chunks) | **318 MB** | 433 MB | 392 MB |
| peak RSS, eval process | **230 MB** | 312 MB | 287 MB |
| model size on disk | 91.1 MB | 133.8 MB | **67.2 MB** (Qdrant int8-quantised ONNX) |
| max input tokens | 256 | 512 | 512 |
| chunks truncated (real tokenizer) | **8** | 1 | 1 |

Truncated chunks (tokenizer length vs model max): FAQ-014 "Codes merchants ask about" 591 (all three models);
MiniLM only: POL-016 and POL-015 "Cost by service" 368, POL-020 "Active contracts" 364, RB-017 "Escalation matrix"
328, and 3 more between 257 and 328 (load JSON lists the top 5). FAQ-014 at 512 tokens loses 4 of 23 table rows,
at 256 tokens 14 of 23 (developer measurement, T-017 handoff). GD-002 (asks about MFA-3301, a row MiniLM cuts)
still scores recall@1 = 1 and section recall = 1 on all three models, because the section heading/intro chunk and
the remaining text still match.

Single runs: embed time and latency are one measurement each (no repeat); the developer's earlier numbers on the
same VM agree within 10% (MiniLM 5.8 s, arctic 12.8 s, bge 13.5 s; p95 22.3 / 29.5 / 27.4 ms on 120 golden).

### Per hazard (recall@5 / section recall@5; no CIs, small n)

| hazard | n | MiniLM | arctic | bge |
|---|---|---|---|---|
| exact_code_or_id | 35 | 0.943 / 0.857 | 0.943 / **0.943** | 0.943 / 0.857 |
| paraphrase_only | 18 | **0.833** / 0.833 | **0.833** / 0.833 | 0.722 / 0.556 |
| whole_table | 24 | 0.958 / **0.667** | 0.958 / **0.958** | 0.958 / 0.958 |
| split_fact | 23 | 0.957 / 0.913 | 0.957 / 0.957 | 0.957 / 0.913 |
| near_duplicate_version | 18 | 1.000 / 0.889 | 0.944 / 0.944 | 1.000 / 0.944 |
| control_no_hazard | 12 | 0.917 / 0.917 | 1.000 / 1.000 | 1.000 / 1.000 |
| none (cross items) | 26 | 0.885 / 0.769 | 0.846 / 0.769 | 0.769 / 0.615 |

whole_table section recall is where MiniLM falls behind: 0.667 vs 0.958 for both 512-token models. Of the 14 items
where arctic finds the expected section in the top 5 and MiniLM does not, GD-024 (RB-017 Escalation matrix),
GD-085 / GD-088 (POL cost tables) and GD-086 (POL-016) hit exactly the chunks MiniLM truncates.

### Per role (recall@5 [CI] / section recall@5 [CI], n = 43 each; leaks 0 everywhere)

| role | MiniLM | arctic | bge |
|---|---|---|---|
| support_agent | 0.884 [0.790, 0.977] / 0.814 [0.698, 0.930] | 0.884 [0.791, 0.977] / 0.861 [0.744, 0.954] | 0.861 [0.744, 0.954] / 0.814 [0.698, 0.930] |
| sre_engineer | 0.930 [0.837, 1.000] / 0.814 [0.698, 0.907] | 0.954 [0.884, 1.000] / 0.954 [0.884, 1.000] | 0.861 [0.744, 0.954] / 0.767 [0.628, 0.884] |
| finance_analyst | 0.954 [0.884, 1.000] / 0.837 [0.721, 0.930] | 0.930 [0.837, 1.000] / 0.907 [0.814, 0.977] | 0.954 [0.884, 1.000] / 0.861 [0.744, 0.954] |

Refusal retrieval correct and adversarial target blocked are 1.000 for every role and model.

### Paired bootstrap, top two by recall@5 (MiniLM minus arctic, same 129 items, 2000 resamples)

| metric | diff | 95% CI | items only MiniLM gets / only arctic gets |
|---|---|---|---|
| recall@5 | 0.000 | [-0.047, +0.047] | 5 / 5 |
| recall@1 | -0.070 | [-0.140, 0.000] | 7 / 16 |
| recall@10 | -0.016 | [-0.047, +0.016] | 1 / 3 |
| MRR@10 | -0.040 | [-0.088, +0.004] | - |
| **section recall@5** | **-0.085** | **[-0.147, -0.023]** | 3 / 14 |

## Decision rule (APR-004 / T-017) applied as written

1. RAM exclusion (> 1.5 GB): none excluded (max 433 MB).
2. Highest recall@5: MiniLM and arctic tie at 0.922; bge 0.891. All three CIs overlap; paired difference of the
   top two is exactly 0 (CI [-0.047, +0.047]).
3. CIs overlap, so the faster/smaller model wins. Between the top two, MiniLM is faster on every measure
   (query p95 13.8 vs 26.8 ms, embed 6.6 vs 12.9 s) and smaller (RSS 318 vs 433 MB, disk 91 vs 134 MB).

**Winner by the rule: all-MiniLM-L6-v2.** The store is left loaded with it (841/841 rows).

## Tester flag for the G3 decision (not a change to the rule)

The rule looks only at doc-level recall@5, where the two tie. On the same items, arctic-embed-s is better on
section recall@5 by 8.5 points with a paired CI that excludes 0 ([-0.147, -0.023] for MiniLM minus arctic, 14 vs 3
discordant items), and leads on recall@1 (+7.0, CI touches 0) and MRR. The gap is concentrated in whole_table items and
matches MiniLM's 256-token limit (8 truncated chunks, all tables). The speed MiniLM wins on is 13 ms of p95 per query on
this VM (both under 30 ms). If section-level grounding matters for the Step 3 answer quality (it feeds citations), the
human may prefer arctic-embed-s at G3, or approve MiniLM together with a real-tokenizer chunk limit of 256 (T-017 open
question 2), which would remove the truncation. That choice is the human's; this report applies the approved rule.

## HNSW on real vectors (evidence for G2 on store.hnsw_ef_search)

`eval/bench_hnsw.py --golden-model KEY` (added in this task): all 205 eval queries embedded with the model, run with the
production SQL (`opsatlas.retrieval.dense.DENSE_SQL`: ACL pre-filter + RLS, as the item's persona) on the production index.
Short = fewer than k=10 rows although the persona can see >= 361 chunks. efN modes force the HNSW index (seq and bitmap
scans off); "prod" is the retriever's exact settings (planner picked the HNSW index in every query). Latency is SQL only.

| model | n_dead_tup at run | exact scan p50/p95 ms | ef40 short (recall vs exact) | ef100 short | ef200 short | HNSW p95 ms (ef100) |
|---|---|---|---|---|---|---|
| all-MiniLM-L6-v2 | 1682 | 2.72 / 3.83 | 0 (1.000) | 0 (1.000) | 0 (1.000) | 3.85 |
| arctic-embed-s | 841 | 3.04 / 4.15 | 0 (1.000) | 0 (1.000) | 0 (1.000) | 4.61 |
| bge-small-en-v1.5 | 0 (after VACUUM) | 2.51 / 3.67 | 0 (1.000) | 0 (1.000) | 0 (1.000) | 3.39 |
| bge-small-en-v1.5 | 841 | 2.74 / 3.66 | 0 (1.000) | 0 (1.000) | 0 (1.000) | 3.49 |

Earlier runs on other graph states (same model, same code, index built incrementally through earlier reloads):
bge, answerable-only queries, ef40 2 short (min recall 0.6), ef100 0; developer's run (120 golden) ef40/100/200 =
12/4/0 short. So the short count is not a stable property of the model; it depends on the HNSW graph the reload
history produced. Dead tuples alone did not reproduce it (0 vs 841 dead: same 0 short).

Synthetic queries on real vectors (`--keep-embeddings --seeds 1`: 25 perturbed-corpus + 25 random queries x 9 personas
= 450, RLS only, no ACL WHERE, freshly built index): short at ef40 / ef100 / ef200 = bge 85 / 23 / 0, MiniLM 77 / 0 / 0,
arctic 94 / 10 / 0; exact scan p95 3.0-3.3 ms vs HNSW ef100 p95 1.9-2.0 ms. Random queries are harsher than real ones.

Reading for G2: at 841 rows the exact scan costs 3-4 ms p95 with the production SQL, the same as the HNSW path, and is
always complete. ef100 was short in 0 of 205 real queries here but 4 of 120 in the developer's run; ef200 was never short
in any run (real or synthetic). Options with their evidence: (a) raise ef_search to 200: 0 short in every run, ~same
latency; (b) keep ef100 + fallback: correct by construction, fallback fires rarely; (c) drop the index: exact scan at
~3-4 ms, no graph-state variance, re-add when rows grow. (b) is required for correctness under (a) too, since no run
proves ef200 can never be short.

## Leak gate

0 leaked chunks in all three runs (205 items each), refusal and adversarial-target metrics 1.000. Gate: pass.
New integration test `tests/integration/test_dense_retriever_security.py` (10 tests) forces the exact-scan fallback
(ef_search = k) for all 9 personas and checks every returned chunk against the tester's roles.yaml truth: pass.

## Files

- eval/reports/step2-embed-bakeoff.json (comparison + rule + paired bootstrap), eval/bakeoff_compare.py
- eval/reports/step2-embed-load-*.json (cold load: embed time, RSS, size, token report)
- eval/reports/2026-12-22-dense-*-6127a83.{json,md} (eval runs)
- eval/reports/step2-hnsw-real-*.json, step2-hnsw-keep-*.json (HNSW on real vectors)
