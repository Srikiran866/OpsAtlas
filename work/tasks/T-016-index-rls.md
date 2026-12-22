---
id: T-016
title: "Search index - pgvector, keyword index, RLS on chunks"
owner: developer
step: 2
status: review
depends_on: [T-015]
needs_approval: null
review_round: 0
---
## Goal
Store chunks in Postgres with a vector column and a keyword index, and enforce access twice: in every search query (pre-filter) and with row-level security on the table (APR-004).

## Acceptance criteria (each must be checkable)
- [x] docker-compose.yml: Postgres 16 + pgvector, memory-capped for an 8 GB laptop
- [x] src/opsatlas/store/schema.sql: chunks table with embedding vector(dim from config), tsvector + GIN index, indexed ACL columns; vector index type chosen in an ADR
- [x] src/opsatlas/store/rls.sql: RLS forced on chunks for opsatlas_support/sre/finance using app.user_id/app.team_id and the support same-team rule from data/sql/rls.sql
- [x] src/opsatlas/store/loader.py idempotent load of chunks (embeddings nullable until T-017); session.py opens persona sessions (never superuser) with statement_timeout
- [x] Integration test: for all 9 personas, SELECT * FROM chunks returns exactly the chunks visible under roles.yaml; app roles cannot write
- [x] ruff + mypy --strict clean; unit tests

## Handoff (filled by owner)
- Files changed:
  - new: `docker-compose.yml`; `src/opsatlas/store/{__init__.py,schema.sql,rls.sql,loader.py,session.py,docker-init.sh}`;
    `docs/adr/0002-chunk-store-pgvector-hnsw-rls.md`; `tests/unit/{test_store_config,test_store_loader,test_store_session,test_docker_compose,test_integration_store}.py`
  - edited: `src/opsatlas/config.py` (StoreConfig, load_store_config, shared _load_section);
    `config/thresholds.yaml` (new `store.*` 5 values and `docker.*` 6 values, all `provisional: true`, evidence null);
    `pyproject.toml` (dependency `psycopg[binary]==3.3.10`, already installed in the env)
- Decisions (ADR 0002): table `docs.chunks` in DB `opsatlas` (schema `docs`, not `public`: keeps the
  roles.yaml 11-table contract / Text-to-SQL surface clean, same logins + context reach both);
  HNSW cosine m16/efc64 queried at ef_search 100 (IVFFlat rejected: needs training rows, embeddings NULL
  until T-017; lists 30 recall 0.10-0.54); tsvector = to_tsvector('english', docs.fold_codes(text)) + GIN,
  query helper docs.keyword_query(); RLS = allowed_roles @> {role} plus support same-team ticket rule via
  opsatlas_rls.support_team() (fail closed on bad context), ENABLE+FORCE, SELECT-only grants.
- Verified with (command + result):
  - `python -m pytest tests/unit -q` -> 349 passed (102 new: 51 integration on live DB, 51 pure unit)
  - `PGHOST=/nonexistent python -m pytest tests/unit/test_integration_store.py` -> 51 skipped (skip-if-unreachable works)
  - `ruff check src tests/unit` -> All checks passed; `ruff format --check src tests/unit` -> 24 files already formatted
  - `mypy` (strict, src + tests/unit) -> Success: no issues found in 24 source files
  - Integration: all 9 personas, `SELECT chunk_id` and `SELECT doc_id FROM docs.chunks` == set from
    opsatlas.ingest.acl.visible() over 912 chunks (corpus + planted); INSERT/UPDATE/DELETE/TRUNCATE ->
    InsufficientPrivilege for all 3 roles inside BEGIN READ WRITE; support with wrong/unset/non-support
    context -> 0 rows; session as superuser refused; statement_timeout = 5s and app.* set.
  - `python -m opsatlas.store.loader --init-schema` -> 841 inserted; rerun -> 0 inserted/0 updated/841 unchanged/0 deleted;
    912 file -> 71 inserted; back to 841 file -> 71 deleted. Text change -> 1 updated, embedding reset to NULL.
  - docker-init.sh simulated against local PG (OPSATLAS_ROOT=symlink tree, PGDATABASE=opsatlas_initsim):
    load.sh + schema + rls OK, then loader 841 inserted; scratch DB dropped.
    `docker compose config -q` -> OK. Docker daemon is NOT available here: the container itself was not started.
- Numbers:
  - Visible chunks per persona (841 / 912 rows): sa_pay_01/02 386/431, sa_idn_01 361/402, sa_ful_01 376/421,
    sa_ent_01 391/436, sre_01/02 506/551, fin_01/02 325/356.
  - Vector bench (dim 384 random unit vectors, 50 queries x 9 personas under RLS): exact p50 <= 3.0 ms recall 1.0;
    HNSW ef40 min recall@10 0.924, 2/450 short (finance 9 rows); ef100 min recall 0.994 (841) / 1.000 (912), 0 short,
    p50 <= 2.2 ms; build 0.25-0.39 s, index 1.7-1.8 MB. IVFFlat lists30 probes10 recall 0.51-0.54.
  - Code matching: PAY-4090 13 chunks by substring == 13 by GIN/keyword_query, also for `4090` and `pay4090`; PAY-4091 0.
  - Load time 0.67 s (841 rows, unchanged). docs.chunks 2.1 MB (no embeddings), DB opsatlas 23 MB.
    Local Postgres RSS ~79 MB total over 6 procs. Container capped at 1024 MiB (docker.postgres_mem_limit_mb).
- Open questions:
  1. G2: all `store.*` and `docker.*` values are provisional (embedding_dim 384 placeholder, statement_timeout_ms 5000,
     hnsw m 16 / ef_construction 64 / ef_search 100, docker memory). The bench script is at /tmp/t016/bench.py
     (outside the repo, developer has no eval/ lane): tester should turn it into an eval report so hnsw_* can cite evidence,
     and re-run it with real embeddings in T-017.
  2. T-018 search tool must `SET LOCAL hnsw.ef_search` from config and also apply the explicit ACL pre-filter
     (`allowed_roles @> ARRAY[role]` + support ticket rule) in its query; RLS is the second layer.
  3. Docker: not started here (no daemon). On Windows checkouts the init script must keep its +x bit, otherwise
     the entrypoint sources it instead of executing it. Persona logins have no password; over TCP set one with
     ALTER ROLE from a secret (data/sql/rls.sql note) - owner of that change is sql-data-gen.
  4. `data/sql/load.sh` drops the whole `opsatlas` DB, so rerunning it locally removes docs.chunks; follow it with
     `python -m opsatlas.store.loader --init-schema`.
  5. The integration tests write to the live `opsatlas` DB (docs schema only): they load 912 chunks and restore the
     841-chunk corpus at teardown.

## Manager notes (2026-12-22)
- Docker compose not started here (no daemon); kiran verifies on the laptop later (T-053).
- Persona logins need passwords over TCP: logged for sql-data-gen before T-053 (G5 not needed: rls.sql role passwords are not test data, but record it).
- T-018 must apply the ACL filter in its own query and SET LOCAL hnsw.ef_search from config.
