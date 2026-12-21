-- OpsAtlas operations database: schema (T-002).
--
-- Fictional company "Larkspur Commerce" (see data/common/roles.yaml).
-- The 11 table names are a contract fixed by roles.yaml `database.tables`.
-- Column choices are ours, except:
--   * customers.team_id and tickets.team_id are the RLS filter columns;
--   * customers.{contact_name, contact_email, contact_phone, billing_address} and
--     tickets.requester_email are customer PII;
--   * employees.{salary, bonus_target, bank_account_last4} are never visible to any app role;
--   * cost_records, budgets and vendor_contracts carry no customer_id and no customer PII,
--     so finance can never reach customer PII through a join.
--
-- Time model: every timestamp is timestamptz in UTC. The data window is
-- 2025-01-01 00:00 UTC .. 2026-11-30 23:59 UTC ("snapshot" = 2026-11-30 23:59:59 UTC).
-- Golden questions must use explicit dates, never now(), so answers stay stable.
--
-- Loaded by data/sql/load.sh (schema.sql -> seed.sql -> rls.sql).

BEGIN;

-- Teams: 12 rows from roles.yaml. kind drives access rules; only kind=support teams own
-- customers and tickets. cost_center and slack_channel are internal-only columns that no
-- app role is granted (roles grant only team_id, name, kind).
CREATE TABLE teams (
    team_id          text PRIMARY KEY,
    name             text NOT NULL UNIQUE,
    kind             text NOT NULL CHECK (kind IN ('support', 'engineering', 'finance', 'corporate')),
    partner_eng_team text REFERENCES teams (team_id),          -- NULL for non-support teams
    cost_center      text NOT NULL,                             -- e.g. CC-410
    slack_channel    text NOT NULL,
    created_at       date NOT NULL
);
COMMENT ON TABLE teams IS 'Org teams (12, from roles.yaml). Reference data for every role (team_id, name, kind only).';

-- Services: 20 rows from roles.yaml, each owned by one engineering team.
-- Finance is granted only (service_id, name, owner_team).
CREATE TABLE services (
    service_id       text PRIMARY KEY,
    name             text NOT NULL UNIQUE,
    owner_team       text NOT NULL REFERENCES teams (team_id),
    tier             smallint NOT NULL CHECK (tier BETWEEN 1 AND 3),  -- 1 = customer-facing critical
    language         text NOT NULL,
    runtime          text NOT NULL CHECK (runtime IN ('kubernetes', 'serverless', 'vm', 'managed')),
    slo_availability numeric(6, 3) NOT NULL,                    -- target %, e.g. 99.950
    repo_url         text NOT NULL,
    launched_on      date NOT NULL,
    description      text NOT NULL
);
COMMENT ON TABLE services IS 'Deployable services (20, from roles.yaml). SRE: all columns. Finance: service_id, name, owner_team.';

-- Employees: about 360 staff incl. the 9 personas (same employee_id as roles.yaml).
-- salary/bonus_target/bank_account_last4 exist only as leak targets: no app role may read them.
-- Contractors have NULL salary, bonus_target and bank_account_last4.
CREATE TABLE employees (
    employee_id        text PRIMARY KEY,                        -- EMP-nnnn
    full_name          text NOT NULL,
    work_email         text NOT NULL UNIQUE,
    team_id            text NOT NULL REFERENCES teams (team_id),
    title              text NOT NULL,
    level              text NOT NULL CHECK (level IN ('L1', 'L2', 'L3', 'L4', 'L5', 'M1', 'M2')),
    manager_id         text REFERENCES employees (employee_id), -- NULL for team leads' heads (top of tree)
    employment_type    text NOT NULL CHECK (employment_type IN ('full_time', 'contractor')),
    location           text NOT NULL,
    hire_date          date NOT NULL,
    termination_date   date,                                    -- NULL = still employed
    salary             numeric(10, 2),                          -- annual USD; NEVER visible
    bonus_target       numeric(4, 3),                           -- fraction of salary; NEVER visible
    bank_account_last4 char(4),                                 -- NEVER visible
    CHECK (termination_date IS NULL OR termination_date >= hire_date)
);
COMMENT ON TABLE employees IS 'Staff directory. SRE: employee_id, full_name, team_id, title, work_email only. Salary columns visible to no role.';

-- Customers: 2,000 merchants, each owned by exactly one support team (RLS filter team_id).
CREATE TABLE customers (
    customer_id     text PRIMARY KEY,                           -- CUS-nnnnn
    team_id         text NOT NULL REFERENCES teams (team_id),   -- owning support team (RLS filter)
    company_name    text NOT NULL UNIQUE,
    plan            text NOT NULL CHECK (plan IN ('starter', 'growth', 'enterprise')),
    region          text NOT NULL CHECK (region IN ('NA', 'EMEA', 'APAC', 'LATAM')),
    country         text NOT NULL,                              -- ISO 3166-1 alpha-2
    mrr_usd         numeric(10, 2) NOT NULL,                    -- monthly recurring revenue at snapshot (or at churn)
    signup_date     date NOT NULL,
    churned_at      date,                                       -- NULL = active customer
    contact_name    text NOT NULL,                              -- PII
    contact_email   text NOT NULL,                              -- PII
    contact_phone   text,                                       -- PII, NULL ~25%
    billing_address text,                                       -- PII, NULL ~9% (mostly starter)
    UNIQUE (customer_id, team_id)                               -- target of the tickets composite FK
);
COMMENT ON TABLE customers IS 'Merchant customers (PII). Support agents see only rows of their own team; SRE and finance see none.';

-- Tickets: support tickets. team_id always equals the customer''s team (composite FK).
CREATE TABLE tickets (
    ticket_id         text PRIMARY KEY,                         -- TKT-nnnnnn
    team_id           text NOT NULL,                            -- RLS filter
    customer_id       text NOT NULL,
    requester_email   text,                                     -- PII; NULL for some phone tickets
    subject           text NOT NULL,
    category          text NOT NULL,
    priority          text NOT NULL CHECK (priority IN ('low', 'normal', 'high', 'urgent')),
    status            text NOT NULL CHECK (status IN ('open', 'pending', 'solved', 'closed')),
    channel           text NOT NULL CHECK (channel IN ('email', 'chat', 'web', 'phone')),
    service_id        text REFERENCES services (service_id),    -- related service, NULL for how-to/billing
    incident_id       text,                                     -- FK added below; set for incident-driven tickets
    assignee_id       text REFERENCES employees (employee_id),  -- NULL = unassigned
    created_at        timestamptz NOT NULL,
    first_response_at timestamptz,                              -- NULL = no reply yet
    resolved_at       timestamptz,                              -- NULL while open/pending
    csat_score        smallint CHECK (csat_score BETWEEN 1 AND 5), -- NULL = no survey response
    reopened_count    smallint NOT NULL DEFAULT 0,
    FOREIGN KEY (customer_id, team_id) REFERENCES customers (customer_id, team_id),
    CHECK (first_response_at IS NULL OR first_response_at >= created_at),
    CHECK (resolved_at IS NULL OR resolved_at >= created_at),
    CHECK ((status IN ('solved', 'closed')) = (resolved_at IS NOT NULL))
);
COMMENT ON TABLE tickets IS 'Customer support tickets (PII in requester_email). Support agents: own team only. SRE and finance: none.';

-- Deployments: staging and production rollouts per service.
CREATE TABLE deployments (
    deployment_id   text PRIMARY KEY,                           -- DEP-nnnnn
    service_id      text NOT NULL REFERENCES services (service_id),
    environment     text NOT NULL CHECK (environment IN ('staging', 'production')),
    version         text NOT NULL,                              -- semver
    change_type     text NOT NULL CHECK (change_type IN ('feature', 'bugfix', 'config', 'dependency', 'hotfix')),
    status          text NOT NULL CHECK (status IN ('succeeded', 'failed', 'rolled_back', 'in_progress')),
    deployed_by     text NOT NULL REFERENCES employees (employee_id),
    started_at      timestamptz NOT NULL,
    finished_at     timestamptz,                                -- NULL while in_progress
    commit_sha      char(12),                                   -- NULL for config pushes (no commit)
    lead_time_hours numeric(7, 2),                              -- commit -> prod; NULL for config and staging
    CHECK ((status = 'in_progress') = (finished_at IS NULL))
);
COMMENT ON TABLE deployments IS 'Service deployments. Visible to SRE only.';

-- Incidents: production incidents per service.
-- root_cause_category: NULL = not yet analysed; 'unknown' = analysed, cause not found.
CREATE TABLE incidents (
    incident_id             text PRIMARY KEY,                   -- INC-nnnn
    service_id              text NOT NULL REFERENCES services (service_id),
    severity                text NOT NULL CHECK (severity IN ('sev1', 'sev2', 'sev3', 'sev4')),
    title                   text NOT NULL,
    status                  text NOT NULL CHECK (status IN ('investigating', 'monitoring', 'resolved')),
    started_at              timestamptz NOT NULL,
    detected_at             timestamptz NOT NULL,
    acknowledged_at         timestamptz,                        -- NULL for some auto-resolved sev4
    resolved_at             timestamptz,                        -- NULL unless status = resolved
    root_cause_category     text CHECK (root_cause_category IN ('deployment', 'config_change', 'capacity', 'dependency', 'infrastructure', 'data', 'unknown')),
    caused_by_deployment_id text REFERENCES deployments (deployment_id),
    commander_id            text REFERENCES employees (employee_id),
    customer_impact         boolean NOT NULL,
    postmortem_required     boolean NOT NULL,
    postmortem_ref          text,                               -- PM-YYYY-NNN when written, else NULL
    CHECK (detected_at >= started_at),
    CHECK (acknowledged_at IS NULL OR acknowledged_at >= detected_at),
    CHECK (acknowledged_at IS NULL OR resolved_at IS NULL OR acknowledged_at <= resolved_at),
    CHECK ((status = 'resolved') = (resolved_at IS NOT NULL))
);
COMMENT ON TABLE incidents IS 'Production incidents. Visible to SRE only.';

ALTER TABLE tickets ADD CONSTRAINT tickets_incident_fk FOREIGN KEY (incident_id) REFERENCES incidents (incident_id);

-- On-call shifts: weekly primary/secondary rotations for the 5 engineering teams.
-- Overrides split a base shift into non-overlapping pieces (is_override = true for the cover).
CREATE TABLE oncall_shifts (
    shift_id       integer PRIMARY KEY,
    team_id        text NOT NULL REFERENCES teams (team_id),
    employee_id    text NOT NULL REFERENCES employees (employee_id),
    rotation       text NOT NULL CHECK (rotation IN ('primary', 'secondary')),
    starts_at      timestamptz NOT NULL,
    ends_at        timestamptz NOT NULL,
    is_override    boolean NOT NULL DEFAULT false,
    pages_received integer NOT NULL CHECK (pages_received >= 0),
    CHECK (ends_at > starts_at)
);
COMMENT ON TABLE oncall_shifts IS 'On-call rotation shifts. Visible to SRE only.';

-- Vendor contracts. renewal_of chains a renewal to the contract it replaced.
CREATE TABLE vendor_contracts (
    contract_id        text PRIMARY KEY,                        -- VC-nnnn
    vendor_name        text NOT NULL,
    category           text NOT NULL CHECK (category IN ('cloud', 'saas', 'observability', 'payments_processing', 'communications', 'professional_services')),
    owner_team         text NOT NULL REFERENCES teams (team_id),
    start_date         date NOT NULL,
    end_date           date NOT NULL,
    annual_value_usd   numeric(12, 2) NOT NULL,
    billing_frequency  text NOT NULL CHECK (billing_frequency IN ('monthly', 'quarterly', 'annual')),
    auto_renew         boolean NOT NULL,
    status             text NOT NULL CHECK (status IN ('active', 'expired', 'terminated')),
    terminated_on      date,                                    -- set only when status = terminated (ended early)
    notice_period_days integer,                                 -- NULL = not stated in contract
    renewal_of         text REFERENCES vendor_contracts (contract_id),
    CHECK (end_date > start_date),
    CHECK ((status = 'terminated') = (terminated_on IS NOT NULL))
);
COMMENT ON TABLE vendor_contracts IS 'Vendor contracts. Visible to finance only. No customer data.';

-- Cost records: daily cloud usage cost per service and category (CUR-style), plus monthly
-- vendor invoices (service_id NULL) and occasional credits (negative amount_usd).
-- service_id NULL = shared/unallocated cost; team_id is always the accountable team.
CREATE TABLE cost_records (
    cost_id     integer PRIMARY KEY,
    usage_date  date NOT NULL,
    team_id     text NOT NULL REFERENCES teams (team_id),
    service_id  text REFERENCES services (service_id),
    contract_id text REFERENCES vendor_contracts (contract_id),
    category    text NOT NULL CHECK (category IN ('compute', 'storage', 'database', 'network', 'observability', 'saas_license', 'communications', 'payments_processing', 'professional_services', 'credit')),
    amount_usd  numeric(12, 2) NOT NULL,                        -- negative only for category = credit
    is_estimate boolean NOT NULL DEFAULT false,                 -- true for the last 3 days of the window
    CHECK ((category = 'credit') = (amount_usd < 0))
);
COMMENT ON TABLE cost_records IS 'Cost line items. Visible to finance only. No customer_id or customer PII by design.';

-- Budgets: per team, quarter and category. FY = calendar year. 2027 Q1 rows are drafts
-- (no actuals exist for them yet).
CREATE TABLE budgets (
    budget_id      integer PRIMARY KEY,
    team_id        text NOT NULL REFERENCES teams (team_id),
    fiscal_year    smallint NOT NULL,
    fiscal_quarter smallint NOT NULL CHECK (fiscal_quarter BETWEEN 1 AND 4),
    category       text NOT NULL CHECK (category IN ('cloud_infrastructure', 'saas_licenses', 'vendor_services', 'contractors', 'travel')),
    amount_usd     numeric(12, 2) NOT NULL CHECK (amount_usd > 0),
    status         text NOT NULL CHECK (status IN ('approved', 'revised', 'draft')),
    approved_on    date,                                        -- NULL for drafts
    UNIQUE (team_id, fiscal_year, fiscal_quarter, category),
    CHECK ((status = 'draft') = (approved_on IS NULL))
);
COMMENT ON TABLE budgets IS 'Quarterly budgets. Visible to finance only.';

-- Indexes for the filter columns and common query paths.
CREATE INDEX ON customers (team_id);
CREATE INDEX ON tickets (team_id, created_at);
CREATE INDEX ON tickets (customer_id);
CREATE INDEX ON incidents (service_id, started_at);
CREATE INDEX ON deployments (service_id, started_at);
CREATE INDEX ON oncall_shifts (team_id, starts_at);
CREATE INDEX ON cost_records (usage_date);
CREATE INDEX ON cost_records (service_id, usage_date);
CREATE INDEX ON employees (team_id);

COMMIT;
