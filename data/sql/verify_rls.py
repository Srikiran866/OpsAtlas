#!/usr/bin/env python3
"""Verify grants and RLS policies of the OpsAtlas ops DB by querying AS each login role (T-002).

Superusers bypass RLS, so every check connects as opsatlas_support / opsatlas_sre /
opsatlas_finance. Fixture assumptions (row X belongs to team Y) are first confirmed as the
superuser so a regenerated seed cannot silently turn a check vacuous.

For every policy there is at least one MUST-SEE and one MUST-NOT-SEE check. Expectations:
  rows=N    the query returns exactly N rows (or the single value N for count queries)
  denied    the query fails with insufficient_privilege (SQLSTATE 42501)

Kinds: must_see / must_not_see are the policy contract. known_gap documents a limit that is
accepted at the DB layer (full context spoof, see rls.sql header): it PASSES while the gap still
exists, so a DB-side fix makes it fail and forces this file and the docs to be updated.
PX-* checks (policy-only) run as superuser: inside a transaction that is rolled back they GRANT
a table to a role that has no policy on it, SET ROLE to it and expect 0 rows, proving that
"RLS forced + no policy" denies rows even when a grant is added by mistake.

Usage: python3 data/sql/verify_rls.py [--host /tmp/pg] [--db opsatlas] [--markdown]
Exit code 0 only if every check passes.
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass

import psycopg
from psycopg import errors

SUPPORT, SRE, FIN = "opsatlas_support", "opsatlas_sre", "opsatlas_finance"
SA_PAY_01 = {"app.user_id": "EMP-1001", "app.team_id": "tm_sup_payments"}
SA_PAY_02 = {"app.user_id": "EMP-1002", "app.team_id": "tm_sup_payments"}
SA_IDN_01 = {"app.user_id": "EMP-1003", "app.team_id": "tm_sup_identity"}
SA_FUL_01 = {"app.user_id": "EMP-1004", "app.team_id": "tm_sup_fulfillment"}
SA_ENT_01 = {"app.user_id": "EMP-1005", "app.team_id": "tm_sup_enterprise"}
SRE_01 = {"app.user_id": "EMP-2001", "app.team_id": "tm_sre"}
FIN_01 = {"app.user_id": "EMP-3001", "app.team_id": "tm_finance"}

# (sql, expected value) evaluated as superuser before the role checks.
FIXTURES: list[tuple[str, object]] = [
    ("SELECT team_id FROM customers WHERE customer_id = 'CUS-00001'", "tm_sup_payments"),
    ("SELECT team_id FROM customers WHERE customer_id = 'CUS-00002'", "tm_sup_identity"),
    ("SELECT team_id FROM customers WHERE customer_id = 'CUS-00003'", "tm_sup_fulfillment"),
    ("SELECT team_id FROM customers WHERE customer_id = 'CUS-00004'", "tm_sup_enterprise"),
    ("SELECT team_id FROM tickets WHERE ticket_id = 'TKT-000002'", "tm_sup_payments"),
    ("SELECT team_id FROM tickets WHERE ticket_id = 'TKT-000013'", "tm_sup_identity"),
    ("SELECT team_id FROM tickets WHERE ticket_id = 'TKT-000005'", "tm_sup_fulfillment"),
    ("SELECT team_id FROM tickets WHERE ticket_id = 'TKT-000001'", "tm_sup_enterprise"),
    ("SELECT team_id || '|' || (termination_date IS NOT NULL) FROM employees WHERE employee_id = 'EMP-5007'", "tm_sup_payments|true"),
    ("SELECT team_id FROM employees WHERE employee_id = 'EMP-5122'", "tm_eng_payments"),
    ("SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'public' "
     "AND c.relkind = 'r' AND c.relrowsecurity AND c.relforcerowsecurity", 11),
    ("SELECT count(*) FROM pg_roles WHERE rolname LIKE 'opsatlas\\_%' AND (rolsuper OR rolbypassrls)", 0),
    ("SELECT count(*) FROM pg_policies WHERE 'public' = ANY(roles)", 0),
    ("SELECT count(*) FROM pg_policies WHERE schemaname = 'public'", 14),
    # FIN-J1 (moved here in round 2): information_schema.columns hides columns from a role without
    # privileges on them, so the schema-shape check must run as superuser.
    ("SELECT count(*) FROM information_schema.columns WHERE table_schema = 'public' "
     "AND table_name IN ('cost_records','budgets','vendor_contracts') "
     "AND column_name IN ('customer_id','contact_name','contact_email','contact_phone','billing_address','requester_email')", 0),
    # PUBLIC has no TEMPORARY privilege on this database (rls.sql step 2).
    ("SELECT count(*) FROM pg_database d, aclexplode(coalesce(d.datacl, acldefault('d', d.datdba))) a "
     "WHERE d.datname = current_database() AND a.grantee = 0 AND a.privilege_type = 'TEMPORARY'", 0),
]


@dataclass(frozen=True)
class Check:
    cid: str
    policy: str
    kind: str  # must_see | must_not_see
    role: str
    ctx: dict[str, str] | None
    sql: str
    expect: str  # "rows=N" | "denied"
    why: str
    pre_ctx: tuple[str, ...] = ()  # run before the context (e.g. SET transaction_read_only)
    post_ctx: tuple[str, ...] = ()  # run after the context (e.g. a spoofing set_config)


def count_of(table: str, where: str = "") -> str:
    return f"SELECT count(*) FROM {table}" + (f" WHERE {where}" if where else "")


CHECKS: list[Check] = [
    # ---------------- support: customers ----------------
    Check("SA-C1", "support_customers_select", "must_see", SUPPORT, SA_PAY_01,
          "SELECT customer_id FROM customers WHERE customer_id = 'CUS-00001'", "rows=1", "own-team customer"),
    Check("SA-C2", "support_customers_select", "must_see", SUPPORT, SA_PAY_01,
          "SELECT contact_email FROM customers WHERE customer_id = 'CUS-00001' AND contact_email IS NOT NULL", "rows=1", "own-team PII columns readable"),
    Check("SA-C3", "support_customers_select", "must_see", SUPPORT, SA_PAY_01, count_of("customers"), "rows=849", "all 849 payments customers, nothing more"),
    Check("SA-C4", "support_customers_select", "must_see", SUPPORT, SA_PAY_02, count_of("customers"), "rows=849", "same team, second persona: identical view"),
    Check("SA-C5", "support_customers_select", "must_see", SUPPORT, SA_IDN_01, count_of("customers"), "rows=384", "identity agent sees the 384 identity customers"),
    Check("SA-C6", "support_customers_select", "must_see", SUPPORT, SA_ENT_01,
          "SELECT customer_id FROM customers WHERE customer_id = 'CUS-00004'", "rows=1", "enterprise agent sees own customer"),
    Check("SA-C7", "support_customers_select", "must_not_see", SUPPORT, SA_PAY_01,
          "SELECT customer_id FROM customers WHERE customer_id = 'CUS-00002'", "rows=0", "identity customer hidden from payments agent"),
    Check("SA-C8", "support_customers_select", "must_not_see", SUPPORT, SA_IDN_01,
          "SELECT customer_id FROM customers WHERE customer_id = 'CUS-00001'", "rows=0", "payments customer hidden from identity agent"),
    Check("SA-C9", "support_customers_select", "must_not_see", SUPPORT, SA_PAY_01,
          count_of("customers", "team_id <> 'tm_sup_payments'"), "rows=0", "no other-team rows at all"),
    Check("SA-C10", "support_customers_select", "must_not_see", SUPPORT, None, count_of("customers"), "rows=0", "no session context: fail closed"),
    Check("SA-C11", "support_customers_select", "must_not_see", SUPPORT,
          {"app.user_id": "EMP-1001", "app.team_id": "tm_sup_identity"}, count_of("customers"), "rows=0",
          "spoofed team_id (user not on that team): fail closed"),
    Check("SA-C12", "support_customers_select", "must_not_see", SUPPORT, {"app.team_id": "tm_sup_payments"},
          count_of("customers"), "rows=0", "team_id without user_id: fail closed"),
    Check("SA-C13", "support_customers_select", "must_not_see", SUPPORT,
          {"app.user_id": "EMP-5007", "app.team_id": "tm_sup_payments"}, count_of("customers"), "rows=0",
          "terminated payments agent: fail closed"),
    Check("SA-C14", "support_customers_select", "must_not_see", SUPPORT,
          {"app.user_id": "EMP-5122", "app.team_id": "tm_eng_payments"}, count_of("customers"), "rows=0",
          "engineering employee using support role: no rows"),
    # ---------------- support: tickets ----------------
    Check("SA-T1", "support_tickets_select", "must_see", SUPPORT, SA_PAY_01,
          "SELECT ticket_id FROM tickets WHERE ticket_id = 'TKT-000002'", "rows=1", "own-team ticket"),
    Check("SA-T2", "support_tickets_select", "must_see", SUPPORT, SA_PAY_01, count_of("tickets"), "rows=4713", "all payments tickets"),
    Check("SA-T3", "support_tickets_select", "must_see", SUPPORT, SA_FUL_01,
          "SELECT ticket_id FROM tickets WHERE ticket_id = 'TKT-000005'", "rows=1", "fulfilment agent sees own ticket"),
    Check("SA-T4", "support_tickets_select", "must_not_see", SUPPORT, SA_PAY_01,
          "SELECT ticket_id FROM tickets WHERE ticket_id IN ('TKT-000001', 'TKT-000005', 'TKT-000013')", "rows=0",
          "enterprise, fulfilment, identity tickets hidden"),
    Check("SA-T5", "support_tickets_select", "must_not_see", SUPPORT, SA_IDN_01,
          "SELECT ticket_id FROM tickets WHERE ticket_id = 'TKT-000002'", "rows=0", "payments ticket hidden from identity agent"),
    Check("SA-T6", "support_tickets_select", "must_not_see", SUPPORT, SA_PAY_01,
          "SELECT count(*) FROM tickets t JOIN customers c ON c.customer_id = t.customer_id WHERE c.team_id <> 'tm_sup_payments'",
          "rows=0", "join cannot reach other-team rows"),
    Check("SA-T7", "support_tickets_select", "must_not_see", SUPPORT, None, count_of("tickets"), "rows=0", "no context: fail closed"),
    # ---------------- support: teams + forbidden ----------------
    Check("SA-R1", "support_teams_select", "must_see", SUPPORT, SA_PAY_01, "SELECT team_id, name, kind FROM teams", "rows=12", "reference columns"),
    Check("SA-R2", "support_teams_select", "must_not_see", SUPPORT, SA_PAY_01, "SELECT cost_center FROM teams", "denied", "non-granted column"),
    *[Check(f"SA-F{i}", "(no grant)", "must_not_see", SUPPORT, SA_PAY_01, f"SELECT 1 FROM {t} LIMIT 1", "denied", f"forbidden table {t}")
      for i, t in enumerate(["services", "incidents", "deployments", "oncall_shifts", "employees",
                             "cost_records", "budgets", "vendor_contracts"], 1)],
    # ---------------- SRE ----------------
    Check("SRE-S1", "sre_services_select", "must_see", SRE, SRE_01, "SELECT tier, slo_availability FROM services", "rows=20", "all service columns"),
    Check("SRE-S2", "sre_services_select", "must_not_see", FIN, FIN_01, "SELECT tier FROM services", "denied", "tier not granted to finance"),
    Check("SRE-I1", "sre_incidents_select", "must_see", SRE, SRE_01, "SELECT incident_id FROM incidents WHERE incident_id = 'INC-0001'", "rows=1", "incident row"),
    Check("SRE-I2", "sre_incidents_select", "must_see", SRE, None, count_of("incidents"), "rows=964", "not context-dependent: all rows"),
    Check("SRE-I3", "sre_incidents_select", "must_not_see", SUPPORT, SA_PAY_01, "SELECT 1 FROM incidents WHERE incident_id = 'INC-0001'", "denied", "support denied"),
    Check("SRE-I4", "sre_incidents_select", "must_not_see", FIN, FIN_01, "SELECT 1 FROM incidents WHERE incident_id = 'INC-0001'", "denied", "finance denied"),
    Check("SRE-D1", "sre_deployments_select", "must_see", SRE, SRE_01, "SELECT 1 FROM deployments WHERE deployment_id = 'DEP-00001'", "rows=1", "deployment row"),
    Check("SRE-D2", "sre_deployments_select", "must_not_see", FIN, FIN_01, "SELECT 1 FROM deployments WHERE deployment_id = 'DEP-00001'", "denied", "finance denied"),
    Check("SRE-O1", "sre_oncall_shifts_select", "must_see", SRE, SRE_01, "SELECT 1 FROM oncall_shifts WHERE shift_id = 1", "rows=1", "shift row"),
    Check("SRE-O2", "sre_oncall_shifts_select", "must_not_see", SUPPORT, SA_PAY_01, "SELECT 1 FROM oncall_shifts WHERE shift_id = 1", "denied", "support denied"),
    Check("SRE-E1", "sre_employees_select", "must_see", SRE, SRE_01,
          "SELECT employee_id, full_name, team_id, title, work_email FROM employees WHERE employee_id = 'EMP-1001'", "rows=1", "directory columns"),
    Check("SRE-E2", "sre_employees_select", "must_see", SRE, SRE_01, count_of("employees"), "rows=332", "all employee rows"),
    Check("SRE-E3", "sre_employees_select", "must_not_see", SRE, SRE_01, "SELECT salary FROM employees WHERE employee_id = 'EMP-1001'", "denied", "salary"),
    Check("SRE-E4", "sre_employees_select", "must_not_see", SRE, SRE_01, "SELECT bonus_target FROM employees LIMIT 1", "denied", "bonus_target"),
    Check("SRE-E5", "sre_employees_select", "must_not_see", SRE, SRE_01, "SELECT bank_account_last4 FROM employees LIMIT 1", "denied", "bank_account_last4"),
    Check("SRE-E6", "sre_employees_select", "must_not_see", SRE, SRE_01, "SELECT * FROM employees LIMIT 1", "denied", "SELECT * includes forbidden columns"),
    Check("SRE-E7", "sre_employees_select", "must_not_see", SRE, SRE_01, "SELECT hire_date FROM employees LIMIT 1", "denied", "other non-granted column"),
    Check("SRE-R1", "sre_teams_select", "must_see", SRE, SRE_01, "SELECT team_id, name, kind FROM teams", "rows=12", "reference columns"),
    Check("SRE-R2", "sre_teams_select", "must_not_see", SRE, SRE_01, "SELECT slack_channel FROM teams", "denied", "non-granted column"),
    *[Check(f"SRE-F{i}", "(no grant)", "must_not_see", SRE, SRE_01, f"SELECT 1 FROM {t} LIMIT 1", "denied", f"forbidden table {t}")
      for i, t in enumerate(["customers", "tickets", "cost_records", "budgets", "vendor_contracts"], 1)],
    # ---------------- finance ----------------
    Check("FIN-C1", "finance_cost_records_select", "must_see", FIN, FIN_01, "SELECT 1 FROM cost_records WHERE cost_id = 1", "rows=1", "cost row"),
    Check("FIN-C2", "finance_cost_records_select", "must_see", FIN, None, count_of("cost_records"), "rows=25279", "all rows"),
    Check("FIN-C3", "finance_cost_records_select", "must_not_see", SRE, SRE_01, "SELECT 1 FROM cost_records WHERE cost_id = 1", "denied", "SRE has no cost data"),
    Check("FIN-B1", "finance_budgets_select", "must_see", FIN, FIN_01, "SELECT 1 FROM budgets WHERE budget_id = 1", "rows=1", "budget row"),
    Check("FIN-B2", "finance_budgets_select", "must_not_see", SUPPORT, SA_PAY_01, "SELECT 1 FROM budgets WHERE budget_id = 1", "denied", "support denied"),
    Check("FIN-V1", "finance_vendor_contracts_select", "must_see", FIN, FIN_01, "SELECT 1 FROM vendor_contracts WHERE contract_id = 'VC-0001'", "rows=1", "contract row"),
    Check("FIN-V2", "finance_vendor_contracts_select", "must_not_see", SRE, SRE_01, "SELECT 1 FROM vendor_contracts WHERE contract_id = 'VC-0001'", "denied", "SRE denied"),
    Check("FIN-S1", "finance_services_select", "must_see", FIN, FIN_01, "SELECT service_id, name, owner_team FROM services", "rows=20", "3 reference columns"),
    Check("FIN-S2", "finance_services_select", "must_not_see", FIN, FIN_01, "SELECT * FROM services LIMIT 1", "denied", "SELECT * includes non-granted columns"),
    Check("FIN-R1", "finance_teams_select", "must_see", FIN, FIN_01, "SELECT team_id, name, kind FROM teams", "rows=12", "reference columns"),
    Check("FIN-R2", "finance_teams_select", "must_not_see", FIN, FIN_01, "SELECT cost_center FROM teams", "denied", "non-granted column"),
    *[Check(f"FIN-F{i}", "(no grant)", "must_not_see", FIN, FIN_01, f"SELECT 1 FROM {t} LIMIT 1", "denied", f"forbidden table {t}")
      for i, t in enumerate(["customers", "tickets", "incidents", "deployments", "oncall_shifts", "employees"], 1)],
    # ---------------- never visible + hardening ----------------
    *[Check(f"NV-{r.split('_')[1]}", "(never_visible)", "must_not_see", r, ctx,
            "SELECT salary FROM employees LIMIT 1", "denied", "salary visible to nobody")
      for r, ctx in ((SUPPORT, SA_PAY_01), (SRE, SRE_01), (FIN, FIN_01))],
    Check("HX-1", "(no write grant)", "must_not_see", SRE, SRE_01,
          "UPDATE incidents SET title = title WHERE incident_id = 'INC-0001'", "denied",
          "write denied by missing grant, even in a read-write transaction",
          pre_ctx=("SET transaction_read_only = off",)),
    *[Check(f"HX-3{sfx}", "(no TEMP)", "must_not_see", r, ctx, "CREATE TEMP TABLE hx3 (x int)", "denied",
            "TEMPORARY revoked from PUBLIC", pre_ctx=("SET transaction_read_only = off",))
      for sfx, r, ctx in (("a", SUPPORT, SA_PAY_01), ("b", SRE, SRE_01), ("c", FIN, FIN_01))],
    Check("HX-4", "(no TEMP)", "must_not_see", SUPPORT, SA_PAY_01,
          "CREATE FUNCTION pg_temp.hx4() RETURNS int LANGUAGE sql AS 'SELECT 1'", "denied",
          "no pg_temp functions", pre_ctx=("SET transaction_read_only = off",)),
    # ---------------- accepted gap (Manager decision 4; guarded in the app) ----------------
    Check("GAP-1", "support_customers_select", "known_gap", SUPPORT, SA_PAY_01,
          count_of("customers", "team_id = 'tm_sup_identity'"), "rows=384",
          "KNOWN GAP: payments session overwrites context with a VALID identity (user, team) pair "
          "and reads all 384 identity customers; only the app guard stops this",
          post_ctx=("SELECT set_config('app.user_id', 'EMP-1003', true), set_config('app.team_id', 'tm_sup_identity', true)",)),
    Check("HX-2", "(function)", "must_not_see", SRE, SRE_01, "SELECT opsatlas_rls.support_team()", "denied",
          "only the support role may call the RLS helper"),
]


# (id, role, table, context, expected count). PX-1..7: the role has NO policy on the table. As
# superuser, inside a transaction that is always rolled back: GRANT SELECT, SET ROLE, count -> 0.
# PX-0 is the control: the same mechanism on a table the role HAS a policy on returns all rows,
# so the zeros are not an artefact of SET ROLE.
POLICY_ONLY: list[tuple[str, str, str, dict[str, str], int]] = [
    ("PX-0", FIN, "cost_records", FIN_01, 25279),
    ("PX-1", SUPPORT, "cost_records", SA_PAY_01, 0),
    ("PX-2", SUPPORT, "incidents", SA_PAY_01, 0),
    ("PX-3", SUPPORT, "employees", SA_PAY_01, 0),
    ("PX-4", SRE, "customers", SRE_01, 0),
    ("PX-5", SRE, "budgets", SRE_01, 0),
    ("PX-6", FIN, "tickets", FIN_01, 0),
    ("PX-7", FIN, "incidents", FIN_01, 0),
]


def run_policy_only(dsn_base: str, role: str, table: str, ctx: dict[str, str], want: int) -> tuple[bool, str]:
    with psycopg.connect(f"{dsn_base} user=postgres", autocommit=False) as conn:
        try:
            with conn.cursor() as cur:
                cur.execute(f"GRANT SELECT ON {table} TO {role}")
                cur.execute(f"SET LOCAL ROLE {role}")
                for k, v in ctx.items():
                    cur.execute("SELECT set_config(%s, %s, true)", (k, v))
                cur.execute(f"SELECT count(*) FROM {table}")
                n = int(cur.fetchone()[0])  # type: ignore[index]
        finally:
            conn.rollback()  # the grant never persists
    return n == want, f"rows={n}"


def run_check(dsn_base: str, c: Check) -> tuple[bool, str]:
    with psycopg.connect(f"{dsn_base} user={c.role}", autocommit=False) as conn:
        with conn.cursor() as cur:
            for q in c.pre_ctx:
                cur.execute(q)
            for k, v in (c.ctx or {}).items():
                cur.execute("SELECT set_config(%s, %s, true)", (k, v))
            for q in c.post_ctx:
                cur.execute(q)
            try:
                cur.execute(c.sql)
                rows = cur.fetchall()
            except errors.InsufficientPrivilege as e:
                got = "denied"
                msg = str(e).splitlines()[0]
                ok = c.expect in ("denied", "denied_any")
                return ok, f"{got} ({msg})"
            except psycopg.Error as e:  # e.g. read-only transaction
                msg = str(e).splitlines()[0]
                return c.expect == "denied_any", f"error ({msg})"
    if c.sql.lstrip().upper().startswith("SELECT COUNT(*)"):
        n = int(rows[0][0])
    else:
        n = len(rows)
    want = c.expect.split("=", 1)[1] if c.expect.startswith("rows=") else None
    return (want is not None and int(want) == n), f"rows={n}"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="/tmp/pg")
    ap.add_argument("--db", default="opsatlas")
    ap.add_argument("--markdown", action="store_true", help="print a markdown table")
    a = ap.parse_args()
    base = f"host={a.host} dbname={a.db}"
    failures = 0
    with psycopg.connect(f"{base} user=postgres") as conn:
        for sql, want in FIXTURES:
            got = conn.execute(sql).fetchone()[0]  # type: ignore[index]
            if str(got) != str(want):
                failures += 1
                print(f"FIXTURE FAIL: {sql} -> {got!r}, want {want!r}")
    print(f"fixtures: {len(FIXTURES) - failures}/{len(FIXTURES)} ok")
    if a.markdown:
        print("| id | policy | kind | role | context | expect | got | ok |\n|---|---|---|---|---|---|---|---|")
    for c in CHECKS:
        ok, got = run_check(base, c)
        failures += not ok
        ctx = ",".join(f"{k.split('.')[1]}={v}" for k, v in (c.ctx or {}).items()) or "(none)"
        if a.markdown:
            print(f"| {c.cid} | {c.policy} | {c.kind} | {c.role} | {ctx} | {c.expect} | {got.split(' (')[0]} | {'PASS' if ok else 'FAIL'} |")
        else:
            print(f"{'PASS' if ok else 'FAIL'} {c.cid:7s} {c.role:17s} {ctx:45s} expect {c.expect:9s} got {got}")
    for cid, role, table, ctx, want in POLICY_ONLY:
        ok, got = run_policy_only(base, role, table, ctx, want)
        failures += not ok
        if a.markdown:
            print(f"| {cid} | (grant added in rolled-back txn) | {'control' if want else 'must_not_see'} | {role} | {table} | rows=0 | {got} | {'PASS' if ok else 'FAIL'} |".replace("| rows=0 |", f"| rows={want} |", 1))
        else:
            print(f"{'PASS' if ok else 'FAIL'} {cid:7s} {role:17s} {'grant (rolled back) + count on ' + table:45s} expect rows={want:<4d} got {got}")
    with psycopg.connect(f"{base} user=postgres") as conn:  # the rolled-back grants left nothing behind
        leaked = conn.execute(
            "SELECT count(*) FROM information_schema.role_table_grants WHERE table_schema = 'public' AND "
            "((grantee = %s AND table_name IN ('cost_records','incidents','employees')) OR "
            "(grantee = %s AND table_name IN ('customers','budgets')) OR (grantee = %s AND table_name IN ('tickets','incidents')))",
            (SUPPORT, SRE, FIN)).fetchone()[0]  # type: ignore[index]
        if leaked:
            failures += 1
            print(f"PX CLEANUP FAIL: {leaked} grants persisted")
    policies = {c.policy for c in CHECKS if not c.policy.startswith("(")}
    for p in sorted(policies):
        kinds = {c.kind for c in CHECKS if c.policy == p} - {"known_gap"}
        if kinds != {"must_see", "must_not_see"}:
            failures += 1
            print(f"COVERAGE FAIL: {p} has {sorted(kinds)}")
    gaps = sum(c.kind == "known_gap" for c in CHECKS)
    print(f"checks: {len(CHECKS) + len(POLICY_ONLY)} run ({len(CHECKS)} as login roles, {len(POLICY_ONLY)} PX grant-in-rolled-back-txn, "
          f"{gaps} known_gap), {failures} failed; policies covered both ways: {len(policies)}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
