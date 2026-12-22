# ADR 0001: Structure-aware, section-first chunking

- Status: accepted for Step 2 (thresholds provisional, G2 pending)
- Task: T-015 (spec APR-004)
- Date: 2026-12-22

## Context
Retrieval A/B/C (T-017..T-020) index chunks of the 150-doc corpus (data/docs/corpus). Golden
items cite answers by section, 28 docs carry the `whole_table` hazard (the answer needs a whole
table row or a comparison across rows) and 52 the `split_fact` hazard (two sections are needed).
Measured section lengths over 843 sections (693 `##` plus 150 title sections), 41,460 tokens:
p50 40, p75 65, p90 100, p95 107.9, p99 173.2, max 502; 28 sections over 128, 8 over 192, 1 over
256. Token definition for these section numbers: `round((body words + heading words) x 1.3)`,
where words are whitespace-separated runs (the corpus_stats.json estimator), the heading is the
`##` text (the doc title for a title section), and percentiles use linear interpolation (numpy
default). Body-only words give p99 169.2 and max 497. (T-015 first cited p90 101, p95 109,
p99 186; corrected in T-015b after the tester's recount in work/reviews/test-T-015-r1.md. The
decision does not change: it rests on the >128 / >256 counts, which were right.) 108 tables, largest 497 tokens (FAQ-014), next 238 (RB-017). Hardware: the
embedder runs on CPU; small CPU embedders accept 256 (MiniLM) to 512 (bge-small/e5-small)
word pieces.

## Options
1. **Fixed-size windows** (e.g. 128 or 256 tokens, 10-20% overlap) over the whole doc. Simple, but
   cuts tables and numbered procedures at arbitrary points and mixes sections in one chunk, which
   breaks the whole_table items and blurs section-level citations.
2. **Section-first, structure-aware** (chosen): one chunk per `##` section; long sections split
   between blocks (paragraph, list, table, code), never inside a table; overlap only between parts
   of one split section.
3. **Semantic chunking** (embedding-similarity breakpoints). Needs the embedder at ingest, adds
   a model dependency and non-determinism to ids before the embedder is even chosen (T-017).
4. **Whole document per chunk**. Doc p90 is 399 tokens and max 1,095, over the embedder limit,
   and top-k would return whole docs, so ranking quality cannot be measured per section.

## Choice
Option 2, implemented in `src/opsatlas/ingest/chunker.py`:
- Split on `##` (CommonMark ATX: 0-3 spaces of indent allowed except under a list item; a
  closing `#` run needs a space before it, so `## C#` is `C#`; `##` inside any fence is never a
  heading); text under `#` before the first `##` is the title section. Empty sections give
  no chunk (2 of 843 in the corpus, both empty title sections).
- Blocks: table (GFM: a `|`-led line, or a header line with `|` followed by a delimiter row, so
  leading pipes are optional; rows continue while lines contain `|`), fenced code (closed only by
  the same character with at least the opening length; an unclosed fence runs to the end), list (nested items, indented continuation
  lines and blank lines inside items), paragraph. A paragraph ending in `:` right before a list is
  bound to it, so a numbered procedure keeps its lead-in.
- Sections that fit `max_tokens` stay whole. Longer ones are packed greedily by block. Tables and
  code are atomic even when larger than `max_tokens`; an over-long list splits only between
  top-level items, an over-long paragraph only between sentences.
- Overlap: each later part of a split section starts with up to `overlap_tokens` of the previous
  part's trailing prose (whole paragraphs, else whole sentences; none if no sentence fits). Tables
  and lists are never repeated.
- Every chunk text starts with `# <title>` and `## <section>` (counted in `tokens`), so a chunk
  like "Symptoms" is self-describing for BM25 and dense retrieval.
- `chunk_id = sha256(doc_id \x1f section \x1f part_index)[:16]`: deterministic, independent of
  other docs, and unchanged when an unrelated section changes. Duplicate headings in a doc are
  rejected at parse time so ids cannot collide; the run also checks global uniqueness.
- `allowed_roles` is computed from data/common/roles.yaml (`src/opsatlas/ingest/acl.py`) and the
  run stops if it differs from the front matter. The chunk carries `owner_team` for the support
  same-team rule enforced later in the data layer (T-016).

Starting thresholds (config/thresholds.yaml, `provisional: true`, evidence null):
`max_tokens = 256`, `overlap_tokens = 32`. At 256 every prose section of the corpus stays whole;
the only chunk over 256 is the 497-token FAQ-014 table section (512 with prefix).

## Consequences
- Measured (T-015): 150 docs -> 841 chunks; tokens min 9, p25 32, median 49, p75 77, p90 103,
  p95 117, p99 183, max 512, total 49,026 (about 6.5k of that is heading prefixes). 0 sections
  split, so overlap is not exercised on the current corpus; it is covered by unit tests. With
  `--with-planted`: 165 docs -> 912 chunks. Ingest takes 0.23 s and 21 MB RSS.
- 0 of the tables in the 28 whole_table docs are split (unit test, also with a 40-token limit).
- 209 chunks are under 32 tokens (mostly title sections such as "**Owner:** ... **Service:** ...",
  median 30). They may add noise in top-k; T-017/T-020 measure whether merging them into the
  first section helps.
- The FAQ-014 table chunk (512 approx. tokens) exceeds a 256-word-piece embedder window and will
  be truncated by MiniLM-class models; with a 512-window model it fits. T-017 must measure the
  real tokenizer count before picking the embedder or revisiting row-group splitting with a
  repeated header (which would need an approval, since the spec says never split a table).
- Changing `max_tokens` or `overlap_tokens` changes chunk ids only for sections that split.

## Evidence
- Section-length distribution: measured in T-015, corrected and re-measured in T-015b
  (work/tasks/T-015b-chunker-hardening.md), independently reproduced in
  work/reviews/test-T-015-r1.md; estimator as in data/docs/corpus_stats.json (`tokens_words_x1_3`).
- Chunk stats: output of `python -m opsatlas.ingest.run` (`*.stats.json`), numbers above.
- Retrieval impact: pending T-017/T-020 eval reports; thresholds stay provisional until then.
