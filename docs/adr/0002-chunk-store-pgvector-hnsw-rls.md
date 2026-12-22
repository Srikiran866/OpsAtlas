# ADR 0002: Chunk store in Postgres (`docs` schema), HNSW vector index, code-aware tsvector, RLS

- Status: accepted for Step 2 (all `store.*` / `docker.*` values provisional, G2 pending)
- Task: T-016 (spec APR-004)
- Date: 2026-12-22

## Context
Chunks from T-015 (`build/ingest/chunks.jsonl`): 841 rows for the corpus, 912 with the 15
planted-injection docs. Access must be enforced twice (APR-004): a pre-filter in every search
query and row-level security on the table. A persona session should later reach both tools (docs
search and Text-to-SQL) with one login and one `app.user_id`/`app.team_id` context. pgvector 0.6.0
is installed (no iterative index scans; that arrived in 0.8). The embedder is not chosen yet
(T-017), so the vector column is nullable and its dimension is a config placeholder (384).

Visible chunks per persona, measured under RLS (841 / 912 rows): support 361-391 / 402-436,
SRE 506 / 551, finance 325 / 356. Finance is the most selective persona (39% of rows).

## Decision 1: where the table lives
Options: (a) a separate database; (b) `public` in `opsatlas`; (c) schema `docs` in `opsatlas`.
**Choice (c).** Same database and login roles as the ops tables, so one persona session and the
existing `opsatlas_rls.support_team()` helper serve both tools. Not `public`: its 11 tables are a
contract fixed by roles.yaml `database.tables` and the 120 Text-to-SQL golden items; a separate
schema keeps chunks out of that surface (`USAGE` on `docs` is a separate grant) and avoids name
clashes. Not a separate DB: two connections per persona and a duplicated RLS helper.
Consequence: `data/sql/load.sh` drops the whole database, so it must be followed by
`schema.sql` + `rls.sql` + the loader (docker-init.sh does this; locally run
`python -m opsatlas.store.loader --init-schema`).

## Decision 2: vector index type
Bench (`/tmp` script, not shipped; numbers below): dim 384 random unit vectors in every row,
50 queries (25 near an existing vector, 25 random), top-10 by cosine distance, run **as each of
the 9 personas through RLS**, recall@10 against the exact (seq-scan) result for that persona.
Index use forced with `enable_seqscan = off`; with defaults the planner also picks HNSW for all 9.
Random vectors have no cluster structure, so they are the hard case for both index types.

| Config | Build | Size | min recall@10 (841 / 912 rows) | short results (of 450) | p50 max |
|---|---:|---:|---:|---:|---:|
| exact (no index) | - | - | 1.000 / 1.000 | 0 | 2.3 / 3.0 ms |
| HNSW m16 efc64, ef_search 40 | 0.25-0.39 s | 1.7-1.8 MB | 0.924 / 0.926 | 2 (finance, 9 rows) | 1.5 / 1.2 ms |
| HNSW m16 efc64, ef_search 100 | same | same | **0.994 / 1.000** | **0** | 1.7 / 2.2 ms |
| HNSW m16 efc64, ef_search 200 | same | same | 1.000 / 1.000 | 0 | 2.2 / 2.3 ms |
| IVFFlat lists 1, probes 1 | 21-24 ms | 1.4 MB | 1.000 (planner ignores the index) | 0 | 2.0 / 1.8 ms |
| IVFFlat lists 30, probes 1 | 24-29 ms | 1.5-1.6 MB | 0.120 / 0.100 | 66 / 65 | 0.8 ms |
| IVFFlat lists 30, probes 10 | same | same | 0.538 / 0.512 | 0 | 0.9 / 1.0 ms |

Options: HNSW, IVFFlat, no index (exact scan).
**Choice: HNSW (`vector_cosine_ops`, m 16, ef_construction 64), queried with
`hnsw.ef_search = 100`.**
- IVFFlat is rejected: its centroids are trained from the rows present at `CREATE INDEX`. Our
  embeddings are NULL until T-017, so an index built by `schema.sql` would have no training data,
  and every re-embed would need a rebuild. At this size the only accurate IVFFlat setting
  (lists 1) is a full scan that the planner does not even use; lists 30 loses 46-90% recall.
- HNSW builds on an empty table, inserts incrementally as T-017 fills embeddings, and reaches
  recall@10 >= 0.994 for every persona at ef_search 100 within 2.2 ms.
- pgvector 0.6 applies the RLS / pre-filter predicate **after** the index scan. With the default
  ef_search 40 a persona with ~40-46 % of rows hidden got 9 rows instead of 10 on 2 of 450 queries
  (finance in the first one-seed run; sa_pay_01 / sa_idn_01 / sa_pay_01 in the 3-seed re-run,
  eval/reports/step2-hnsw-bench.md: 2-4 short results per 450 at ef 40, 0 at ef 64 and 100).
  ef_search 100 covers it with margin; the search tool (T-018) must `SET LOCAL hnsw.ef_search`
  from `store.hnsw_ef_search` and request a k well below ef_search.
- Exact scan is as good at this size (recall 1.0, p50 <= 3.0 ms). It is the fallback: if the
  T-017 re-run with real embeddings shows recall@10 < 0.99 for any persona at ef_search 100,
  either raise ef_search or drop the index (corpus growth to ~10k rows would re-open this ADR).

## Decision 3: keyword index and codes
`tsv tsvector GENERATED ALWAYS AS (to_tsvector('english', docs.fold_codes(text))) STORED` with a
GIN index. The default parser turns `PAY-4090` into `pay` + the signed integer `-4090`, so the
query `4090` or `PAY4090` would miss it. Options: (a) `simple` config (loses stemming for prose);
(b) a custom text-search parser (C extension, not in the pgvector image); (c) fold codes in SQL
before `to_tsvector` (chosen). `docs.fold_codes` appends two tokens after every
`[A-Za-z]{2,6}-digits(-digits){0,2}`: `PAY-4090 PAY4090 4090`. `docs.keyword_query(q)` applies
the same folding to the query (`websearch_to_tsquery`), so `PAY-4090`, `pay-4090`, `PAY4090`
and `4090` match, and `PAY-4091` does not. Corpus code survey (841 chunks): TKT 600, RB 225,
POL 169, INC 149, PM 125 (+20 `PM-YYYY-NNN`), FAQ 105, PAY 69, ... all inside the pattern.
Checked by `test_code_tokenisation` (15 cases incl. INC-0587, SHP-6611, PM-2026-016) and
`test_codes_in_corpus_match_via_gin` (GIN result == substring result for 3 corpus codes).

## Decision 4: RLS model
`allowed_roles` (computed at ingest by `opsatlas.ingest.acl` and checked against front matter) is
stored per chunk. Policies: SRE `allowed_roles @> {sre_engineer}`, finance
`@> {finance_analyst}`, support `@> {support_agent}` AND a consistent context AND tickets only of
`opsatlas_rls.support_team()`. Same-team is the only persona-dependent rule in roles.yaml and
applies only to tickets, so this reproduces `visible(persona, doc)` exactly; the alternative,
re-encoding every roles.yaml matcher in SQL, duplicates the rule engine and can drift.
ENABLE + FORCE; SELECT-only grants; `@>` (not `= ANY`) so the GIN index on `allowed_roles`
serves the search pre-filter. Support with an unset or inconsistent context sees 0 chunks (fail
closed), stricter than roles.yaml in the same way as `data/sql/rls.sql`.

## Consequences
- The integration test checks, for all 9 personas, `SELECT chunk_id/doc_id FROM docs.chunks` ==
  the set from `opsatlas.ingest.acl.visible()` (912 rows incl. planted docs), and that
  INSERT/UPDATE/DELETE/TRUNCATE fail with insufficient privilege inside `BEGIN READ WRITE`.
- The table owner is the superuser that runs the loader; superusers bypass RLS, so the app must
  never search as the owner. `opsatlas.store.session` refuses any login that is or belongs to a
  superuser/BYPASSRLS role.
- Changing `store.embedding_dim` requires re-creating `docs.chunks`; the loader refuses to load
  into a column whose dimension differs from the config.

## Evidence
Bench numbers above (run 2026-12-22 on the dev container, Postgres 16 + pgvector 0.6.0). The
bench script is not in the repo (developer lane has no eval/ path); the tester should turn it into
an eval report under `eval/` before G2 so `store.hnsw_*` can cite `evidence:`.
