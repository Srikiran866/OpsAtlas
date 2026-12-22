---
id: T-016
title: "Search index - pgvector, keyword index, RLS on chunks"
owner: developer
step: 2
status: todo
depends_on: [T-015]
needs_approval: null
review_round: 0
---
## Goal
Store chunks in Postgres with a vector column and a keyword index, and enforce access twice: in every search query (pre-filter) and with row-level security on the table (APR-004).

## Acceptance criteria (each must be checkable)
- [ ] docker-compose.yml: Postgres 16 + pgvector, memory-capped for an 8 GB laptop
- [ ] src/opsatlas/store/schema.sql: chunks table with embedding vector(dim from config), tsvector + GIN index, indexed ACL columns; vector index type chosen in an ADR
- [ ] src/opsatlas/store/rls.sql: RLS forced on chunks for opsatlas_support/sre/finance using app.user_id/app.team_id and the support same-team rule from data/sql/rls.sql
- [ ] src/opsatlas/store/loader.py idempotent load of chunks (embeddings nullable until T-017); session.py opens persona sessions (never superuser) with statement_timeout
- [ ] Integration test: for all 9 personas, SELECT * FROM chunks returns exactly the chunks visible under roles.yaml; app roles cannot write
- [ ] ruff + mypy --strict clean; unit tests

## Handoff (filled by owner)
- Files changed:
- Verified with (command + result):
- Numbers:
- Open questions:
