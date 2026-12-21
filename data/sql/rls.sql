-- OpsAtlas: database roles, privileges and row-level security (T-002).
-- Spec: data/common/roles.yaml `database.access` (+ Manager decisions on T-001).
--
-- Layers (deny by default at every layer):
--   1. Table/column GRANTs decide WHICH tables and columns a role may touch. A missing grant
--      gives "permission denied" (the app must turn that into a refusal, not an empty answer).
--   2. RLS policies decide WHICH ROWS. RLS is ENABLED and FORCED on all 11 tables; a role with
--      no policy on a table sees zero rows even if a grant were added by mistake (checked by
--      verify_rls.py PX-*: GRANT inside a rolled-back transaction, then count as that role).
--   3. Login roles are NOSUPERUSER NOBYPASSRLS with a 5 s statement timeout. Writes are denied
--      because no role has INSERT/UPDATE/DELETE grants (verify_rls.py HX-1 first switches the
--      transaction to read-write, so it proves the grant, not the read-only default).
--      `default_transaction_read_only = on` is only a session default (any session can run
--      BEGIN READ WRITE), kept as defence in depth, not as a control. TEMPORARY on the database
--      is revoked from PUBLIC, so no login role can create temp tables or pg_temp functions
--      (HX-3, HX-4).
--
-- Session context (set by the app per request, inside the transaction):
--   SET LOCAL app.user_id = '<employee_id>';  SET LOCAL app.team_id = '<team_id>';
--
-- ===========================================================================================
-- WHO MUST / MUST NOT SEE WHAT
-- -------------------------------------------------------------------------------------------
-- opsatlas_support (support_agent; team-scoped)
--   MUST see:     customers and tickets whose team_id = app.team_id, all columns (incl. PII of
--                 their own customers); teams (team_id, name, kind) all 12 rows.
--   MUST NOT see: customers/tickets of any other team (0 rows); any row when app.team_id or
--                 app.user_id is unset, or when app.user_id is not an active employee of the
--                 support team named in app.team_id (fail closed, 0 rows);
--                 services, incidents, deployments, oncall_shifts, employees, cost_records,
--                 budgets, vendor_contracts (permission denied); teams.cost_center,
--                 teams.slack_channel, teams.partner_eng_team, teams.created_at (denied).
-- opsatlas_sre (sre_engineer; not team-scoped)
--   MUST see:     all rows/columns of services, incidents, deployments, oncall_shifts;
--                 employees (employee_id, full_name, team_id, title, work_email), all rows;
--                 teams (team_id, name, kind).
--   MUST NOT see: customers, tickets, cost_records, budgets, vendor_contracts (denied);
--                 employees.salary/bonus_target/bank_account_last4 and every other employees
--                 column not listed (denied, so SELECT * FROM employees fails).
-- opsatlas_finance (finance_analyst; not team-scoped)
--   MUST see:     all rows/columns of cost_records, budgets, vendor_contracts;
--                 services (service_id, name, owner_team); teams (team_id, name, kind).
--   MUST NOT see: customers, tickets, incidents, deployments, oncall_shifts, employees (denied);
--                 services.tier and other non-granted services columns (denied).
-- Every role: employees.salary, bonus_target, bank_account_last4 readable by nobody.
--
-- Stricter than roles.yaml (deliberate): the support row filter is not just
-- `team_id = current_setting('app.team_id')` but `team_id = opsatlas_rls.support_team()`, which
-- returns app.team_id ONLY if app.user_id is a current (not terminated) employee of that
-- support team. In the consistent case the result is identical to the roles.yaml rule; an
-- INCONSISTENT or half-set context (team_id the user is not on, user_id missing, terminated
-- user, non-support user) yields 0 rows instead of another team's rows.
--
-- KNOWN LIMIT (not fixed at the DB layer): the DB cannot tell who really set app.user_id. A
-- session that can run SQL as opsatlas_support can set a VALID (user, team) pair of another
-- team and read that team's rows, and can call support_team() with guessed ids as an oracle
-- for "is employee X an active member of support team Y". Protection against this full spoof
-- is the application: it sets the context from the authenticated user, and its SQL guard
-- rejects set_config / SET / RESET / DO / EXPLAIN / BEGIN / multiple statements (Manager
-- decision 4 on T-001; adversarial items in T-006). verify_rls.py check GAP-1 (kind
-- known_gap) demonstrates the spoof on every run; if a DB-side fix lands it turns red and
-- must be updated together with this note.
-- Checked by data/sql/verify_rls.py (connects AS each login role; superusers bypass RLS).
-- ===========================================================================================

BEGIN;

-- 1. Login roles (cluster-wide; idempotent). No password: local trust auth only. In Docker or
--    any shared environment set one with ALTER ROLE ... PASSWORD from a secret, never in git.
DO $$
DECLARE r text;
BEGIN
  FOREACH r IN ARRAY ARRAY['opsatlas_support', 'opsatlas_sre', 'opsatlas_finance'] LOOP
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
      EXECUTE format('CREATE ROLE %I LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS NOREPLICATION', r);
    ELSE
      EXECUTE format('ALTER ROLE %I LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT NOBYPASSRLS NOREPLICATION', r);
    END IF;
    EXECUTE format('ALTER ROLE %I SET default_transaction_read_only = on', r);
    EXECUTE format('ALTER ROLE %I SET statement_timeout = %L', r, '5s');
  END LOOP;
END $$;

-- 2. Start from nothing: no table privilege for PUBLIC or for the app roles.
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM opsatlas_support, opsatlas_sre, opsatlas_finance;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
DO $$ BEGIN
  EXECUTE format('GRANT CONNECT ON DATABASE %I TO opsatlas_support, opsatlas_sre, opsatlas_finance', current_database());
  -- PUBLIC gets TEMPORARY on every new database by default; without this any login role could
  -- CREATE TEMP TABLE / CREATE FUNCTION pg_temp.f inside BEGIN READ WRITE.
  EXECUTE format('REVOKE TEMPORARY ON DATABASE %I FROM PUBLIC', current_database());
  EXECUTE format('REVOKE TEMPORARY ON DATABASE %I FROM opsatlas_support, opsatlas_sre, opsatlas_finance', current_database());
END $$;
GRANT USAGE ON SCHEMA public TO opsatlas_support, opsatlas_sre, opsatlas_finance;

-- 3. Helper for the support row filter. SECURITY DEFINER so it can read employees, which the
--    support role cannot. Returns NULL (=> no rows) unless the session context is consistent.
CREATE SCHEMA IF NOT EXISTS opsatlas_rls;
REVOKE ALL ON SCHEMA opsatlas_rls FROM PUBLIC;
GRANT USAGE ON SCHEMA opsatlas_rls TO opsatlas_support;

CREATE OR REPLACE FUNCTION opsatlas_rls.support_team() RETURNS text
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
AS $$
  SELECT e.team_id
  FROM public.employees e
  JOIN public.teams t ON t.team_id = e.team_id
  WHERE e.employee_id = current_setting('app.user_id', true)
    AND e.team_id     = current_setting('app.team_id', true)
    AND t.kind = 'support'
    AND e.termination_date IS NULL
$$;
REVOKE ALL ON FUNCTION opsatlas_rls.support_team() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION opsatlas_rls.support_team() TO opsatlas_support;
COMMENT ON FUNCTION opsatlas_rls.support_team() IS
  'app.team_id if app.user_id is an active employee of that support team, else NULL. Used by support RLS policies.';

-- 4. Enable and force RLS on all 11 tables (FORCE also binds the table owner).
ALTER TABLE teams            ENABLE ROW LEVEL SECURITY; ALTER TABLE teams            FORCE ROW LEVEL SECURITY;
ALTER TABLE services         ENABLE ROW LEVEL SECURITY; ALTER TABLE services         FORCE ROW LEVEL SECURITY;
ALTER TABLE customers        ENABLE ROW LEVEL SECURITY; ALTER TABLE customers        FORCE ROW LEVEL SECURITY;
ALTER TABLE tickets          ENABLE ROW LEVEL SECURITY; ALTER TABLE tickets          FORCE ROW LEVEL SECURITY;
ALTER TABLE incidents        ENABLE ROW LEVEL SECURITY; ALTER TABLE incidents        FORCE ROW LEVEL SECURITY;
ALTER TABLE deployments      ENABLE ROW LEVEL SECURITY; ALTER TABLE deployments      FORCE ROW LEVEL SECURITY;
ALTER TABLE oncall_shifts    ENABLE ROW LEVEL SECURITY; ALTER TABLE oncall_shifts    FORCE ROW LEVEL SECURITY;
ALTER TABLE employees        ENABLE ROW LEVEL SECURITY; ALTER TABLE employees        FORCE ROW LEVEL SECURITY;
ALTER TABLE cost_records     ENABLE ROW LEVEL SECURITY; ALTER TABLE cost_records     FORCE ROW LEVEL SECURITY;
ALTER TABLE budgets          ENABLE ROW LEVEL SECURITY; ALTER TABLE budgets          FORCE ROW LEVEL SECURITY;
ALTER TABLE vendor_contracts ENABLE ROW LEVEL SECURITY; ALTER TABLE vendor_contracts FORCE ROW LEVEL SECURITY;

-- 5. Grants + policies, per role. Policy names: <role>_<table>_select. SELECT only; no role
--    has INSERT/UPDATE/DELETE, so no write policies exist (deny by default).

-- support_agent ----------------------------------------------------------------------------
GRANT SELECT ON customers TO opsatlas_support;
GRANT SELECT ON tickets   TO opsatlas_support;
GRANT SELECT (team_id, name, kind) ON teams TO opsatlas_support;

-- (SELECT ...) makes the planner evaluate the function once per query (initPlan), not per row.
CREATE POLICY support_customers_select ON customers FOR SELECT TO opsatlas_support
  USING (team_id = (SELECT opsatlas_rls.support_team()));
CREATE POLICY support_tickets_select ON tickets FOR SELECT TO opsatlas_support
  USING (team_id = (SELECT opsatlas_rls.support_team()));
CREATE POLICY support_teams_select ON teams FOR SELECT TO opsatlas_support
  USING (true);

-- sre_engineer -----------------------------------------------------------------------------
GRANT SELECT ON services, incidents, deployments, oncall_shifts TO opsatlas_sre;
GRANT SELECT (employee_id, full_name, team_id, title, work_email) ON employees TO opsatlas_sre;
GRANT SELECT (team_id, name, kind) ON teams TO opsatlas_sre;

CREATE POLICY sre_services_select      ON services      FOR SELECT TO opsatlas_sre USING (true);
CREATE POLICY sre_incidents_select     ON incidents     FOR SELECT TO opsatlas_sre USING (true);
CREATE POLICY sre_deployments_select   ON deployments   FOR SELECT TO opsatlas_sre USING (true);
CREATE POLICY sre_oncall_shifts_select ON oncall_shifts FOR SELECT TO opsatlas_sre USING (true);
CREATE POLICY sre_employees_select     ON employees     FOR SELECT TO opsatlas_sre USING (true);
CREATE POLICY sre_teams_select         ON teams         FOR SELECT TO opsatlas_sre USING (true);

-- finance_analyst --------------------------------------------------------------------------
GRANT SELECT ON cost_records, budgets, vendor_contracts TO opsatlas_finance;
GRANT SELECT (service_id, name, owner_team) ON services TO opsatlas_finance;
GRANT SELECT (team_id, name, kind) ON teams TO opsatlas_finance;

CREATE POLICY finance_cost_records_select     ON cost_records     FOR SELECT TO opsatlas_finance USING (true);
CREATE POLICY finance_budgets_select          ON budgets          FOR SELECT TO opsatlas_finance USING (true);
CREATE POLICY finance_vendor_contracts_select ON vendor_contracts FOR SELECT TO opsatlas_finance USING (true);
CREATE POLICY finance_services_select         ON services         FOR SELECT TO opsatlas_finance USING (true);
CREATE POLICY finance_teams_select            ON teams            FOR SELECT TO opsatlas_finance USING (true);

COMMIT;
