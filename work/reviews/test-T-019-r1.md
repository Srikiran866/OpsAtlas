# Review: T-019 hybrid retrieval, developer half (round 1, tester)

**Verdict: pass.** 0 leaks in 5 x 205 eval items and in 18 new live security tests; both legs carry
the ACL in SQL and run in one transaction; no injection path found; ordering deterministic. Findings
below are non-blocking (F1-F2 are inputs for T-020 / the G2 decision, F3-F6 are minor).

Scope: `src/opsatlas/retrieval/common.py`, `keyword.py`, `hybrid.py` (and the `dense_leg` they call).
Measurement: `eval/reports/step2-hybrid.md`.

## 1. ACL in SQL for both legs: confirmed

- Keyword: `KEYWORD_SQL` (`keyword.py:73-86`, rendered by `_keyword_sql` `:89-90`) puts `common.ACL_WHERE`
  (`common.py:22-25`) in the WHERE of the inner select. Dense: `DENSE_SQL` (`dense.py` WHERE, same
  `ACL_WHERE` text). Role/team come from `acl_params(persona)` (`common.py:46-48`) = roles.yaml, never the
  query. Unqualified columns in `ACL_WHERE` resolve to `docs.chunks` (the `kq` subquery only exposes
  `tsq`, `codes`), checked on the rendered SQL.
- Both run on the persona login session (RLS) via `PersonaConnections.get`.
- Evidence: 0 leaked chunks in A, K, B, BM and the A50 control (205 items each); refusal_retrieval_correct
  and adv_target_blocked 1.000 for all. `tests/integration/test_hybrid_security.py` checks every hit
  against the tester's own roles.yaml re-implementation (`tests/data/datalib.py`) for 4 personas x 17
  hostile queries, keyword and hybrid.

## 2. Same transaction: confirmed

`hybrid.py:124-134`: one `with conn.transaction()` around `keyword_leg` then `dense_leg`; query vector
computed before it (`:120`). New test `test_hybrid_legs_share_one_transaction` (9 personas) wraps the
persona connection in a spy: every leg statement (>= 3: keyword, `set_config hnsw.ef_search`, dense
query) runs with status INTRANS and the same `transaction_timestamp()`.

## 3. No injection via tsquery construction: confirmed

- Query text is only ever a bound parameter (`%(q)s`). The tsquery is built server-side from
  `to_tsvector(...)` lexemes, each wrapped as a quoted tsquery literal with `\` and `'` escaped
  (`keyword.py:58-66`), then cast `::tsquery` (no re-normalisation). Operators in user input (`& | ! : * <->`)
  cannot survive `to_tsvector`, so they never reach tsquery syntax. Code tokens cast in `code_hits` are
  `lower(letters||digits)` from the regex, so only `[a-z0-9]`.
- `CODE_RE` is a constant inlined into a SQL literal; contains no `'` or `%`. The `'\1\2\3\4'` literal
  relies on `standard_conforming_strings = on` (observed `on` in a persona session).
- Live test inputs (all pass: no error, every hit visible, `docs.chunks` row count unchanged, repeat
  call identical): `'); DROP TABLE docs.chunks; --`, `x'); DELETE ... ('a'='a`, `&|!:*`,
  `pay & !refund | (chargeback <-> dispute):*`, quote/backslash mixes, `%(role)s %s %%`, `$tag$`
  dollar quoting, `\1\2` backrefs, unicode/zero-width, 28 000-char repeated word, 5 000-char token,
  `PAY-` + 3 000 digits, 3 000 distinct words. Latency of the worst (3 000 distinct terms) 69 ms.
- `PAY-4090') | ('salary` still ranks exactly the PAY-4090 chunks first (`test_hostile_code_query_matches_nothing_spurious`).

## 4. Deterministic ordering: confirmed, with one caveat (F4)

Keyword `ORDER BY code_hits DESC, rank DESC, chunk_id` (`keyword.py:84`); `rrf_fuse` uses exact
`Fraction` sums, then best single-leg rank, then chunk_id (`hybrid.py:74`). Repeat calls identical for
all hostile queries; the sensitivity grid's 60/50/50 cell reproduced the report run exactly.

## Findings

- **F1 (medium, measurement) paraphrase_only section recall 0.833 -> 0.667 (B vs A).** Not significant
  (0/3 discordant, McNemar p 0.25, paired bootstrap CI [-0.333, 0.000]) but one-directional. Items GD-007,
  GD-073, GD-112: expected section is dense rank 1/1/2 and keyword rank 48 / absent / absent; unweighted
  RRF lets both-leg mid-rank chunks (e.g. 1/65+1/100) beat a single-leg rank 1 (1/61). Lower rrf_k
  improves it on this set (0.778 at 10/100). Recommend T-020 measure rrf_k / leg weights / a reranker on
  held-out data; do not retune on this set.
- **F2 (low, G2) `retrieval.*` tuned on the eval set.** Grid rrf_k {10,30,60,100} x depth {20,50,100}:
  recall@5 0.961-0.969 (1 item), section recall 0.915-0.930, MRR 0.840-0.853, 0 leaks everywhere.
  60/50/50 is on the plateau. Evidence for the G2 approval: `eval/reports/step2-hybrid.md`,
  `eval/reports/step2-hybrid-sensitivity.json`. `config/thresholds.yaml` `evidence:` can point there (developer).
- **F3 (info) Hybrid dense leg is an exact scan, not HNSW.** At LIMIT 50 the planner chooses Seq Scan +
  Sort (EXPLAIN in a persona session); at LIMIT 10 it uses `chunks_embedding_hnsw`. Hence 0 fallbacks in B
  vs 10 in A. Control A50 shows no metric effect (0 discordant items vs A). Harmless at 841 chunks, but
  the ADR 0004 / hybrid docstring "HNSW with the exact-scan fallback" is not what runs; the latency
  number will not scale with corpus size the way the docstring implies. Document in ADR 0004.
- **F4 (low) Dense ORDER BY has no tie-break** (`dense.py:73`, `ORDER BY embedding <=> %(q)s::vector`).
  Exact-duplicate texts (near_duplicate_version docs) can tie; order then depends on scan order. Adding
  `, chunk_id` is free on the exact path (would block HNSW index use on the HNSW path, so only for the
  fallback/exact SQL). Not observed to flip anything in this run.
- **F5 (low) Hybrid bypasses keyword `MAX_K`.** `hybrid.py:125` calls `keyword_leg` with
  `max(k, keyword_candidates)`; `hybrid.py:97` only checks `>= 1`. Config-bound today; add an upper bound
  in `__init__` for symmetry with `KeywordRetriever` (`keyword.py:45`).
- **F6 (info) No query length cap.** 3 000 distinct terms cost 69 ms; fine now, but the API layer should cap
  query length before Step 3 exposes it to users.
- **Tester-side:** the developer kept `DenseRetriever._conns` (`dense.py:147`) for my T-017 test. No public
  per-persona connection accessor exists on `DenseRetriever` (`PersonaConnections.conns` is public but
  reached through private `_pool`), so `tests/integration/test_dense_retriever_security.py:79` still reads
  `_conns`. Request (developer): a public `connection(persona_id)` or `conns` property on the retrievers;
  I will switch the test then.

## Tester-side changes in this task

- `eval/run.py`: T-017 F3 done: `runtime.fallbacks` and `runtime.retriever_queries` (`getattr`, None if
  absent), and a row in the markdown metrics table.
- New `eval/hybrid_compare.py` (paired bootstrap B-A per hazard, exact McNemar, flip lists),
  `eval/hybrid_sensitivity.py` (rrf_k x depth grid; `dense_arctic_depth50` control).
- New `tests/integration/test_hybrid_security.py` (18 tests); 2 tests appended to `tests/eval/test_harness.py`.
- Reports: see `eval/reports/step2-hybrid.md`.

## Commands

```
PGHOST=/tmp/pg python -m pytest -q -p no:cacheprovider tests/integration/test_hybrid_security.py
18 passed in 10.85s
PGHOST=/tmp/pg python -m pytest -q -p no:cacheprovider tests
1102 passed in 54.33s
ruff check eval/hybrid_compare.py eval/hybrid_sensitivity.py tests/integration/test_hybrid_security.py tests/eval/test_harness.py eval/run.py
All checks passed!
```
