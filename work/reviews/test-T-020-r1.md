# Review: T-020 reranker (retrieval C), developer half (round 1, tester)

**Verdict: pass.** 0 leaks in 7 x 205 eval items (B, MiniLM @10/20/30/50, bge @10/30) and in 18
new live security tests; the reranker cannot add a chunk; the text it reads is fetched in the same
persona transaction with the same ACL; snapshots are pinned and checked. Findings F1-F4 are
non-blocking. The product decision (B vs C) is in `eval/reports/step2-rerank-depth.md`: the data
recommends B; that is a measurement outcome, not a code defect.

Scope: `src/opsatlas/retrieval/rerank.py`, `hybrid.py` (`retrieve_with_text`, `TEXT_SQL`), `conns`
accessors in `common.py` / `dense.py` / `keyword.py`.

## 1. Subset guarantee: confirmed

- `rerank_order` (`rerank.py:131-150`) sorts indices `range(len(candidates))` and maps them back, so the
  output is a permutation; chunk_id/doc_id/section are copied from the input, only `score` changes.
  Length mismatch raises (`:137-138`), so a short/long score vector cannot drop or duplicate chunks.
- `RerankRetriever.retrieve` (`:186-197`) returns `rerank_order(head) + tail`, cut to k: a prefix of a
  permutation of the first stage's output. Empty head skips the encoder.
- Live check (new `tests/integration/test_rerank_security.py::test_rerank_top_n_is_permutation_of_hybrid_top_n`,
  9 personas x 5 queries): reranked top 30 has exactly the hybrid top 30's chunk set, top 10 is a
  prefix of the top 30, every chunk visible under the tester's roles.yaml re-implementation.
- Eval: 0 leaked chunks, refusal_retrieval_correct and adv_target_blocked 1.000 in all 6 C runs.

## 2. Text read under ACL in the same transaction: confirmed

- `hybrid.py:60-65` `TEXT_SQL` carries `ACL_WHERE`; executed at `hybrid.py:177-180` inside the same
  `with conn.transaction()` as both legs, on the persona login session (RLS), params from
  `acl_params(ctx)`. A chunk whose text row is not returned is dropped (`hybrid.py:187`), fail closed.
- New `test_text_read_in_same_transaction_and_matches_db` (5 personas, spy on the connection): the
  `chunk_id = ANY` statement is seen, every statement runs INTRANS with one `transaction_timestamp()`,
  and every returned text equals the owner-read `docs.chunks.text` of that chunk_id (no mix-up).

## 3. Pinned revisions: confirmed (fail closed), with F1

`FastCrossEncoder.__init__` (`rerank.py:109-124`) raises if the loaded snapshot directory name is not
the pinned revision, and if the tokenizer truncation differs from the registry. Both snapshots on disk
match (`build/models/fastembed/models--*/snapshots/{a0914435...,2cfc18c9...}`);
`test_live_wrong_snapshot_is_refused` passes.

## 4. No leak / injection path: confirmed

The encoder only receives text already returned under ACL; it returns floats. Hostile queries
(SQL/tsquery metacharacters, 28 000-char query, prompt-injection phrasing) through the reranker for 4
personas: no error, only visible chunks, deterministic output, chunk count unchanged
(`test_hostile_queries_rerank`); the long query increments `truncated_queries`.

## Findings (non-blocking)

- **F1 (low) `rerank.py:114`**: the pin is verified after load, not enforced at download: fastembed
  fetches the hub's current revision, so on a fresh machine an upstream update makes startup fail
  (safe, but not reproducible). Suggest a fetch step that downloads the pinned revision (same pattern
  as the embedder, if it has one) or documenting the manual fix in ADR 0005.
- **F2 (low) `rerank.py:109,114`**: `threads=None` lets ONNX use every core. On the laptop the CE would
  compete with Ollama; if C is ever enabled, the thread count should be config, measured on the laptop.
- **F3 (low) `rerank.py:128`**: `batch_size=len(texts)` = one batch of N x 512 tokens; memory grows with
  N (measured RSS flat at 512-518 MB for N=10..50 with MiniLM, so not an issue at these N).
- **F4 (test strength) `tests/unit/test_rerank.py:161`**: `... or len(ids) < head` makes the head-set
  assertion vacuous whenever k < N (most seeds). The subset and uniqueness asserts above it still hold,
  and the live test now covers the head-set property, so no change required.

## Measurement summary (details: `eval/reports/step2-rerank-depth.md`)

No C config differs significantly from B overall (all paired-bootstrap CIs include 0, McNemar p >=
0.125). MiniLM @30: recall@5 0.969 -> 0.938 (7 lost / 3 gained), MRR +0.048, latency p50 23 -> 583 ms,
RSS +210 MB. bge-base @30: within 1 item of B, p50 3.1 s, 2.06 GB. Recommendation: B.

## Tester changes in this round

- `tests/integration/test_dense_retriever_security.py:79`: `_conns` -> public `conns` (the deprecated
  alias in `dense.py:182-184` can now be removed; developer task).
- New `tests/integration/test_rerank_security.py` (18 tests).
- `eval/run.py`: runtime `truncated_queries` / `reranked_queries` (None when the system has no counter)
  and a row in the markdown report.
- New `eval/rerank_depth.py` (sweep summary, flips, offline RRF-fusion simulation).

Commands:
```
PGHOST=/tmp/pg python -m pytest -q -p no:cacheprovider tests/integration/test_rerank_security.py   -> 18 passed
PGHOST=/tmp/pg python -m pytest -q -p no:cacheprovider tests                                        -> 1566 passed in 143.98s
ruff check tests/integration eval/rerank_depth.py eval/run.py                                       -> All checks passed!
```
