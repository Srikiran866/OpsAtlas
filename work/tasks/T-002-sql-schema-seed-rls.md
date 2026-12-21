---
id: T-002
title: Build ops schema, deterministic seed and RLS
owner: sql-data-gen
step: 1
status: todo
depends_on: ['T-001']
needs_approval: null
review_round: 0
---
## Goal
Build ops schema, deterministic seed and RLS, per APR-001 (work/approvals/APR-001-step-1-spec.md).

## Acceptance criteria (each must be checkable)
- [ ] About 10 tables, about 50k rows total, via data/sql/seed.py with a fixed seed (rerun gives byte-identical seed.sql)
- [ ] rls.sql creates one NOLOGIN-free login role per app role (non-superuser) and RLS policies matching roles.yaml
- [ ] For every policy, one documented must-see and one must-not-see row, verified by querying AS that role (superusers bypass RLS)
- [ ] Loads cleanly into local Postgres 16 (host /tmp/pg, user postgres, trust auth); README lists row counts and distribution choices with reasons

## Decisions made (and the data behind them)
-

## Handoff (filled by owner)
- Files changed:
- Verified with (command + result):
- Numbers:
- Open questions:
