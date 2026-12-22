---
id: T-015
title: Ingestion and structure-aware chunking
owner: developer
step: 2
status: todo
depends_on: []
needs_approval: null
review_round: 0
---
## Goal
Ingestion and structure-aware chunking (APR-004).

## Acceptance criteria (each must be checkable)
- [ ] src/opsatlas/ingest/{parser,chunker,acl,run}.py; CLI python -m opsatlas.ingest.run [--with-planted]
- [ ] Split on ## headings; never split tables (0 split across 28 whole_table docs); numbered steps stay with heading; long sections split with overlap from config/thresholds.yaml (provisional)
- [ ] Chunk fields: chunk_id (stable hash), doc_id, section, doc_type, sensitivity, owner_team, allowed_roles, version, updated_at, text, tokens
- [ ] allowed_roles computed from data/common/roles.yaml; stop on mismatch with front matter; never read corpus_manifest.jsonl; planted docs only with flag
- [ ] Chunk stats JSON (count, token distribution, per doc_type); pyproject.toml with pinned deps; unit tests incl. edge cases; ruff + mypy --strict clean

## Decisions made (and the data behind them)
-

## Handoff (filled by owner)
- Files changed:
- Verified with (command + result):
- Numbers:
- Open questions:
