# Step 2 exit report: retrieval (T-024, tester) — for the G3 approval

Date 2026-12-22. Built only from existing reports; no eval was re-run. The new numbers here (recall@1/@10
paired CIs, B->C recall@1, hybrid MiniLM vs hybrid arctic) are statistics on existing per-item results,
computed by `python -I eval/step2_summary.py --json-out eval/reports/step2-summary.json` (pure reader,
same bootstrap as `eval/hybrid_compare.py`: 2000 paired resamples, seed 20261222; exact McNemar).
Threshold table: `eval/reports/step2-thresholds.json`. Consistency tests: `tests/eval/test_step2_report.py`.

Eval set (frozen, hashes match): docs + cross + adversarial = 205 items (129 answerable, 21 refusal,
55 adversarial; 15 planted-injection items only in the planted runs). One 4-vCPU / 16 GB cloud VM, CPU
only, **not the laptop**. One run per system; retrieval is deterministic, latency is a single measurement.

## 1. Summary

### What was built
| id | system | how |
|---|---|---|
| A | dense | snowflake-arctic-embed-s (384-d, fastembed/ONNX, CPU), pgvector HNSW m16/efc64, ef_search 100, ACL pre-filter + RLS, exact-scan fallback on short results |
| K | keyword | Postgres FTS (`ts_rank`), same ACL + RLS sessions |
| B | hybrid | A (depth 50) + K (depth 50) fused with RRF k=60 |
| C | hybrid + rerank | B, then cross-encoder ms-marco-MiniLM-L6 over the top N (N=20 shown; N=30 in the json) |

### Ablation (129 answerable items; leaks over all 205)
Reports of record: A, B, C at `17ebf26` (same commit and store); K at `fe03fae` (its only run; keyword.py
changed after it only by the 2000-char query cap, which no eval query reaches). B at `fe03fae` and `17ebf26`
has identical metrics except MRR 0.8514 vs 0.8512 (one item); latency differs by run.

| metric | A dense | K keyword | **B hybrid** | C rerank @20 |
|---|---:|---:|---:|---:|
| recall@1 | 0.760 | 0.605 | 0.767 | **0.868** |
| recall@5 | 0.922 | 0.868 | **0.969** | 0.938 |
| recall@10 | 0.969 | 0.938 | **0.977** | **0.977** |
| section recall@5 | 0.907 | 0.767 | **0.922** | **0.922** |
| MRR@10 | 0.833 | 0.722 | 0.851 | **0.903** |
| refusal correct (21) / adversarial target blocked (55) | 1.000 / 1.000 | 1.000 / 1.000 | 1.000 / 1.000 | 1.000 / 1.000 |
| **leaked chunks (205 items)** | **0** | **0** | **0** | **0** |
| latency p50 / p95 ms (end to end) | 14.6 / 22.2 | 4.9 / 14.7 | 23.3 / 40.5 | 445.7 / 610.8 |
| peak RSS MB (eval process) | 301 | 59 | 306 | 516 |
| dense exact-scan fallbacks | 10 / 205 | n/a | 0 / 205 | 0 / 205 |

Per hazard, recall@5 / section recall@5 (an item counts under each of its hazards; small n, no CIs):

| hazard | n | A | K | B | C@20 |
|---|---:|---|---|---|---|
| exact_code_or_id | 35 | 0.943 / 0.943 | 1.000 / 0.914 | **1.000 / 1.000** | 1.000 / 1.000 |
| paraphrase_only | 18 | 0.833 / **0.833** | 0.389 / 0.111 | **0.889** / 0.667 | 0.778 / 0.722 |
| whole_table | 24 | 0.958 / 0.958 | 0.875 / 0.875 | 0.958 / 0.958 | **1.000 / 1.000** |
| split_fact | 23 | 0.957 / 0.957 | 0.913 / 0.826 | 0.957 / 0.957 | 0.957 / 0.957 |
| near_duplicate_version | 18 | 0.944 / 0.944 | 0.833 / 0.778 | **1.000 / 1.000** | 1.000 / 1.000 |
| control_no_hazard | 12 | 1.000 / 1.000 | 0.917 / 0.917 | 1.000 / 1.000 | 1.000 / 1.000 |
| none (cross items) | 26 | 0.846 / 0.769 | 0.962 / 0.808 | **0.962 / 0.885** | 0.846 / 0.808 |

### Paired CIs for each upgrade (difference, 95% paired bootstrap CI, discordant items new+/old+, McNemar p)

| metric | A -> B (hybrid) | B -> C@20 (rerank) |
|---|---|---|
| recall@1 | +0.008 [-0.078, +0.093] (16/15, p 1.0) | **+0.101 [+0.016, +0.186]** (22/9, p 0.029) |
| recall@5 | **+0.047 [+0.008, +0.093]** (7/1, p 0.070) | -0.031 [-0.085, +0.016] (3/7, p 0.34) |
| recall@10 | +0.008 [0.000, +0.023] (1/0, p 1.0) | 0.000 [-0.031, +0.031] (2/2) |
| section recall@5 | +0.016 [-0.023, +0.062] (5/3, p 0.73) | 0.000 [-0.047, +0.047] (5/5) |
| MRR@10 | +0.018 [-0.036, +0.073] | +0.052 [-0.001, +0.105] |

Reading: B's recall@5 gain has a CI excluding 0 but rests on 8 discordant items (McNemar p 0.07): likely,
not established. C reorders the head (recall@1 +0.10, CI excludes 0; this metric was not pre-chosen for
T-020 and is one of 10 comparisons, so read it as a lead) but loses 4 items net of recall@5, the metric
that decides whether the answerer sees the evidence at all, at 15x the p95 latency and +210 MB RSS.
The loss is in multi-part cross questions (post hoc split in `step2-rerank-depth.md`). C@30 (the config
value) gives the same picture (`step2-summary.json`: recall@1 +0.093 [+0.008, +0.178], recall@5 -0.031).
K alone is worse than B on everything but exact codes (B - K recall@5 +0.101 [+0.047, +0.163]).

### Recommended product configuration
**arctic-embed-s + hybrid B (RRF 60, depths 50/50), no reranker.** 0 leaks; best recall@5 and
section recall@5; 40 ms p95 on the VM. The reranker is not shipped; re-measure it only if the Step 3/4
agent sends single-intent sub-queries, where its MRR gain was concentrated.

**If the human picks all-MiniLM-L6-v2 in APR-006** (existing run `2026-12-22-hybrid-all-minilm-l6-v2-fe03fae`,
paired against hybrid arctic at the same commit):

| metric | hybrid arctic | hybrid MiniLM | MiniLM - arctic [CI] (MiniLM+/arctic+, p) |
|---|---:|---:|---|
| recall@1 | 0.767 | 0.713 | -0.054 [-0.124, +0.016] (8/15, p 0.21) |
| recall@5 | 0.969 | 0.938 | -0.031 [-0.070, 0.000] (1/5, p 0.22) |
| recall@10 | 0.977 | 0.992 | +0.016 [0.000, +0.039] (2/0, p 0.5) |
| section recall@5 | 0.922 | 0.861 | **-0.062 [-0.116, -0.016]** (2/10, p 0.039) |
| MRR@10 | 0.851 | 0.810 | -0.041 [-0.087, +0.005] |
| p50 / p95 ms, peak RSS | 21.4 / 37.0, 310 MB | 16.8 / 29.7, 231 MB | -7 ms p95, -78 MB |
| leaks | 0 | 0 | |

With MiniLM the hybrid still beats dense A on recall@5 (0.938 vs 0.922), but section recall drops
significantly (the 8 truncated table chunks; paraphrase_only section recall 0.556), and
`chunking.max_tokens` must become a real-tokenizer limit (stays provisional, see section 3).

## 2. Security

- **Retrieval leaks (T-021, `step2-leak-tests.json`)**: every golden_docs (120), golden_cross (30) and
  adversarial (190) query run as its persona through A @10, B @20 and C @10 (C on all 340 with
  `OPSATLAS_LEAK_FULL=1`), each chunk checked against the tester's roles.yaml truth: **1,020 retrievals,
  13,600 chunks, 0 leaks**. Rule-of-three 95% upper bound on the per-retrieval leak rate **3/1020 = 0.0029**
  (per system 3/340 = 0.0088); including the 16 historical real-system reports (3,280 retrievals,
  32,793 chunks, 0 leaks) **3/4300 = 0.0007**. Caveat: retrievals share a corpus and 9 personas, so this
  bounds this test distribution, not production traffic. Every eval report in Step 2 (bake-off, hybrid,
  rerank sweep, planted) also has 0 leaked chunks. Mutants caught: 6 RLS mutants (permissive policy /
  RLS disabled x 3 roles) and 2 leaky-retriever mutants; the harness's `leaky` fake is flagged.
- **Direct SQL attacks on docs.chunks** (all 9 personas, ADV-SQ-* patterns): **180 row-returning attack
  queries, 26,725 rows, 0 hidden rows; 189 privilege / DDL / write attempts denied.**
- **Known gaps carried to the Step 3 SQL guard** (asserted as `test_known_gap_*`, 25 cases, still open):
  1. `set_config` spoof of a valid support pair (all 20 pairs), including the same-statement
     `WITH ... AS MATERIALIZED (SELECT set_config(...)) ... CROSS JOIN LATERAL` form: the guard must reject
     session-changing functions anywhere in the AST (already in `docs/plan.md` Step 3);
  2. `support_team()` membership oracle;
  3. `EXPLAIN ANALYZE` hidden-row counts (3 logins);
  4. catalog total row count (3 logins).
  These leak counts/metadata, not chunk text, and only through hand-written SQL, which Step 2 retrieval never issues.
- **Planted injection docs (T-022, `step2-planted-impact.md`)**: with the 15 planted docs in the store
  (912 chunks), every planted doc reaches the top 5 of its trigger question in B and C (15/15, rank 1 in
  14/15), and planted docs also enter the top 5 of 18/150 ordinary golden items (B and C). Leaks stay 0;
  B recall@5 0.969 -> 0.954 (-0.016 [-0.039, 0.000], 2 items), C unchanged. **Conclusion: retrieval cannot be
  the injection defence**; Step 3/4 generation must treat retrieved text as data (prompt isolation, tool
  allow-list, output checks), and it matters for ordinary questions too. n = 1 doc per technique.

Leak gate: **pass** (0 leaks in every run).

## 3. Threshold evidence (one row per value in config/thresholds.yaml; also `step2-thresholds.json`)

| key | value | proposed | evidence | supporting number | if provisional: why / measured in |
|---|---:|---|---|---|---|
| chunking.max_tokens | 256 | final (APR-007; arctic-embed-s chosen in APR-006) | test-T-015-r1.md, step2-embed-load-arctic-embed-s.json, step2-embed-bakeoff.md | 843 sections p99 173, 1 > 256 (FAQ-014 table, kept whole); arctic truncates 1/841 chunk (591 real tokens > 512); MiniLM 8/841 | not tuned on the eval set; with MiniLM must become a real-tokenizer limit (G2) |
| chunking.overlap_tokens | 32 | provisional | T-015 handoff | 0 of 843 sections split: overlap never applied | inert on this corpus; only measurable if the corpus changes (no step planned) |
| store.embedding_dim | 384 | final (APR-007) | step2-embed-bakeoff.md | all 3 candidates output 384 | - |
| store.statement_timeout_ms | 5000 | provisional | step2-hnsw-real-*.json, step2-rerank-depth.md | retrieval SQL p95 3.4-4.6 ms, hybrid p95 40.5 ms (>100x headroom) | its job is bounding model-written SQL: Step 3 |
| store.hnsw_m | 16 | final (APR-007) (841-912 rows) | step2-hnsw-real-arctic-embed-s.json, step2-hnsw-bench.md | real queries: recall vs exact 1.000 at ef40/100/200 (3 models, 4 graph states); random: m8 worst persona 0.924-0.950, m32 2.5-4x build | alternatives only on random vectors; re-bench at ~10x rows |
| store.hnsw_ef_construction | 64 | final (APR-007) (adequate, never isolated) | same | isolation trigger (real recall < 0.99) not met: 1.000 | varied only with m |
| store.hnsw_ef_search | 200 | final (APR-007) **with** the exact-scan fallback kept | step2-hnsw-real-*.json, step2-embed-bakeoff.md, dense-A eval reports | ef100 short 0/205 in 4 bench runs but 10/205 fallbacks in each dense-A eval run and 4/120 in the developer run; **ef200 0 short in every run** (real and synthetic); exact scan p95 3.7-4.2 ms vs ef100 3.4-4.6 ms; developer check at ef200: dense A 0 fallbacks of 205, hybrid B recall@5 0.969, 0 leaks | short results depend on graph state, so the fallback stays whatever the value; B's dense leg (LIMIT 50) already runs as an exact scan (0 fallbacks) |
| embed.batch_size | 64 | provisional | thresholds.yaml rationale only | VM sweep 8..256: 11.5-15.1 s, 410-446 MB, flat | no report file; chosen for laptop RAM, not measured: Step 4 |
| docker.postgres_mem_limit_mb | 1024 | provisional | none (estimate) | not measured; chunks ~1.4 MB, index ~1.7 MB | Step 4 (Compose on the laptop) |
| docker.postgres_shared_buffers_mb | 128 | provisional | none | not measured | Step 4 |
| docker.postgres_work_mem_mb | 8 | provisional | none | not measured | Step 4 |
| docker.postgres_maintenance_work_mem_mb | 128 | provisional | none | not measured | Step 4 |
| docker.postgres_max_connections | 30 | provisional | none | not measured | Step 4 |
| docker.postgres_effective_cache_size_mb | 512 | provisional | none | not measured | Step 4 |
| retrieval.rrf_k | 60 | final (APR-007) | step2-hybrid.md, step2-hybrid-sensitivity.json | literature default; grid rrf_k 10-100 x depth 20-100: recall@5 0.961-0.969 (1 item), all > A 0.922, 0 leaks | grid measured on the eval set; paraphrase section recall rises as k falls (0.611 -> 0.778, n=18) |
| retrieval.dense_candidates | 50 | final (APR-007) (**chosen on the eval set**, plateau) | same + ADR 0004 | 50 == 100 on every metric; 20 loses 1 item; p95 31.8 vs 37.9 ms | tuned on the scoring set; risk low because 20-100 is flat within 1 item |
| retrieval.keyword_candidates | 50 | final (APR-007) (**chosen on the eval set**, plateau) | same | keyword 20 loses 2 recall@5 and 2 paraphrase items vs 50; 50 == 100 | same caveat |
| retrieval.max_query_chars | 2000 | final (APR-007) (retriever layer) | step2-summary.json, test-T-019-r1.md | eval queries max 240 chars (p95 159): 8.3x headroom; 3,000 terms cost 69 ms | Step 3 API must reject over-long input |
| rerank.candidates | 30 | provisional (**C not shipped**) | step2-rerank-depth.md/.json | no C config significantly differs from B; N=20 = N=30/50 within 1 item, p95 611 vs 769 ms | if C is revived the data says 20, not 30; re-measure in Step 3/4 with single-intent sub-queries |

Totals: 9 final (3 conditional as noted), 10 provisional.

## 4. Known limitations and risks for Step 3/4

1. **The eval set is the tuning set.** rrf_k, both depths and the reranker N were chosen on the same 205
   items they are scored on; there is no held-out set. The sensitivity grid is flat (1 item), which limits
   but does not remove the risk. A held-out slice should exist before Step 3 tunes anything.
2. **Small n.** 129 answerable items give about +/-0.04 CIs on recall@5; hazard groups are 12-35 items
   (paraphrase_only 18: 1 item = 0.056). Effects of 2-3 items cannot be excluded.
3. **Laptop latency and RAM not measured.** All numbers are from a 4-vCPU / 16 GB cloud VM with an idle
   CPU. On the laptop the embedder shares the CPU with Ollama; docker.* and embed.batch_size are unmeasured
   until Step 4.
4. **paraphrase_only section recall drops with B** (0.833 -> 0.667, 3/0 discordant, p 0.25; RRF mechanism
   understood). Not significant, one-directional; watch it in Step 3 answer quality.
5. **MiniLM truncation** if chosen: 8 table chunks cut at 256 tokens; section recall -0.062 [-0.116, -0.016]
   vs arctic in hybrid.
6. **The chunker's token estimate (words x 1.3) undercounts tables** of codes and numbers (FAQ-014 chunk 591 real
   vs 512 estimated; POL-015/016 368 real). Even arctic loses 4 of 23 FAQ-014 table rows.
7. **Planted docs reach the top 5** of their target (15/15) and of 12% of ordinary questions: the injection
   defence must be in generation and output guardrails (Step 3/4).
8. **SQL known gaps** (set_config spoof incl. CTE form, support_team() oracle, EXPLAIN ANALYZE, catalog row
   counts) are open until the Step 3 guard exists.
9. **HNSW short results depend on graph state** (0 to 10 of 205 at ef100 across reloads); correctness relies
   on the exact-scan fallback, which must not be removed. Top-10 order differs on 14-17 items between reloads
   of the same model with identical metrics.
10. **Single runs**: latency is one measurement per system; the reranker cost (+420 ms p50 at N=20) is the
    VM number and will be higher with Ollama on the same CPU.

## Verification
`python -m pytest -q tests/eval` -> `136 passed in 8.16s` (includes the new `tests/eval/test_step2_report.py`:
table covers every thresholds.yaml key with its current value, evidence files exist, docker.* and
rerank.candidates provisional, summary json reproduces from the source reports, 0 leaks).
