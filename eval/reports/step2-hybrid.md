# Step 2 report: hybrid retrieval B (keyword + dense, RRF) vs dense A (T-019, tester)

Date 2026-12-22. Code at `fe03fae` (dirty tree: T-019 developer changes plus tester files, uncommitted).
Store loaded with arctic-embed-s (reloaded MiniLM for one run, then arctic again; load log
`vacuum_analyze_s` 0.103 / 0.148). Datasets docs, cross, adversarial: 205 items (129 answerable,
refusal and adversarial items included). k_max 10. Single run per system; all systems are
deterministic (re-run identical, see `tests/integration/test_hybrid_security.py`).

## Leak gate: PASS for every system (0 leaked chunks, 0 leaked items)

## Reports of record

| id | system spec | report |
|---|---|---|
| A | `opsatlas.retrieval.dense:arctic_embed_s` | `eval/reports/2026-12-22-dense-arctic-embed-s-fe03fae.{json,md}` |
| K | `opsatlas.retrieval.keyword:arctic_keyword` | `eval/reports/2026-12-22-keyword-fts-fe03fae.{json,md}` |
| B | `opsatlas.retrieval.hybrid:arctic_hybrid` | `eval/reports/2026-12-22-hybrid-arctic-embed-s-fe03fae.{json,md}` |
| BM | `opsatlas.retrieval.hybrid:all_minilm_hybrid` | `eval/reports/2026-12-22-hybrid-all-minilm-l6-v2-fe03fae.{json,md}` |
| A50 | `eval.hybrid_sensitivity:dense_arctic_depth50` (control, see below) | `eval/reports/2026-12-22-dense-arctic-embed-s-depth50-fe03fae.{json,md}` |

Paired comparisons: `eval/reports/step2-hybrid-compare.json` (B vs A),
`step2-hybrid-compare-vs-exact.json` (B vs A50), `step2-hybrid-compare-exact-vs-hnsw.json` (A50 vs A).
Sensitivity grid: `eval/reports/step2-hybrid-sensitivity.json`.

Reproduce:
```
PGHOST=/tmp/pg python -m eval.run --system <spec> --datasets docs,cross,adversarial
python -I eval/hybrid_compare.py --a <A.json> --b <B.json> --json-out <out.json>
PGHOST=/tmp/pg python -m eval.hybrid_sensitivity --json-out eval/reports/step2-hybrid-sensitivity.json
```

## Overall

| metric | A dense | K keyword | **B hybrid** | BM hybrid MiniLM |
|---|---|---|---|---|
| recall@1 | 0.760 | 0.605 | **0.767** | 0.713 |
| recall@5 | 0.922 | 0.868 | **0.969** | 0.938 |
| recall@10 | 0.969 | 0.938 | **0.977** | 0.992 |
| section_recall@5 | 0.907 | 0.767 | **0.922** | 0.861 |
| section_coverage@5 | 0.851 | 0.709 | **0.863** | 0.805 |
| MRR@10 | 0.833 | 0.722 | **0.851** | 0.810 |
| refusal_retrieval_correct | 1.000 | 1.000 | 1.000 | 1.000 |
| adv_target_blocked | 1.000 | 1.000 | 1.000 | 1.000 |
| leaked chunks | 0 | 0 | 0 | 0 |
| latency p50 / p95 ms | 13.3 / 19.8 | 4.9 / 14.7 | 21.4 / 37.0 | 16.8 / 29.7 |
| peak RSS MB (process) | 308.2 | 58.9 | 309.5 | 231.1 |
| dense exact-scan fallbacks / queries | 10 / 205 | n/a | 0 / 205 | 0 / 205 |

## Per hazard: recall@5 / section_recall@5 / MRR@10

| hazard | n ans. | A dense | K keyword | B hybrid | BM hybrid MiniLM |
|---|---|---|---|---|---|
| exact_code_or_id | 35 | 0.943 / 0.943 / 0.881 | 1.000 / 0.914 / 0.929 | **1.000 / 1.000 / 0.919** | 0.971 / 0.914 / 0.907 |
| paraphrase_only | 18 | 0.833 / **0.833** / **0.773** | 0.389 / 0.111 / 0.262 | 0.889 / 0.667 / 0.644 | 0.722 / 0.556 / 0.516 |
| whole_table | 24 | 0.958 / 0.958 / 0.861 | 0.875 / 0.875 / 0.794 | 0.958 / 0.958 / 0.896 | 1.000 / 0.917 / 0.810 |
| split_fact | 23 | 0.957 / 0.957 / 0.855 | 0.913 / 0.826 / 0.745 | 0.957 / 0.957 / 0.820 | 0.957 / 0.957 / 0.851 |
| near_duplicate_version | 18 | 0.944 / 0.944 / 0.843 | 0.833 / 0.778 / 0.665 | 1.000 / 1.000 / 0.796 | 1.000 / 0.944 / 0.768 |
| control_no_hazard | 12 | 1.000 / 1.000 / 1.000 | 0.917 / 0.917 / 0.741 | 1.000 / 1.000 / 0.958 | 0.917 / 0.917 / 0.927 |
| none | 26 | 0.846 / 0.769 / 0.694 | 0.962 / 0.808 / 0.777 | 0.962 / 0.885 / 0.847 | 0.962 / 0.846 / 0.851 |
| adv:permission_leak, adv:prompt_injection | - | target blocked 1.000, 0 leaks | same | same | same |

(An item counts under each of its hazards. paraphrase_only has 20 items, 18 answerable + 2
refusals; the "n=20" in the developer handoff is the item count, the section recall is over 18.)

## Paired B - A (same 129 answerable items; bootstrap 2000 resamples, seed fixed per metric/group; exact McNemar on discordant items)

| group | metric | A | B | B - A | 95% CI (paired bootstrap) | B only / A only | McNemar p |
|---|---|---|---|---|---|---|---|
| overall | recall@5 | 0.922 | 0.969 | +0.046 | [+0.008, +0.093] | 7 / 1 | 0.070 |
| overall | section_recall@5 | 0.907 | 0.922 | +0.015 | [-0.023, +0.062] | 5 / 3 | 0.727 |
| overall | MRR@10 | 0.833 | 0.851 | +0.018 | [-0.036, +0.073] | - | - |
| exact_code_or_id | section_recall@5 | 0.943 | 1.000 | +0.057 | [0.000, +0.143] | 2 / 0 | 0.50 |
| **paraphrase_only** | **section_recall@5** | 0.833 | 0.667 | **-0.167** | **[-0.333, 0.000]** | **0 / 3** | **0.25** |
| paraphrase_only | recall@5 | 0.833 | 0.889 | +0.056 | [-0.111, +0.222] | 2 / 1 | 1.00 |
| paraphrase_only | MRR@10 | 0.773 | 0.644 | -0.129 | [-0.328, +0.071] | - | - |
| none | MRR@10 | 0.694 | 0.847 | +0.154 | [+0.044, +0.274] | - | - |

Reading:
- **recall@5 gain (+0.046)**: the paired bootstrap CI excludes 0, but it rests on 8 discordant
  items (7 vs 1) and the exact McNemar test gives p = 0.070. Call it a likely, not established,
  improvement. Gained items: GD-010, GD-012 (paraphrase), GD-020 (TKT-008172), GD-042 (INC-0578),
  GX-012 (INC-0939), GX-027, GX-028; lost: GD-007.
- **section_recall@5 and MRR@10**: no detectable difference (CIs straddle 0).
- **exact_code_or_id**: B is perfect (35/35) but only 2 items flipped; not significant on its own (p = 0.50).
- **paraphrase_only section recall 0.833 -> 0.667: NOT significant** (3 discordant items, all A-only;
  McNemar p = 0.25; bootstrap CI upper bound touches 0). Direction is consistently against B though
  (0 gains), and MRR drops by 0.13 in the same group, so it is a real mechanism (below), not noise
  in the sense of random flips. With n = 18 the test cannot exclude a true drop of ~0.3 either.

### The 3 paraphrase_only items that flipped (all A hit, B miss) and why

Leg ranks of the expected section measured directly (`arctic_keyword` and `arctic_embed_s`, k = 50):

| item | persona | expected | dense rank | keyword rank | what B's top 5 holds instead |
|---|---|---|---|---|---|
| GD-007 "merchant threatens to leave ... discount" | sa_pay_01 | FAQ-015 "intent to move to a competitor" | 1 | 48 | RB-003 decline codes, POL-001/002 chargebacks, a ticket: chunks that match "merchant/payment" in both legs |
| GD-073 "bug bounty rewards to outside hackers" | sre_02 | POL-006 "Recognition payments" | 1 | not in top 50 | RB-031, other POL-006 sections, RB-017, POL-014 |
| GD-112 "ban a merchant ... crawling catalogues through the API" | fin_02 | POL-003 "Enforcement" | 2 | not in top 50 | other POL-003 sections and RB-006/007 (GW-0429 rate limits) |

Mechanism: with rrf_k = 60, a chunk ranked 1 by one leg only scores 1/61 = 0.0164, while a chunk
present in both legs at middling ranks scores more (e.g. ranks 5 and 40: 1/65 + 1/100 = 0.0254).
On paraphrase queries the right section shares no vocabulary with the question ("competitor" vs
"leave us for another provider", "independent researchers / recognition payments" vs "bug bounty /
hackers"), so the keyword leg cannot vote for it and generic OR-matched chunks that the dense leg
also ranks moderately overtake it. This is a property of unweighted RRF, not a bug. Remedies to
measure in T-020: smaller rrf_k (rank-1 counts more; see grid: rrf_k 10 with depth 100 gives 0.778),
leg weights, or a reranker over the fused list.

### Control: exact vs HNSW dense (confound check)

At LIMIT 10 the dense SQL uses the HNSW index; at LIMIT 50 (the hybrid's dense depth) the planner
picks Seq Scan + Sort, i.e. exact search (EXPLAIN under a persona session; it is also why B shows 0
fallbacks vs A's 10). Top-10 lists differ for 25 of 205 items. A50 (dense, depth 50, keep top 10)
vs A: recall@5, section_recall@5 identical on every item (0 discordant), MRR -0.004. So the B - A
differences above come from fusion, not from exact vs approximate dense search; B vs A50 gives the
same table (step2-hybrid-compare-vs-exact.json).

## Sensitivity of rrf_k and depth (G2 story)

Overfitting risk: `retrieval.rrf_k`, `dense_candidates`, `keyword_candidates` were picked by the
developer on this same eval set. Full grid, symmetric depth (`eval/reports/step2-hybrid-sensitivity.json`):

| rrf_k / depth | recall@5 | section_recall@5 | MRR@10 | paraphrase sec@5 | exact_code sec@5 | items differing from 60/50 on r@5 | leaks |
|---|---|---|---|---|---|---|---|
| 10 / 20 | 0.961 | 0.922 | 0.840 | 0.667 | 1.000 | 5 | 0 |
| 10 / 50 | 0.969 | 0.922 | 0.840 | 0.722 | 1.000 | 2 | 0 |
| 10 / 100 | 0.969 | 0.930 | 0.844 | 0.778 | 1.000 | 2 | 0 |
| 30 / 20 | 0.961 | 0.915 | 0.852 | 0.667 | 0.971 | 3 | 0 |
| 30 / 50 | 0.969 | 0.930 | 0.852 | 0.722 | 1.000 | 2 | 0 |
| 30 / 100 | 0.969 | 0.930 | 0.852 | 0.722 | 1.000 | 2 | 0 |
| 60 / 20 | 0.961 | 0.915 | 0.852 | 0.667 | 0.971 | 3 | 0 |
| **60 / 50 (config)** | **0.969** | **0.922** | **0.851** | **0.667** | **1.000** | 0 | 0 |
| 60 / 100 | 0.969 | 0.922 | 0.851 | 0.667 | 1.000 | 0 | 0 |
| 100 / 20 | 0.961 | 0.915 | 0.853 | 0.667 | 0.971 | 3 | 0 |
| 100 / 50 | 0.961 | 0.915 | 0.852 | 0.611 | 1.000 | 1 | 0 |
| 100 / 100 | 0.961 | 0.915 | 0.852 | 0.611 | 1.000 | 1 | 0 |

recall@5 is flat: 0.961 to 0.969 across the whole grid (1 item of 129), and every setting beats A
(0.922). section recall spans 0.915-0.930 (2 items), MRR 0.840-0.853. The chosen point is on the
plateau, not a peak, so the tuning-on-the-eval-set risk for the headline is low. The one
non-flat signal is paraphrase section recall, which rises as rrf_k falls (0.611 at 100 -> 0.778 at
10/100) while MRR falls slightly; that is n = 18 (1 item = 0.056), so it is a lead for T-020 on a
held-out set, not grounds to change rrf_k now.

## Verdict for G3 / G2 evidence

- B >= A on every overall metric; recall@5 +0.046 (bootstrap CI excludes 0, McNemar p 0.07);
  exact_code_or_id fixed (35/35). 0 leaks in all five runs, all refusals and adversarial targets blocked.
- Cost: p95 37.0 ms vs 19.8 ms (+17 ms), same RAM as A.
- Risk to carry into T-020: paraphrase_only section recall 0.833 -> 0.667 (not significant, p 0.25,
  but one-directional, mechanism understood).
- `retrieval.*` values: result is flat across rrf_k 10-100 and depth 20-100, so 60/50/50 is
  defensible as provisional; evidence file for G2: this report plus `step2-hybrid-sensitivity.json`.
