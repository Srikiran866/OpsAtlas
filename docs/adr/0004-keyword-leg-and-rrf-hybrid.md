# ADR 0004: Keyword leg (Postgres FTS, code-first) and RRF hybrid retrieval

- Status: proposed (T-019 build half). Thresholds `retrieval.*` are provisional until the tester's
  T-019 report (B vs A, paired bootstrap) and a G2 approval.
- Task: T-019 (Step 2 version B). Depends on ADR 0002 (store, tsv column, `docs.fold_codes`) and
  ADR 0003 (dense leg).
- Date: 2026-12-22

## Context
Dense retrieval (A, arctic-embed-s) misses some exact-identifier queries (exact_code_or_id
section recall@5 0.943 in the developer smoke run below). `docs.chunks.tsv` already holds
`to_tsvector('english', docs.fold_codes(text))` with a GIN index, where `fold_codes` appends a joined
token per code (`PAY-4090` -> `pay4090`). Requirements: both legs ACL pre-filtered in SQL, in one
persona transaction; deterministic output; no new dependency.

All numbers below are from `eval.run.run_eval` called in-process (developer smoke runs, 205
docs+cross+adversarial items, k=10, arctic-embed-s loaded, 2026-12-22, one run each, no report
written). They are evidence for the design choice, not the scored report: the tester's T-019
report is the evidence of record. Format: recall@5 / section_recall@5 / mrr@10.

## Decision 1: keyword query semantics, OR of lexemes with code-first ranking
Options:
1. `docs.keyword_query(q)` = websearch_to_tsquery: AND of every term (+ phrases, negation).
2. OR of the query's lexemes, codes kept as their fragments (`pay`, `-4090`, `pay4090`, `4090`).
3. OR of lexemes, codes replaced on the query side by the joined token only, and chunks that
   contain a query code ranked first (then ts_rank_cd, then chunk_id).

Measured:

| option | overall | exact_code_or_id (section r@5) | paraphrase_only (r@5) |
|---|---|---|---|
| 1 AND (`keyword_all`) | 0.054 / 0.047 / 0.047 | 0.086 | 0.000 |
| 3 OR + code-first (`arctic_keyword`) | 0.868 / 0.767 / 0.722 | 0.914 | 0.389 |

Option 1 starves: a natural question ("What does PAY-4090 mean for a refund?") never has all its
words in one chunk, so it returns nothing. Option 2 was probed directly rather than run through the
harness: `PAY-4091` (in no chunk) returned RB-003 first via the `pay` fragment, and the PAY-4090
question ranked POL-002/POL-001 above RB-014, the runbook that contains the code. Option 3 returns
nothing for `PAY-4091` and puts RB-014/FAQ-004 first for the PAY-4090 question.

**Choice: option 3** (`match="any"`, default). `match="all"` stays as an ablation (`keyword_all`).
The score returned is `code_hits + rank/(1+rank)`, monotone with the SQL order, so it reads as
"chunk contains N query codes, plus FTS strength in [0, 1)".

Consequences: a code typed without the dash (`PAY4090`) matches the same chunks (one lexeme) but is
not detected as a code, so it gets no code-first boost (pinned by a test). ts_rank_cd normalization
is left at 0 (no length normalization): not measured; a candidate for T-020 if keyword precision
matters. Codes are detected with the same regex as `docs.fold_codes`.

## Decision 2: fusion, RRF with rank-only inputs
Options: (a) RRF; (b) weighted sum of normalised scores (min-max or z-score per leg); (c) cascade
(keyword only when a code is present). (b) needs a weight and a normalisation that both have to be
tuned, and cosine and ts_rank_cd scales are unrelated; (c) throws away the keyword leg for
paraphrase-heavy questions where it still helps recall. RRF uses only ranks, has one constant with a
standard value, and is the T-019 spec. **Choice: RRF**, score = sum over legs of 1/(rrf_k + rank).

Determinism: sums are compared as exact `Fraction`s (so 1/61+1/63 equals 1/63+1/61); ties are
broken by best single-leg rank, then chunk_id. Each leg is itself ordered deterministically (dense:
distance; keyword: code_hits, rank, chunk_id). A chunk listed twice in one leg counts once.

## Decision 3: one transaction, keyword leg first
Both legs run on the persona login session (RLS) inside one `conn.transaction()`, and both embed
the same `common.ACL_WHERE` text with role/team from roles.yaml. The keyword leg runs first because
the dense leg's exact-scan fallback does `SET LOCAL enable_indexscan = off` for the rest of the
transaction. The query vector is computed before the transaction opens.

## Decision 4: depth and rrf_k (provisional, `config/thresholds.yaml` retrieval.*)
Sweep (rrf_k / dense depth / keyword depth):

| setting | overall | hybrid p95 ms |
|---|---|---:|
| 60/20/20 | 0.961 / 0.915 / 0.852 | 31.9 |
| **60/50/50** | **0.969 / 0.922 / 0.851** | 31.8 |
| 60/100/100 | 0.969 / 0.922 / 0.851 | 37.9 |
| 60/50/20 | 0.953 / 0.907 / 0.849 | 32.4 |
| 60/20/50 | 0.969 / 0.915 / 0.852 | 31.5 |
| 10/50/50 | 0.969 / 0.922 / 0.840 | 33.2 |
| 30/50/50 | 0.969 / 0.930 / 0.852 | 34.2 |
| 120/50/50 | 0.961 / 0.915 / 0.852 | 30.9 |
| dense only (A) | 0.922 / 0.907 / 0.833 | 21.4 |

One item = 0.0078 recall@5, so the settings differ by 0-2 items and were measured on the eval set
itself. Chosen: rrf_k 60 (literature value; 10-60 flat), depth 50 per leg (smallest on the
plateau, below hnsw_ef_search 100, which the retriever enforces).

## Consequences
- Hybrid arctic vs dense arctic (same smoke run): overall 0.969/0.922/0.851 vs 0.922/0.907/0.833;
  exact_code_or_id section recall@5 1.000 vs 0.943. **Regression to watch:** paraphrase_only
  section recall@5 0.667 vs 0.833 (recall@5 0.889 vs 0.833): the keyword leg pulls a lexically
  similar but wrong section of the right document into the top 5. n is small (20 items in the hazard
  group; exact_code_or_id has 43), so the
  tester's bootstrap decides whether this is real; a reranker (version C) is the planned fix.
- MiniLM hybrid (`all_minilm_hybrid`): 0.938 / 0.861 / 0.810, exact_code 0.914, paraphrase r@5 0.722.
- Leaks: 0 in every run above (harness recomputes visibility from roles.yaml).
- Memory: hybrid arctic process peak RSS 309.8 MB (model + harness), keyword-only 58.9 MB; latency
  p50 23.2 / p95 37.3 ms (hybrid), 4.9 / 13.3 ms (keyword) on the 4-vCPU dev VM.
- `opsatlas.embed.load` now runs `VACUUM (ANALYZE) docs.chunks` after each reload (T-017 review F4;
  0.16-1.1 s), so HNSW/planner state no longer depends on autovacuum timing.

## Evidence
Developer smoke runs only (numbers above, reproducible with `eval.run.run_eval` in-process).
Evidence of record: tester's T-019 report in `eval/reports/` (pending).

## Addendum (T-020, from the T-019 tester review F3-F6)
- **F3, the hybrid dense leg is an exact scan at depth 50.** EXPLAIN of `DENSE_SQL` in a persona
  session (sa_pay_01, 386 of 841 chunks visible, `hnsw.ef_search` 100, 2026-12-22): `Index Scan using
  chunks_embedding_hnsw` at LIMIT 10, 20 and 30; `Seq Scan + Sort` at LIMIT 50, the configured
  `retrieval.dense_candidates`. So system B's dense leg is exact (recall 1.0 within the ACL filter),
  which is also why B shows 0 HNSW fallbacks while A (LIMIT 10) shows some. The tester's A50 control
  showed no metric effect. Consequence: B's dense-leg latency is O(visible chunks) and the measured
  p95 does not predict a larger corpus; the planner will switch to the index once the seq scan
  costs more. The earlier text "HNSW with the exact-scan fallback" in the hybrid docstring was wrong
  and is corrected there and in `dense.py`.
- **F4, deterministic dense ties.** The exact-scan SQL (`DENSE_EXACT_SQL`, used by the fallback)
  orders by `distance, chunk_id`. The HNSW SQL cannot take a second sort key without losing the
  index, so `dense.tie_break` re-sorts its rows by (score desc, chunk_id) in Python: the order of
  exactly tied rows is fixed; which of several rows tied exactly at the k-th distance is returned is
  still up to the scan (only possible for byte-identical texts).
- **F5.** `HybridRetriever` rejects `keyword_candidates > keyword.MAX_K` (1000), like `KeywordRetriever`.
- **F6, query length cap.** `retrieval.max_query_chars` (2000, provisional; eval max is 240
  characters). Options: (a) reject over-long queries with an error, (b) truncate, (c) no cap.
  (c) leaves the keyword leg's cost unbounded. (a) would turn a retrieval call into an error that
  the agent loop has to handle, and the tester's hostile-input tests pin "no error" for a
  28 000-character query. **Choice: (b) truncate** in every retriever (dense, keyword, hybrid,
  rerank), counted in `truncated_queries`; the Step 3 API layer should reject long input with a
  message to the user. Text beyond ~2000 characters is already dropped by the 512-token dense
  model and cross-encoders, so truncation changes only the keyword leg.
- Public read-only accessor `conns` (persona id -> open session, a `MappingProxyType`) on the dense,
  keyword, hybrid and rerank retrievers; `DenseRetriever._conns` stays as a deprecated alias until
  `tests/integration/test_dense_retriever_security.py` switches.
