# Step 2 report: reranker depth sweep, retrieval C vs B (T-020, tester)

Date 2026-12-22. Code at `17ebf26` (tree dirty only with tester files: this report, `eval/rerank_depth.py`,
the two run.py counters, `tests/integration/test_rerank_security.py`). Store loaded with
arctic-embed-s. Datasets docs, cross, adversarial: 205 items (129 answerable). k_max 10. One process
per system, run one after another on an otherwise idle 4-vCPU / 16 GB cloud VM (not the laptop).
Single run per config; every system is deterministic (rerank determinism checked in
`tests/integration/test_rerank_security.py`), only latency varies between runs.

## Leak gate: PASS for every config (0 leaked chunks, 0 leaked items; refusal and adversarial-blocked 1.000 everywhere)

## Reports of record

| config | report (`eval/reports/`) |
|---|---|
| A dense (reference) | `2026-12-22-dense-arctic-embed-s-17ebf26.{json,md}` |
| B hybrid | `2026-12-22-hybrid-arctic-embed-s-17ebf26.{json,md}` |
| C MiniLM @N | `2026-12-22-hybrid-arctic-embed-s_rerank-msmarco-minilm-l6_{10,20,30,50}-17ebf26.{json,md}` |
| C bge @N | `2026-12-22-hybrid-arctic-embed-s_rerank-bge-reranker-base_{10,30}-17ebf26.{json,md}` |
| paired stats + flips | `step2-rerank-depth.json` |

Reproduce:
```
PGHOST=/tmp/pg OPSATLAS_RERANK_N=<N> python -m eval.run --system opsatlas.retrieval.rerank:arctic_hybrid_msmarco
python -I eval/rerank_depth.py --base <B.json> --runs <C*.json> --flips <C@30.json> --json-out eval/reports/step2-rerank-depth.json
python -I eval/rerank_depth.py --base <B.json> --runs <C@10.json> --fuse-sim <C@10.json>
```

## Results

| config | recall@5 | section r@5 | MRR@10 | recall@10 | paraphrase_only section r@5 (n=18) | p50 / p95 ms | peak RSS MB |
|---|---:|---:|---:|---:|---:|---:|---:|
| A dense | 0.922 | 0.907 | 0.833 | 0.969 | **0.833** | 15 / 22 | - |
| **B hybrid** | **0.969** | 0.922 | 0.851 | 0.977 | 0.667 | **23 / 41** | **306** |
| C MiniLM @10 | 0.930 | 0.899 | 0.897 | 0.977 | 0.722 | 299 / 438 | 512 |
| C MiniLM @20 | 0.938 | 0.922 | **0.903** | 0.977 | 0.722 | 446 / 611 | 516 |
| C MiniLM @30 | 0.938 | **0.930** | 0.899 | 0.977 | 0.778 | 583 / 769 | 518 |
| C MiniLM @50 | 0.938 | 0.930 | 0.898 | 0.969 | 0.778 | 759 / 960 | 517 |
| C bge-base @10 | 0.961 | 0.915 | 0.885 | 0.977 | 0.667 | 1396 / 2108 | 2063 |
| C bge-base @30 | 0.961 | 0.915 | 0.890 | 0.985 | 0.667 | 3070 / 4226 | 2063 |

One item = 0.0078 of recall@5 (n=129), 0.056 of paraphrase_only (n=18). Peak RSS is the whole
process (embedder + reranker + harness). bge at N=20/50 not run (task instruction: it is over the
laptop RAM budget whatever its quality).

## Paired C - B (129 answerable items; bootstrap 2000 resamples; exact McNemar on discordant items, C better / B better)

| config | recall@5 Δ [95% CI] (C+/B+, p) | section r@5 Δ [95% CI] (C+/B+, p) | MRR@10 Δ [95% CI] |
|---|---|---|---|
| MiniLM @10 | -0.039 [-0.078, 0.000] (1/6, p=0.125) | -0.023 [-0.062, +0.016] (2/5, p=0.45) | +0.046 [-0.005, +0.095] |
| MiniLM @20 | -0.031 [-0.085, +0.016] (3/7, p=0.34) | 0.000 [-0.047, +0.047] (5/5, p=1.0) | +0.052 [-0.001, +0.105] |
| MiniLM @30 | -0.031 [-0.085, +0.016] (3/7, p=0.34) | +0.008 [-0.039, +0.062] (6/5, p=1.0) | +0.048 [-0.006, +0.099] |
| MiniLM @50 | -0.031 [-0.085, +0.016] (3/7, p=0.34) | +0.008 [-0.039, +0.062] (6/5, p=1.0) | +0.047 [-0.008, +0.099] |
| bge @10 | -0.008 [-0.039, +0.016] (1/2, p=1.0) | -0.008 [-0.039, +0.023] (2/3, p=1.0) | +0.033 [-0.012, +0.080] |
| bge @30 | -0.008 [-0.047, +0.031] (3/4, p=1.0) | -0.008 [-0.047, +0.031] (3/4, p=1.0) | +0.039 [-0.013, +0.092] |

paraphrase_only (n=18), MiniLM @30: section r@5 +0.111 [-0.111, +0.333] (3/1, p=0.63); recall@5
-0.111 [-0.333, +0.111] (1/3, p=0.63); MRR +0.149 [-0.064, +0.340]. bge: section r@5 0.000 at both N.

**No overall difference between any C config and B is significant** (every CI includes 0, every
McNemar p >= 0.125). The direction is consistent: the cross-encoder raises MRR by ~0.05 and lowers
doc recall@5 by 4 items net (MiniLM).

### Where it helps and where it hurts (post hoc split by dataset; read as a hypothesis, 3x3x6 comparisons)

| MiniLM @30 vs B | n | recall@5 | section r@5 | MRR@10 |
|---|---:|---|---|---|
| docs (single-doc questions) | 102 | 0.971 -> 0.961 (2/3) | 0.931 -> 0.961 (4/1, p=0.38) | 0.856 -> **0.936**, Δ +0.081 [+0.030, +0.135] |
| cross (doc + SQL questions) | 27 | 0.963 -> **0.852** (1/4, p=0.38) | 0.889 -> 0.815 (2/4) | 0.835 -> 0.758, Δ -0.077 [-0.240, +0.076] |

MiniLM @10 on cross: section r@5 Δ -0.148 [-0.296, -0.037] (0/4). bge @30 on docs: MRR Δ +0.061
[+0.008, +0.119]. The reranker improves the order for single-doc questions and hurts multi-part
cross questions.

## Items MiniLM @30 changed vs B (recall@5: 7 lost, 3 gained = the developer's "4 lost" net)

Rank = position of the first relevant doc (recall) or expected section (section) in the top 10; ">10" = absent.

| item | dataset / hazard | metric | B rank -> C rank | reason (from the top-5 lists in `step2-rerank-depth.json`) |
|---|---|---|---|---|
| GD-010 | docs / paraphrase_only | r@5 lost | 5 -> 9 | two-part question (RMA + days); CE prefers FAQ-003/FAQ-011 that echo "send goods back"; RB-009 says "consignment", "authorisation" (vocabulary gap) |
| GD-012 | docs / paraphrase_only | r@5 lost | 1 -> >10 | "charged twice" pulls chargeback policy and ticket chunks up; the idempotency runbook (RB-014 "Retrying after timeouts") drops out; the CE does not link "stop it happening" to idempotency keys |
| GD-097 | docs / paraphrase_only | r@5 + sec lost | 5 -> 7 | "bill" matches budget/cost docs (POL-019, POL-016); POL-021 allocation drivers drops |
| GX-004 | cross | r@5 + sec lost | 1 -> 7 | CE fills the top 5 with five sections of PM-005 (payout-delay postmortem); RRF's leg diversity lost; FAQ-001 and TKT-009 pushed down |
| GX-012 | cross | r@5 + sec lost | 1 -> >10 | short postmortem title chunks ("Incident Report ...", "Postmortem INC-...") outrank the policy section POL-010 "4. Postmortems" that holds the deadline |
| GX-013 | cross | r@5 + sec lost | 1 -> 9 | "SEV1 and SEV2 incidents" -> five PM "Severity" sections; the paging policy section drops |
| GX-024 | cross | r@5 + sec lost | 1 -> 8 | "September 2026 cost" -> cost reports POL-015/016/017; POL-021 recharge policy drops |
| GD-007 | docs / paraphrase_only | r@5 + sec gained | 7 -> 1 | competitor-retention FAQ-015 read jointly with the question; hybrid had fraud/chargeback chunks first |
| GD-114 | docs / whole_table | r@5 + sec gained | absent -> 2 | POL-004 "3. Retention schedule" (a table) comes from hybrid rank 11..30 |
| GX-003 | cross | r@5 + sec gained | absent -> 4 | POL-005 "Commitment" promoted from hybrid rank 11..30 |
| GD-073 | docs / paraphrase_only | sec gained | 10 -> 1 | "bug bounty rewards" matched to "Recognition payments" |
| GD-112 | docs / paraphrase_only | sec gained | absent -> 3 | right doc already in B; CE picks the "Enforcement" section |
| GX-029 | cross | sec gained | absent -> 3 | "carry into Q3" matched to "Contingency and reallocation rules" |

Pattern of the losses: 5 of 7 had the right chunk at hybrid rank 1; in 5 of 7 the question has two
parts (or a data part) and the CE scores the part that many chunks of one document family match,
letting that family fill the head. MS MARCO MiniLM is trained on single-intent web questions.

## Cheap hybrids (not built; does the data suggest a follow-up?)

- **Rerank only the top 10**: that is MiniLM @10, measured above: worst recall@5 of the sweep (1/6,
  p=0.125) for most of the MRR gain. No.
- **Fuse CE rank with hybrid rank (RRF, k=60, equal weights)**: simulated offline and exactly from
  the @10 run (C@10's top 10 is a permutation of B's top 10, so both ranks are known per chunk;
  `eval/rerank_depth.py --fuse-sim`): recall@5 0.961 (-0.008, 1/2), section r@5 0.915 (-0.008, 1/2),
  MRR 0.862 (+0.011 [-0.025, +0.046]), paraphrase_only section r@5 0.667 (= B). It recovers the
  recall loss and also cancels the gain: it is B with extra cost. No. Tuning weights on these 129
  items would be fitting the test set.
- **What the data does suggest**: the gain is on single-doc questions and the loss on multi-part
  ones. If Step 3's agent sends the doc retriever single-intent sub-queries (the cross questions'
  doc half only), re-measure C there; that is the only follow-up with a data basis.

## Recommendation: B (hybrid, no reranker) for the product now

1. Quality: no C config differs significantly from B on recall@5, section recall@5 or MRR@10.
   Point estimates trade 4 items of recall@5 (the metric that decides whether the answerer sees the
   evidence at all) for +0.05 MRR (rank order inside a top 5 the LLM reads anyway).
2. Cost: MiniLM adds 280 / 420 / 560 / 740 ms p50 at N = 10 / 20 / 30 / 50 on 4 idle vCPUs, and
   +210 MB RSS. The laptop i5-10300H (4C/8T) is not faster, and in the product the CE shares the CPU
   with Ollama's prompt processing; the laptop number is not measured. bge-base is 3.1 s p50 and
   2.06 GB at N=30, over the ~5 GB stack budget next to a 3-4B model, and no better than MiniLM.
3. paraphrase_only (the reason for C, T-019 F1): A 0.833, B 0.667, C MiniLM@30 0.778 (3/1, p=0.63).
   C does not restore A's level; the gap is 2-3 items of 18 and not significant in either direction.
4. If C is kept for a later step: MiniLM at **N=20** (same overall numbers as 30/50, MRR highest,
   p95 611 ms vs 769 ms); N=10 loses the rank-11..30 rescues (GD-114, GX-003). `rerank.candidates`
   should stay `provisional` until then (G2).

Caveats: one run per config (latency only); 129 answerable items give ~±0.04 CIs on recall@5, so a
real 2-3 item effect cannot be excluded; the docs/cross split is post hoc.
