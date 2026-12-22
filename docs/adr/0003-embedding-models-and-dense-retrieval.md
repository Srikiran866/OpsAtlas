# ADR 0003: Embedding candidates, per-model reload of docs.chunks, dense retriever

- Status: accepted for the T-017 bake-off. The **model choice** itself is decided by the tester's
  bake-off report (`eval/reports/step2-embed-bakeoff.md`, rule in T-017) and recorded in an
  addendum to this ADR; until then `store.embedding_dim` stays provisional.
- Task: T-017 (also T-018 version A). Runtime: fastembed 0.10.0 + onnxruntime 1.32.0 (APR-005).
- Date: 2026-12-22

## Context
841 chunks in `docs.chunks` (one `embedding vector(384)` column + `embedding_model`, HNSW cosine
index, RLS; ADR 0002). Models must run on CPU within the laptop budget (~5 GB for the whole app
stack). e5-small-v2 is not in fastembed's list, so a third candidate had to be picked from it.

## Decision 1: the three candidates
fastembed 0.10.0 `TextEmbedding.list_supported_models()`, English, <= 0.2 GB (listed size):

| fastembed name | dim | max tokens | size GB | note |
|---|---:|---:|---:|---|
| BAAI/bge-small-en-v1.5 | 384 | 512 | 0.067 | candidate 1 (quantised ONNX from Qdrant) |
| sentence-transformers/all-MiniLM-L6-v2 | 384 | 256 | 0.09 | candidate 2 (6 layers) |
| **snowflake/snowflake-arctic-embed-s** | 384 | 512 | 0.13 | **candidate 3** |
| snowflake/snowflake-arctic-embed-xs | 384 | 512 | 0.09 | smaller sibling of arctic-s |
| BAAI/bge-small-en | 384 | 512 | 0.13 | v1, the predecessor of candidate 1 |
| ibm-granite/granite-embedding-small-english-r2 | 384 | 8192 | 0.18 | ModernBERT, vectors not normalised |
| jinaai/jina-embeddings-v2-small-en | 512 | 8192 | 0.12 | dim 512 |
| minishlab/potion-retrieval-32M | 512 | 512 | 0.129 | static embeddings (no attention) |
| minishlab/potion-base-8M | 256 | 512 | 0.03 | static, general purpose |

**Choice: snowflake-arctic-embed-s.** Reasons, in order: (1) dim 384, so all three candidates use
the existing `vector(384)` column and HNSW index, and no schema change biases the comparison;
(2) 512-token input (FAQ-014 is 591 tokens; see Decision 5); (3) a retrieval-trained model with
an asymmetric query instruction, from a different training lineage (Snowflake, 2024) than bge
(BAAI, 2023) and MiniLM (sentence-transformers, 2021), so the bake-off compares three families
instead of two versions of one; (4) apache-2.0. Rejected: bge-small-en v1 (same family as
candidate 1, older; adds little information); arctic-embed-xs (if arctic-s wins, xs is the
natural speed follow-up); jina-v2-small and potion-retrieval (dim 512 needs a separate schema);
granite-small-r2 (largest, un-normalised output, ModernBERT ONNX; a reasonable fourth candidate
if the three are within CI of each other and FAQ-014-style long tables matter). Published
leaderboard numbers are not used as evidence; the bake-off measures on our golden set.
All three load and run (verified 2026-12-22); registry `src/opsatlas/embed/registry.py` pins the
fastembed name, HF source repo, dim, max tokens, pooling and prefixes, and `FastEmbedder` fails
on load if the runtime's dim or truncation length differs from the registry.

## Decision 2: prefixes (query/passage conventions)
fastembed applies no prefixes (`query_embed` = `embed`), so `ModelSpec` does:
- bge-small-en-v1.5 and arctic-embed-s: query `"Represent this sentence for searching relevant
  passages: "` + text; passages unprefixed (model cards).
- all-MiniLM-L6-v2: no prefix on either side (symmetric model).
The cache key hashes the prefixed text, so query and passage vectors never collide.

## Decision 3: how candidates share the one embedding column
Options: (a) a table `docs.chunk_embeddings(model, chunk_id, embedding)`; (b) one vector column
per model in `docs.chunks`; (c) **reload the single column per model** (chosen).
(a) needs a second RLS-forced table, policies and grants, plus a join in every search, and the
HNSW index would mix models unless partial indexes per model are added. (b) changes the
production schema for a one-off comparison and leaves dead columns. (c) needs no schema change;
production has one model anyway. `python -m opsatlas.embed.load --model KEY` writes all 841
vectors and `embedding_model` in one transaction; from the on-disk cache a reload takes < 0.1 s
of embedding (841 hits) plus the UPDATE. Safety: the retriever filters `embedding_model = KEY`
and, on the first query per persona, refuses to run unless every visible chunk carries KEY
(fails closed with the load command in the message). Consequence: candidates run one at a time
(load, eval, load next); two evals of different models cannot run concurrently.

## Decision 4: dense retriever, ACL and short results
`opsatlas.retrieval.dense.DenseRetriever` (factories `bge_small_en_v15`, `all_minilm_l6_v2`,
`arctic_embed_s`) runs through `opsatlas.store.session` as the persona's login (RLS applies) and
also puts the ACL in the WHERE: `allowed_roles @> ARRAY[role]` and, for support agents, tickets
only of their team. Role and team come from roles.yaml, never from the query. Each query is a
transaction with `SET LOCAL hnsw.ef_search` = `store.hnsw_ef_search` (100); k > ef_search is
rejected. Query vectors are computed live (no cache) so measured latency is real.

Measured on the 120 golden doc items, k 10, ef_search 100 (2026-12-22):

| model | HNSW queries short of 10 rows | top-10 overlap with exact scan (mean / min) |
|---|---:|---:|
| bge-small-en-v1.5 | **4** (GD-039 7 rows, GD-076 2, GD-115 3, GD-119 3) | 0.9975 / 0.9 (after fallback) |
| all-MiniLM-L6-v2 | 0 | 1.0 / 1.0 |
| arctic-embed-s | 0 | 1.0 / 1.0 |

bge at ef_search 40 / 100 / 200: 12 / 4 / 0 short queries of 120. This is the ADR 0002 caveat
(pgvector 0.6 filters after the index scan) showing up on real, clustered vectors, which the
random-vector bench did not reproduce. Options: (a) raise ef_search (a G2 threshold change;
200 fixed it for this set only); (b) always exact scan (recall 1.0, the ADR 0002 fallback);
(c) **HNSW first, and if it returns fewer than k rows, re-run the same query as an exact scan
in the same transaction (`SET LOCAL enable_indexscan = off`)** (chosen). (c) never returns a
short list when the persona can see >= k chunks, keeps the index for the common case, and makes
the bake-off compare models rather than index artefacts. The retriever counts `fallbacks`.
`store.hnsw_ef_search` is unchanged and still provisional; the tester's HNSW bench re-run on
real embeddings should decide whether to raise it or drop the index.

## Decision 5: cache and long chunks
Cache: SQLite `build/embed_cache/embeddings.sqlite3`, key sha256(`KEY@fastembed-0.10.0+ort-1.32.0`,
prefixed text), float32 vectors; fresh results are rounded to float32 too, so a hit and a miss
return identical vectors. Model files live in `build/models/fastembed` (gitignored).

Token lengths (all three use the same uncased WordPiece vocabulary; counts incl. [CLS]/[SEP]):
FAQ-014 "Codes merchants ask about" is **591 tokens** (one 23-row table; 497 by the chunker's
words*1.3 estimate). bge-small-en-v1.5 and arctic-embed-s (512) drop the last 79 tokens: table
rows RET-9101, GW-0429, NTF-1402, SRX-3008. all-MiniLM-L6-v2 (256) drops 335 tokens: 14 of 23
rows, including **MFA-3301, which golden item GD-002 asks about**. MiniLM also truncates 7 more
chunks (POL-015/016 368, POL-020 364, RB-017 328, POL-019 297, POL-017/018 264); the 512 models
truncate only FAQ-014. Splitting tables is out of scope here (chunking rule, ADR 0001).

## Evidence (measured 2026-12-22, 4-vCPU cloud VM, not the laptop)
`python -m opsatlas.embed.load --model KEY --cold` (JSON in `build/embed_reports/KEY.json`):

| model | embed 841 chunks (cold) | model load | size on disk | peak RSS (load CLI) | HF revision |
|---|---:|---:|---:|---:|---|
| bge-small-en-v1.5 | 13.5 s | 0.6 s | 67.2 MB | 391 MB | aa8f8b0 |
| all-MiniLM-L6-v2 | 5.8 s | 0.6 s | 91.1 MB | 320 MB | d139546 |
| arctic-embed-s | 12.8 s | 0.6 s | 133.8 MB | 436 MB | e596f50 |

Batch size sweep (arctic-embed-s, 8-256): 11.5-15.1 s, 410-446 MB, flat within noise
(`embed.batch_size` rationale). Query latency through the retriever (120 golden items, incl.
query embedding + SQL, warm): MiniLM p50 9.2 / p95 22.3 ms; arctic-s 16.4 / 29.5 ms; bge
15.0 / 27.4 ms. Quality numbers (recall@5, MRR, CIs) come from the tester's bake-off report.
