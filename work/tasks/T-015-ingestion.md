---
id: T-015
title: Ingestion and structure-aware chunking
owner: developer
step: 2
status: done
depends_on: []
needs_approval: null
review_round: 0
---
## Goal
Ingestion and structure-aware chunking (APR-004).

## Acceptance criteria (each must be checkable)
- [x] src/opsatlas/ingest/{parser,chunker,acl,run}.py; CLI python -m opsatlas.ingest.run [--with-planted]
- [x] Split on ## headings; never split tables (0 split across 28 whole_table docs); numbered steps stay with heading; long sections split with overlap from config/thresholds.yaml (provisional)
- [x] Chunk fields: chunk_id (stable hash), doc_id, section, doc_type, sensitivity, owner_team, allowed_roles, version, updated_at, text, tokens
- [x] allowed_roles computed from data/common/roles.yaml; stop on mismatch with front matter; never read corpus_manifest.jsonl; planted docs only with flag
- [x] Chunk stats JSON (count, token distribution, per doc_type); pyproject.toml with pinned deps; unit tests incl. edge cases; ruff + mypy --strict clean

## Decisions made (and the data behind them)
- **Section-first, structure-aware chunking** (ADR docs/adr/0001-structure-aware-chunking.md). Measured
  section lengths (843 sections = 693 `##` + 150 title sections, 41.6k tokens, round(words x 1.3)):
  p50 40, p75 65, p90 101, p95 109, p99 173 (corrected in T-015b; was 186), max 502. Sections over 128 tokens: 28; over 192: 8;
  over 256: 1 (FAQ-014 "Codes merchants ask about", one 497-token table). 108 tables, largest 497, next 238.
- **max_tokens = 256 (provisional)**: keeps every prose section whole (sections are the unit golden
  items cite) and fits the 256-word-piece window of MiniLM-class CPU embedders. 128 would split 28
  sections for no measured gain yet; 512 would change nothing on this corpus but allow chunks a
  MiniLM-class model truncates. Only chunk over the limit: the atomic FAQ-014 table (512 with prefix).
- **overlap_tokens = 32 (provisional)**: 12.5% of max (usual 10-20%), about 1-2 sentences of trailing
  prose; only between parts of a split section; tables/lists never repeated. With 256 no corpus
  section splits, so overlap is exercised only by unit tests today.
- **Token estimator** = round(whitespace words x 1.3), the same as corpus_stats.json, so chunk sizes
  compare directly with the dataset card. Heading prefix counted. Real tokenizer counts: T-017.
- **Heading prefix** `# title` / `## section` in every chunk text, so short sections are self-describing.
- **Chunk id** = sha256(doc_id \x1f section \x1f part index)[:16]; duplicate headings rejected at parse.
- **Empty sections** produce no chunk (2 in corpus, both empty title sections).
- **Default output** `build/ingest/chunks.jsonl` (+ `.stats.json`); not written by this task.

## Handoff (filled by owner)
- Files changed (all new):
  - src/opsatlas/__init__.py, src/opsatlas/config.py (thresholds loader; rejects evidence-less non-provisional values)
  - src/opsatlas/ingest/{__init__,parser,chunker,acl,run,tokens}.py
  - config/thresholds.yaml (chunking.max_tokens 256, chunking.overlap_tokens 32; provisional, evidence null)
  - pyproject.toml (package under src/, Python >=3.11, PyYAML==6.0.3; dev: pytest==9.1.1, ruff==0.16.9,
    mypy==2.3.1, types-PyYAML==6.0.12.20261220; mypy strict; pytest pythonpath=src)
  - src/ruff.toml, tests/unit/ruff.toml (strict rule set for my lanes; repo-wide pyproject keeps E4/E7/E9/F)
  - tests/unit/{__init__,conftest,test_tokens,test_config,test_parser,test_acl,test_chunker,test_run}.py
  - docs/adr/0001-structure-aware-chunking.md
- Verified with (command + result):
  - `pip install -e . --no-deps --no-build-isolation` ok; `pip install types-PyYAML` (stub-only dev dep).
  - `python -m pytest tests/unit -q` -> 244 passed in 2.7 s. Covers: empty section/title, table at end of
    doc, nested lists, over-long section split with overlap (all parts <= max, nothing lost), list split only
    between top-level items, numbered list kept with intro + heading, oversized table kept whole, no table
    split in all 28 whole_table docs (35 tables; with repo cfg and with a 40-token limit), every corpus table in
    exactly one chunk, stable ids across two runs (in-process and byte-identical JSONL), ACL equality for all
    150 docs + 15 planted docs, ACL mismatch stops the run with nothing written, corpus_manifest.jsonl never
    opened (open/io.open spy), planted docs only with --with-planted.
  - `python -m pytest -q` (whole suite) -> 616 passed, 2 failed, both outside my lane and not caused by this task:
    `tests/data/test_frozen.py::test_frozen_hash_matches[data/docs/corpus/* + data/common/injected_docs/*]`
    (FROZEN.json value 53c0b0d4... not reproduced by any method the test tries; data/ untouched by me) and
    `tests/setup/test_agent_setup.py::test_real_tasks_and_approvals_are_valid` (YAML error: unquoted colon in
    `title:` of work/tasks/T-014-eval-harness.md front matter).
  - `ruff check src tests/unit` -> All checks passed; `ruff format --check src tests/unit` -> 16 files formatted.
  - `mypy --strict` (files src, tests/unit, python_version 3.11) -> Success: no issues found in 16 source files.
  - `python -m opsatlas.ingest.run --out /tmp/ing/run1.jsonl` twice -> byte-identical (sha256 fa16190b...e5a798).
- Numbers:
  - 150 docs -> **841 chunks** (843 sections, 2 empty skipped, 0 split, 1 over max: FAQ-014 table, 512).
  - Chunk tokens: min 9, p25 32, median 49, p75 77, p90 103, p95 117, p99 183, max 512, mean 58.3, total 49,026
    (body 42.5k + ~6.5k heading prefixes). Histogram: 0-32: 209, 32-64: 336, 64-128: 260, 128-192: 28,
    192-256: 7, 256-512: 0, 512+: 1.
  - Per doc_type (count / median / p95 / max): faq 100/36/69/512, policy 151/60/175/246,
    postmortem 125/61/132/165, runbook 215/52/129/251, ticket 250/39/104/117.
  - `--with-planted`: 165 docs -> 912 chunks (median 50, p95 122, max 512).
  - Ingest run: 0.23 s wall, 21 MB max RSS (no model involved).
- Open questions:
  1. 209 chunks are < 32 tokens, mostly title sections ("**Owner:** ... **Service:** ...", median 30).
     Merging the title section into the first `##` chunk may help ranking; measure in T-017/T-020.
  2. FAQ-014's table chunk (~512 approx. tokens) exceeds a 256-word-piece embedder window. T-017 should
     measure real tokenizer counts; if a MiniLM-class model wins, either accept truncation or approve
     row-group splitting with a repeated header (contradicts "never split a table", so needs approval).
  3. `build/` (default output dir) is not in .gitignore; Manager may want to add it (outside my lane).
  4. Repo-wide `ruff check .` with the new pyproject (classic E4/E7/E9/F) reports 12 pre-existing issues in
     data/ and eval/ tools (9x E741, E402, F401, F841), owned by other agents.
  5. thresholds max_tokens/overlap_tokens are provisional: Manager to raise the G2 approval.

## Manager decisions on handoff (2026-12-22)
1. Small title chunks (209 under 32 tokens): keep for now; T-017/T-020 measure whether merging helps.
2. FAQ-014 table (512 tokens) vs 256-token embedders: decide after T-017 picks the model; if truncation hurts the measured items, raise it to kiran (it conflicts with "never split a table").
3. build/ added to .gitignore.
- Manager (after test-T-015-r1 pass): F1-F4 (pipe-less tables, mismatched code fences, '## C#' headings, p99 173 (corrected in T-015b; was 186) vs 173) go to follow-up T-015b; none occur in the frozen corpus.
