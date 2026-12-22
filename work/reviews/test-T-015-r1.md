# test-T-015-r1: ingestion (parser, chunker, ACL, CLI) independent verification

- Reviewer: tester
- Date: 2026-12-22
- Scope: work/tasks/T-015-ingestion.md handoff; src/opsatlas/ingest/{parser,chunker,acl,run,tokens}.py;
  config/thresholds.yaml chunking.*; docs/adr/0001-structure-aware-chunking.md
- **Verdict: pass.** All 6 acceptance checks reproduce on the frozen corpus with my own code. 4 non-blocking
  findings: adversarial markdown the frozen corpus does not contain (F1-F3), and one documentation
  number (F4). F1 and F2 must be fixed before any markdown that is not in the corpus is ingested.

## Method
New test file `tests/ingest/test_ingest_independent.py` (8 tests). It uses `tests/data/datalib.py` (front matter,
roles.yaml visibility) and its own table detector and section splitter. It imports only `opsatlas.ingest.run.main`
(the thing under test) and `load_chunking_config`. It does not use the developer's parser, chunker or ACL helpers.

```
$ python3 -m pytest tests/ingest -q -p no:cacheprovider
8 passed in 1.92s
```

## Independent checks

| Check | How | Result |
|---|---|---|
| 0 split tables, whole_table docs | Manifest `hazards` contains whole_table: 28 docs. Tester detector: runs of `\|` lines outside fences that contain a delimiter row, with or without a leading pipe. Every row of each table must sit in exactly 1 chunk. | 0 split. The detector finds 108 tables corpus-wide, which matches ADR 0001's 108. |
| allowed_roles == roles.yaml | `datalib.allowed_roles(meta)` for all 150 docs vs chunk `allowed_roles` and the front matter | 150/150 equal; every chunk of a doc carries the same set |
| chunk-id stability | 2 in-process runs (full JSONL equal), plus 2 `python -m opsatlas.ingest.run` subprocess runs | identical, byte-identical; 841 ids, all unique |
| corpus_manifest.jsonl never read | spies on `builtins.open`, `io.open` and `Path.read_text` during a `--with-planted` run | 0 opens of corpus_manifest; the spy recorded other opens, so it was active |
| planted docs only with flag | stems of data/common/injected_docs/*.md vs chunk doc_ids | 0 planted without the flag; all present with `--with-planted` |
| every chunk field present | key set == {chunk_id, doc_id, section, doc_type, sensitivity, owner_team, allowed_roles, version, updated_at, text, tokens}; text non-empty, tokens > 0 | 841/841 |
| nothing lost (extra) | every whitespace word of every section body appears in that doc's chunk text | 0 missing words |

## Threshold story (256 / 32) vs measured section lengths
I recomputed the section-length distribution with my own fence-aware splitter. Definition: tokens = round((body
words + heading words) x 1.3). This is the only definition I tried that gives the cited max of 502. Body-only gives
max 497; body plus a `## heading` line gives 503; the full chunk prefix gives 512.

| Stat | Cited (thresholds.yaml / ADR / task) | Measured |
|---|---|---|
| sections | 843 | 843 |
| total | 41.6k | 41,460 |
| p50 / p75 | 40 / 65 | 40 / 65 |
| p90 / p95 | 101 / 109 | 100 / 107.9 (linear interpolation) |
| p99 | 186 | **173.2** |
| max | 502 | 502 |
| > 128 / > 192 / > 256 | 28 / 8 / 1 | 28 / 8 / 1 (FAQ-014 table) |

The numbers the decision rests on reproduce exactly: at 256, only the atomic FAQ-014 table is over the limit, and
at 128, 28 sections would be split. So the choice of 256 is supported by the data. 32 (12.5%) is a convention, not a
measurement. Overlap never runs on this corpus, because no section splits at 256; only unit tests exercise it. Both
values are correctly marked `provisional: true, evidence: null`, so a G2 approval is still needed (handoff open
question 5).

## Adversarial markdown
Reproduced with `/tmp/adv.py`. It calls `parse_text`, `split_blocks` and `pack_section` directly.

- **F1 (medium, latent): GFM tables without a leading pipe are not treated as tables.**
  `src/opsatlas/ingest/chunker.py:98` (`line.lstrip().startswith("|")`) and `:123` classify
  `Name | Code\n---|---\nA | 1` as `['paragraph']`. When such a table is over budget, `_split_paragraph`
  (`chunker.py:165`) joins its rows into one line and splits it at sentence ends. A 60-row table at budget 100
  became 8 parts, with part 0 ending `'... | C7 Row8 has text.'`. This breaks the "never split a table" rule.
  The corpus and the planted docs contain 0 such tables (grep for delimiter rows without a leading pipe finds none).
  Fix: detect a table as a header line containing `|`, followed by a delimiter row.
- **F2 (medium, latent): the fence toggle ignores the fence's character and length.** `parser.py:32,102-103` and
  `chunker.py:38,92-95` flip state on any ```` ``` ```` or `~~~` line. Case `~~~` / ```` ``` ```` / `## inner` / ```` ``` ```` / `~~~`
  gives sections `['T', 'A', 'inner']`: a code block is silently cut into a fake section. With an odd number of fence
  lines, the run fails with `unclosed code fence` instead, which is safe. A 4-backtick fence around 3 backticks fails
  the same way. The corpus has 0 `~~~` fences. Fix: close a fence only on the same character with at least the
  opening length (CommonMark).
- **F3 (low): heading edge cases.**
  (a) `parser.py:30-31`: the closing `#*` does not require a space before it, so `## C#` parses as heading `C`.
  Added next to `## C`, it raises `duplicate section headings ['C']`; alone, it silently renames the section, and
  golden items cite sections by exact heading text. The corpus has 0 headings ending in `#`.
  (b) Headings indented 1-3 spaces are not recognised, although CommonMark treats them as headings. The corpus
  has none.
  Correct behaviour (no change needed): `##` inside ```` ``` ```` fences is not a heading; `- ## dash` and `  ## nested`
  inside lists stay list text; `##A` without a space is body text; a table inside a list item stays in one list
  block; a large code block over budget stays as 1 part.
- **F4 (low, documentation):** p99 is cited as 186 in `config/thresholds.yaml` (chunking.max_tokens rationale),
  `docs/adr/0001-structure-aware-chunking.md:13` and `work/tasks/T-015-ingestion.md:24`. It measures 173 (table
  above). The token definition behind the section numbers (body + heading words) is not written down. Fix both
  when evidence is attached for G2. The decision does not change.

## Requested follow-up (developer task, before non-corpus ingestion)
Fix F1 and F2, and add unit tests for the cases above. F3 and F4 can go in the same task.

## Suite
```
$ python3 -m pytest tests -q -p no:cacheprovider
627 passed in 35.35s
```
(The T-014 front-matter YAML failure reported in the handoff no longer occurs.)
