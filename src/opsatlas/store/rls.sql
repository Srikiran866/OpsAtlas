-- OpsAtlas document store: privileges and row-level security on docs.chunks (T-016, APR-004).
--
-- Applied after schema.sql. Depends on data/sql/rls.sql (login roles and
-- opsatlas_rls.support_team()); it fails loudly if they are missing. Idempotent.
--
-- Visibility (data/common/roles.yaml `documents.rules`):
--   visible(persona, chunk) = role(persona) IN chunk.allowed_roles
--                             AND (role is not support_agent
--                                  OR chunk.doc_type <> 'ticket'
--                                  OR chunk.owner_team = persona.team)        -- G-SA-3 / F-SA-2
-- allowed_roles is computed per document at ingest (opsatlas.ingest.acl, checked against the
-- front matter). Same-team is the only persona-dependent rule in roles.yaml and applies only to
-- tickets, so allowed_roles + the ticket rule reproduces visible() for every persona; the
-- integration test checks this for all 9 personas against opsatlas.ingest.acl.visible().
--
-- Stricter than roles.yaml (deliberate, same as the ops tables): the support team is
-- opsatlas_rls.support_team(), which is app.team_id only when app.user_id is an active employee
-- of that support team, else NULL. A support session with an unset or inconsistent context sees
-- 0 chunks (fail closed), not just 0 tickets.
-- sre/finance are not team-scoped (as in data/sql/rls.sql): their rows depend on the role only.
--
-- Writes: no INSERT/UPDATE/DELETE/TRUNCATE grant and no write policy for any app role.
-- The loader writes as the table owner (superuser in local dev / Docker init).
-- Same KNOWN LIMIT as data/sql/rls.sql: the DB cannot tell who set app.user_id; the app sets it
-- from the authenticated user (opsatlas.store.session) and never lets model SQL change it.
--
-- KNOWN GAPS that RLS does NOT close (T-016 review F2, work/reviews/test-T-016-r1.md section 2;
-- pinned by tests/ test_known_gap_*). The SQL guard of T-018/T-020 must reject EXPLAIN and
-- catalog/statistics views in model-written SQL, not only set_config / SET / DO:
--   1. EXPLAIN (ANALYZE) counts hidden rows: a persona sees e.g. "Rows Removed by Filter: 45"
--      (support, sre) or a bitmap "actual rows=45" (finance) for rows RLS hides; plain EXPLAIN
--      shows planner estimates (rows=12/15/10). Leaks how many hidden rows match a predicate.
--   2. Catalog row counts: pg_stat_user_tables.n_live_tup and pg_class.reltuples return 841 (the
--      total incl. hidden rows) to every role. Leaks only the total corpus size (low).
--   3. set_config('app.user_id' / 'app.team_id') spoofing, described above.

BEGIN;

ALTER TABLE docs.chunks ENABLE ROW LEVEL SECURITY;
ALTER TABLE docs.chunks FORCE ROW LEVEL SECURITY;

REVOKE ALL ON SCHEMA docs FROM PUBLIC;
REVOKE ALL ON docs.chunks FROM PUBLIC;
REVOKE ALL ON docs.chunks FROM opsatlas_support, opsatlas_sre, opsatlas_finance;
REVOKE ALL ON FUNCTION docs.fold_codes(text), docs.keyword_query(text) FROM PUBLIC;

GRANT USAGE ON SCHEMA docs TO opsatlas_support, opsatlas_sre, opsatlas_finance;
GRANT SELECT ON docs.chunks TO opsatlas_support, opsatlas_sre, opsatlas_finance;
GRANT EXECUTE ON FUNCTION docs.fold_codes(text), docs.keyword_query(text)
  TO opsatlas_support, opsatlas_sre, opsatlas_finance;

DROP POLICY IF EXISTS support_chunks_select ON docs.chunks;
DROP POLICY IF EXISTS sre_chunks_select ON docs.chunks;
DROP POLICY IF EXISTS finance_chunks_select ON docs.chunks;

-- (SELECT fn()) is evaluated once per query (initPlan), not per row.
-- allowed_roles @> ARRAY[...] (not = ANY) so chunks_allowed_roles_gin can serve the filter.
CREATE POLICY support_chunks_select ON docs.chunks FOR SELECT TO opsatlas_support
  USING (
    allowed_roles @> ARRAY['support_agent']::text[]
    AND (SELECT opsatlas_rls.support_team()) IS NOT NULL
    AND (doc_type <> 'ticket' OR owner_team = (SELECT opsatlas_rls.support_team()))
  );
CREATE POLICY sre_chunks_select ON docs.chunks FOR SELECT TO opsatlas_sre
  USING (allowed_roles @> ARRAY['sre_engineer']::text[]);
CREATE POLICY finance_chunks_select ON docs.chunks FOR SELECT TO opsatlas_finance
  USING (allowed_roles @> ARRAY['finance_analyst']::text[]);

COMMIT;
