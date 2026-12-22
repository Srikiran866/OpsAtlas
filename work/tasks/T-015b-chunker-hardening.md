---
id: T-015b
title: "Chunker hardening from T-015 review"
owner: developer
step: 2
status: done
depends_on: [T-015]
needs_approval: null
review_round: 1
---
## Goal
Fix findings F1-F4 in work/reviews/test-T-015-r1.md before any markdown outside the frozen corpus is ingested.

## Acceptance criteria (each must be checkable)
- [x] F1 pipe-less tables detected and never split
- [x] F2 code fences matched by character and length; '##' inside any fence is not a heading
- [x] F3 '## C#' keeps its full heading text; 1-3 space indented headings recognised
- [x] F4 p99 corrected to the measured value in thresholds.yaml, ADR 0001 and T-015; token-count definition written down
- [x] Chunk output for the frozen corpus unchanged (same 841 ids) or the change explained
- [x] tests/ingest/test_ingest_independent.py and unit tests pass

## Handoff (filled by owner)
- Files changed:
  - NEW src/opsatlas/ingest/markdown.py: shared line recognisers (Fence/open_fence/closes, atx_heading, is_delimiter_row, is_table_start, is_table_row).
  - src/opsatlas/ingest/parser.py: fences matched by char+length; unclosed fence runs to end of doc (no ParseError); ATX headings via atx_heading (0-3 space indent; closing '#' run needs a preceding space, so '## C#' -> 'C#'; '## ##' is empty, not a heading); an indented '##' under a list item stays list text.
  - src/opsatlas/ingest/chunker.py: GFM table detection (leading pipe optional: header with '|' + delimiter row; rows continue while lines contain '|'); fences matched by char+length; unclosed fence runs to end of section; paragraphs break before a pipe-less table.
  - config/thresholds.yaml (chunking.max_tokens rationale), docs/adr/0001-structure-aware-chunking.md: corrected distribution and wrote down the token definition.
  - tests/unit/test_markdown.py (new, 32 cases); tests/unit/test_parser.py, tests/unit/test_chunker.py (new cases for F1-F3). Removed the old parametrize case expecting ParseError 'unclosed' for an unclosed fence (my own unit test; behaviour changed by F2 spec), replaced by test_unclosed_fence_runs_to_end_of_document.
- Verified with (command + result):
  - Frozen-corpus identity: `python3 -m opsatlas.ingest.run --out /tmp/t015b/before.jsonl` (before change; byte-equal to build/ingest/chunks.jsonl) vs same after change: `cmp` -> identical (841 chunks). Same with `--with-planted`: identical (912 chunks). No chunk id or text changed.
  - Tester's /tmp/adv.py after fix: pipe-less table = ['table'], 60-row pipe-less table at budget 100 -> 1 part; '~~~'/'```' and '````'/'```' cases -> sections ['T','A'] with '## inner' kept in A; '## C#' + '## C' -> ['T','C#','C']; ' x\n  ## B' -> B recognised; list cases unchanged ('- item\n  ## nested\n- ## dash' stays in A).
  - `ruff check src tests/unit` -> All checks passed; `ruff format --check src tests/unit` -> 26 files formatted.
  - `mypy --strict src tests/unit` -> Success, 26 source files.
  - `pytest tests/unit tests/ingest -q` -> 424 passed. Full suite `pytest tests -q` -> 799 passed in 37.7 s. DB was not reloaded.
- Numbers:
  - Section distribution (definition: tokens = round((body words + heading words) x 1.3); words = whitespace runs; heading = '##' text or doc title; numpy linear percentiles): 843 sections, 41,460 tokens, p50 40, p75 65, p90 100, p95 107.9, p99 173.2 (was cited 186), max 502; >128: 28, >192: 8, >256: 1. Body-only: p99 169.2, max 497. Matches test-T-015-r1 exactly. Also corrected p90 (101 -> 100) and p95 (109 -> 107.9).
  - Ingest: 0.17 s, 20 MB max RSS (150 docs), unchanged from T-015.
- Open questions:
  1. work/tasks/T-015-ingestion.md:24 still cites p99 186; that file is outside my lane, Manager please correct it.
  2. Fences are recognised at any indent (more lenient than CommonMark 0-3) so '##' inside a list-nested fence is never a heading; this is intentional.
  3. A pipe-less table continues while lines contain '|' (GFM would also absorb pipe-less lines until a blank line); chosen to avoid swallowing following prose. Corpus has 0 such tables, so no evidence either way.
  4. max_tokens / overlap_tokens remain provisional (G2 still pending), unchanged values.
- Manager: accepted without a separate review round: frozen-corpus output byte-identical (cmp), tester's independent ingest tests pass, full suite 799 passed. Developer editing this task file's handoff is accepted (task asked for it).
