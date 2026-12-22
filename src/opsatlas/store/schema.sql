-- OpsAtlas document store: chunks table in the `opsatlas` database, schema `docs` (T-016).
--
-- Applied AFTER data/sql/load.sh (needs public.teams and, for rls.sql, opsatlas_rls.support_team()).
-- Idempotent: every statement is CREATE ... IF NOT EXISTS / CREATE OR REPLACE.
-- Needs a superuser connection (CREATE EXTENSION).
--
-- :embedding_dim is a psql variable (psql -v embedding_dim=N); opsatlas.store.loader substitutes
-- it from config/thresholds.yaml store.embedding_dim. The loader checks the live column against
-- the config on every load and fails on drift (changing the dim means re-creating the table).
--
-- Why schema `docs` (not `public`): the ops schema in public is a contract fixed by roles.yaml
-- (`database.tables`); the Text-to-SQL agent and its golden set see exactly those 11 tables.
-- A separate schema keeps chunks out of that surface (no USAGE needed for SQL answers, no
-- name clash) while the same persona login and app.user_id/app.team_id context reach both.

CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public;

CREATE SCHEMA IF NOT EXISTS docs;
COMMENT ON SCHEMA docs IS 'Document chunks for retrieval (T-016). RLS-forced; see src/opsatlas/store/rls.sql.';

-- Keyword matching of ticket/incident/error codes (ADR 0002 section "Codes").
-- The default parser splits PAY-4090 into 'pay' and the signed integer '-4090', so the bare
-- number 4090 or PAY4090 would not match. fold_codes appends two extra tokens per code:
--   'PAY-4090'    -> 'PAY-4090 PAY4090 4090'
--   'PM-2026-016' -> 'PM-2026-016 PM2026016 2026016'
-- It is applied to both the stored text and the query (docs.keyword_query), so 'PAY-4090',
-- 'pay-4090', 'PAY4090' and '4090' all match the chunk, and 'PAY-4091' does not.
CREATE OR REPLACE FUNCTION docs.fold_codes(t text) RETURNS text
LANGUAGE sql IMMUTABLE STRICT PARALLEL SAFE
RETURN regexp_replace(
  t,
  '\m([A-Za-z]{2,6})-([0-9]+)(?:-([0-9]+))?(?:-([0-9]+))?\M',
  '\& \1\2\3\4 \2\3\4',
  'g'
);
COMMENT ON FUNCTION docs.fold_codes(text) IS 'Appends joined and digits-only tokens after every CODE-123 so codes stay matchable in tsvector.';

CREATE OR REPLACE FUNCTION docs.keyword_query(q text) RETURNS tsquery
LANGUAGE sql STABLE STRICT PARALLEL SAFE
RETURN websearch_to_tsquery('english'::regconfig, docs.fold_codes(q));
COMMENT ON FUNCTION docs.keyword_query(text) IS 'Query-side twin of the chunks.tsv expression: websearch syntax + code folding.';

CREATE TABLE IF NOT EXISTS docs.chunks (
  chunk_id        text PRIMARY KEY CHECK (chunk_id ~ '^[0-9a-f]{16}$'),
  doc_id          text NOT NULL CHECK (doc_id <> ''),
  seq             integer NOT NULL CHECK (seq >= 0),
  section         text NOT NULL,
  doc_type        text NOT NULL CHECK (doc_type IN ('policy', 'runbook', 'ticket', 'postmortem', 'faq')),
  sensitivity     text NOT NULL CHECK (sensitivity IN ('public', 'internal', 'restricted')),
  owner_team      text NOT NULL REFERENCES public.teams (team_id),
  allowed_roles   text[] NOT NULL
                  CHECK (allowed_roles <@ ARRAY['finance_analyst', 'sre_engineer', 'support_agent']::text[]),
  version         text NOT NULL,
  updated_at      date NOT NULL,
  text            text NOT NULL CHECK (text <> ''),
  tokens          integer NOT NULL CHECK (tokens > 0),
  content_sha256  text NOT NULL CHECK (content_sha256 ~ '^[0-9a-f]{64}$'),
  embedding       vector(:embedding_dim),            -- NULL until T-017 embeds the chunk
  embedding_model text,
  tsv             tsvector GENERATED ALWAYS AS (to_tsvector('english'::regconfig, docs.fold_codes(text))) STORED,
  loaded_at       timestamptz NOT NULL DEFAULT now(),
  CONSTRAINT chunks_doc_seq_key UNIQUE (doc_id, seq) DEFERRABLE INITIALLY DEFERRED,
  CHECK ((embedding IS NULL) = (embedding_model IS NULL))
);
COMMENT ON TABLE docs.chunks IS 'One row per chunk of build/ingest/chunks.jsonl (opsatlas.ingest.run). Loaded by opsatlas.store.loader.';
COMMENT ON COLUMN docs.chunks.seq IS 'Position of the chunk within its document (0-based, document order).';
COMMENT ON COLUMN docs.chunks.allowed_roles IS 'Computed at ingest from roles.yaml (opsatlas.ingest.acl); RLS and the search pre-filter use it.';
COMMENT ON COLUMN docs.chunks.content_sha256 IS 'sha256 of the stored fields; a change resets embedding to NULL on reload.';

-- ACL columns (search pre-filter: allowed_roles @> ARRAY[role], plus the support ticket rule).
CREATE INDEX IF NOT EXISTS chunks_allowed_roles_gin ON docs.chunks USING gin (allowed_roles);
CREATE INDEX IF NOT EXISTS chunks_doc_type_owner_team ON docs.chunks (doc_type, owner_team);
-- Keyword search.
CREATE INDEX IF NOT EXISTS chunks_tsv_gin ON docs.chunks USING gin (tsv);
-- Vector search: HNSW, cosine (ADR 0002). Builds on an empty table and stays correct as
-- T-017 fills embeddings (no training step, unlike IVFFlat). NULL embeddings are not indexed.
-- m / ef_construction mirror config/thresholds.yaml store.hnsw_* (pgvector defaults).
CREATE INDEX IF NOT EXISTS chunks_embedding_hnsw ON docs.chunks
  USING hnsw (embedding vector_cosine_ops) WITH (m = :hnsw_m, ef_construction = :hnsw_ef_construction);
