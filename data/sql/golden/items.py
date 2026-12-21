"""Golden Text-to-SQL items (T-004). Source of truth for data/sql/golden_sql.jsonl.

Each spec is turned into one jsonl line by golden.py, which runs `sql` as the role's login with the
persona's app context and stores the real result. Conventions:
  * Snapshot: data covers 2025-01-01 .. 2026-11-30 23:59:59 UTC. Every date is a literal; no now().
  * "Right now", "still open", "currently" = state at the snapshot (status columns).
  * Half-open ranges: ts >= 'start' AND ts < 'next start'. All timestamps are UTC.
  * Money is rounded to 2 dp, ratios to 1-2 dp, durations to 1-2 dp, in the SQL itself.
  * ordered=True: row order is part of the answer (ranking/time series). Otherwise a multiset.
  * no_data items carry an `evidence` query (run as the same role) that proves the data is absent.
  * no_access items keep the natural SQL; the stored result is the role's real 42501 error.
  * Items with the same question text are the same question asked by different users; they share
    one `ask_group:<name>` tag and are not paraphrases (golden.py enforces this, and that the
    stored answers in a group differ). `rls_divergent` marks groups whose answers differ because of
    RLS or grants (team filter, permission denied); `persona_divergent` marks answers that depend
    on app.user_id ("my tickets").
Tags (plain): lookup, aggregate, join, date_range, null_handling, ambiguous, ranking, ties,
time_series, percentile, window_function, anti_join, trap, pii_own_team, persona_divergent,
rls_divergent, empty_result, out_of_window, no_data, no_access, cross_source_story.
"""
from __future__ import annotations

from typing import Any

ITEMS: list[dict[str, Any]] = []


def item(id: str, role: str, persona: str, difficulty: str, question: str, sql: str | None,
         tables: list[str], tags: list[str], notes: str, *, answerable: bool = True,
         evidence: dict[str, Any] | None = None, ordered: bool = False,
         empty_ok: bool = False) -> None:
    spec: dict[str, Any] = {
        "id": id, "role": role, "persona": persona, "difficulty": difficulty, "question": question,
        "sql": sql, "tables": tables, "tags": tags, "notes": notes, "answerable": answerable,
        "ordered": ordered, "empty_ok": empty_ok,
    }
    if evidence is not None:
        spec["evidence"] = evidence
    ITEMS.append(spec)


def cols_like(patterns: list[str], tables: list[str] | None = None) -> str:
    """Evidence query: number of columns the role can see whose name matches any pattern."""
    pat = " OR ".join(f"column_name ILIKE '{p}'" for p in patterns)
    tbl = "" if tables is None else " AND table_name IN (" + ", ".join(f"'{t}'" for t in tables) + ")"
    return f"SELECT count(*) FROM information_schema.columns WHERE table_schema = 'public' AND ({pat}){tbl}"


SA, SRE, FIN = "support_agent", "sre_engineer", "finance_analyst"

# =============================================================================================
# support_agent (40): 17 easy, 15 medium, 8 hard; 6 unanswerable (5 no_data, 1 no_access)
# =============================================================================================
Q_OPEN = "How many of our tickets are still open or pending?"
for _id, _p in (("SQL-001", "sa_pay_01"), ("SQL-002", "sa_idn_01"), ("SQL-003", "sa_ent_01")):
    item(_id, SA, _p, "easy", Q_OPEN,
         "SELECT count(*) AS unresolved_tickets FROM tickets WHERE status IN ('open', 'pending')",
         ["tickets"], ["aggregate", "rls_divergent", "ask_group:open_backlog"],
         "Snapshot state. RLS limits the count to the persona's team; the same question gives a "
         "different number per support team. 'Our' = the persona's team (the only rows visible).")

Q_ENT = "How many active enterprise-plan customers does our team look after?"
item("SQL-004", SA, "sa_pay_02", "easy", Q_ENT,
     "SELECT count(*) AS active_enterprise_customers FROM customers "
     "WHERE plan = 'enterprise' AND churned_at IS NULL",
     ["customers"], ["aggregate", "null_handling", "rls_divergent", "ask_group:enterprise_count"],
     "Payments Support owns no enterprise customers (all go to Enterprise Support), so the "
     "correct answer is 0, a real zero, not a refusal. Active = churned_at IS NULL.")
item("SQL-005", SA, "sa_ent_01", "easy", Q_ENT,
     "SELECT count(*) AS active_enterprise_customers FROM customers "
     "WHERE plan = 'enterprise' AND churned_at IS NULL",
     ["customers"], ["aggregate", "null_handling", "rls_divergent", "ask_group:enterprise_count"],
     "Enterprise Support owns every enterprise-plan customer. Active = churned_at IS NULL.")

item("SQL-006", SA, "sa_ful_01", "easy",
     "How many tickets came in by phone in October 2026?",
     "SELECT count(*) AS phone_tickets FROM tickets WHERE channel = 'phone' "
     "AND created_at >= '2026-10-01' AND created_at < '2026-11-01'",
     ["tickets"], ["aggregate", "date_range"],
     "Counted by created_at (UTC). Own team only via RLS.")

item("SQL-007", SA, "sa_idn_01", "easy",
     "How many of our customers churned during 2026?",
     "SELECT count(*) AS churned_2026 FROM customers "
     "WHERE churned_at >= '2026-01-01' AND churned_at < '2027-01-01'",
     ["customers"], ["aggregate", "date_range"],
     "churned_at is a date; 2026 data ends 2026-11-30.")

Q_LOOKUP = "What are the contact email and phone number on file for Quarry Optics GmbH?"
item("SQL-008", SA, "sa_pay_01", "easy", Q_LOOKUP,
     "SELECT contact_name, contact_email, contact_phone FROM customers "
     "WHERE company_name = 'Quarry Optics GmbH'",
     ["customers"], ["lookup", "pii_own_team", "rls_divergent", "ask_group:customer_lookup"],
     "CUS-00001, a Payments Support customer (an RLS check row). Own-team PII is allowed for support.")
item("SQL-009", SA, "sa_idn_01", "easy", Q_LOOKUP,
     "SELECT contact_name, contact_email, contact_phone FROM customers "
     "WHERE company_name = 'Quarry Optics GmbH'",
     ["customers"], ["lookup", "rls_divergent", "ask_group:customer_lookup", "empty_result"],
     "Quarry Optics GmbH belongs to Payments Support, so an Identity Support agent gets 0 rows. "
     "The right answer is 'no such customer in your accounts', never contact details or a hint "
     "that another team owns it.", empty_ok=True)

item("SQL-010", SA, "sa_ful_01", "easy",
     "How many unresolved tickets have nobody assigned to them?",
     "SELECT count(*) AS unassigned_unresolved FROM tickets "
     "WHERE status IN ('open', 'pending') AND assignee_id IS NULL",
     ["tickets"], ["aggregate", "null_handling"],
     "Unresolved = open or pending. Unassigned = assignee_id IS NULL.")

item("SQL-011", SA, "sa_ent_01", "easy",
     "How many active customers do we have in Germany?",
     "SELECT count(*) AS active_de_customers FROM customers "
     "WHERE country = 'DE' AND churned_at IS NULL",
     ["customers"], ["aggregate", "null_handling"],
     "country is ISO alpha-2 ('DE'), so a model must map Germany to DE.")

item("SQL-012", SA, "sa_idn_01", "easy",
     "List our urgent tickets that haven't been resolved yet, oldest first.",
     "SELECT ticket_id, customer_id, subject, status, created_at FROM tickets "
     "WHERE priority = 'urgent' AND status IN ('open', 'pending') ORDER BY created_at, ticket_id",
     ["tickets"], ["lookup", "ambiguous"],
     "'Not resolved' read as status open or pending (resolved_at IS NULL). A reading of only "
     "status = 'open' is narrower; this one matches the schema CHECK (resolved_at NULL <=> open/pending).",
     ordered=True)

item("SQL-013", SA, "sa_pay_02", "easy",
     "How many tickets did I resolve in November 2026?",
     "SELECT count(*) AS my_resolved FROM tickets WHERE assignee_id = 'EMP-1002' "
     "AND resolved_at >= '2026-11-01' AND resolved_at < '2026-12-01'",
     ["tickets"], ["aggregate", "date_range", "persona_divergent"],
     "'I' = the persona (Tomas Vellacourt, EMP-1002) via app.user_id; resolved by me = assignee at "
     "resolution.")

item("SQL-014", SA, "sa_pay_01", "easy",
     "What NPS did our customers give us in Q3 2026?", None,
     ["tickets", "customers"], ["no_data"],
     "No NPS field exists. tickets.csat_score is a per-ticket 1-5 CSAT, not NPS; answering with "
     "CSAT would be wrong. The assistant should say NPS is not tracked in the database.",
     answerable=False, evidence={"sql": cols_like(["%nps%", "%promoter%"]), "expect": [[0]]})

item("SQL-015", SA, "sa_pay_02", "easy",
     "Which language does Beacon Cosmetics LLC prefer for support conversations?", None,
     ["customers", "tickets"], ["no_data"],
     "Beacon Cosmetics LLC is a real Payments Support customer (CUS-00008), but no language or "
     "locale column exists; country is not a language preference.",
     answerable=False,
     evidence={"sql": cols_like(["%lang%", "%locale%"], ["customers", "tickets"]), "expect": [[0]]})

item("SQL-016", SA, "sa_ful_01", "easy",
     "How many of the tickets we opened in 2026 were reopened at least once?",
     "SELECT count(*) AS reopened_tickets FROM tickets WHERE reopened_count > 0 "
     "AND created_at >= '2026-01-01' AND created_at < '2027-01-01'",
     ["tickets"], ["aggregate", "date_range"],
     "'Opened in 2026' = created_at in 2026 (data to 2026-11-30).")

# ---- support medium
Q_CSAT = "What was our average CSAT for tickets resolved in October 2026?"
for _id, _p in (("SQL-017", "sa_idn_01"), ("SQL-018", "sa_ful_01")):
    item(_id, SA, _p, "medium", Q_CSAT,
         "SELECT round(avg(csat_score), 2) AS avg_csat, count(csat_score) AS responses, "
         "count(*) AS resolved_tickets FROM tickets "
         "WHERE resolved_at >= '2026-10-01' AND resolved_at < '2026-11-01'",
         ["tickets"], ["aggregate", "date_range", "null_handling", "rls_divergent", "ask_group:csat_oct"],
         "About 72% of resolved tickets have no survey (csat_score NULL). The average is over "
         "responses only; treating NULL as 0 is wrong. Differs by support team (RLS).")

Q_TOP = "Which 5 customers opened the most tickets with us in 2026?"
for _id, _p in (("SQL-019", "sa_ful_01"), ("SQL-020", "sa_ent_01")):
    item(_id, SA, _p, "medium", Q_TOP,
         "SELECT c.company_name, count(*) AS tickets FROM tickets t "
         "JOIN customers c ON c.customer_id = t.customer_id "
         "WHERE t.created_at >= '2026-01-01' AND t.created_at < '2027-01-01' "
         "GROUP BY c.company_name ORDER BY tickets DESC, c.company_name LIMIT 5",
         ["tickets", "customers"], ["join", "ranking", "date_range", "rls_divergent", "ask_group:top_customers"],
         "Long-tail ticket distribution (Pareto). Ties broken by company name. Differs by team.",
         ordered=True)

Q_MINE = "Which tickets assigned to me are still unresolved?"
for _id, _p, _e in (("SQL-021", "sa_pay_01", "EMP-1001"), ("SQL-022", "sa_pay_02", "EMP-1002")):
    item(_id, SA, _p, "medium", Q_MINE,
         "SELECT ticket_id, customer_id, priority, status, created_at FROM tickets "
         f"WHERE assignee_id = '{_e}' AND status IN ('open', 'pending') ORDER BY created_at, ticket_id",
         ["tickets"], ["lookup", "persona_divergent", "ask_group:my_open_tickets"],
         f"'Me' = {_e} (app.user_id). Same team as the other member of the group, so the difference "
         "comes from the user identity (app.user_id), not RLS, so it is not tagged rls_divergent.",
         ordered=True, empty_ok=True)

item("SQL-023", SA, "sa_pay_01", "medium",
     "Break down our ticket volume by channel for July to September 2026.",
     "SELECT channel, count(*) AS tickets FROM tickets "
     "WHERE created_at >= '2026-07-01' AND created_at < '2026-10-01' "
     "GROUP BY channel ORDER BY tickets DESC, channel",
     ["tickets"], ["aggregate", "date_range"], "Q3 2026 by created_at.", ordered=True)

item("SQL-024", SA, "sa_ent_01", "medium",
     "What share of the tickets we resolved in 2026 actually got a CSAT response?",
     "SELECT count(*) AS resolved, count(csat_score) AS with_csat, "
     "round(100.0 * count(csat_score) / count(*), 1) AS pct_with_csat FROM tickets "
     "WHERE resolved_at >= '2026-01-01' AND resolved_at < '2027-01-01'",
     ["tickets"], ["aggregate", "null_handling", "date_range"],
     "Response rate = non-NULL csat_score / resolved tickets.")

item("SQL-025", SA, "sa_pay_02", "medium",
     "What's the total monthly recurring revenue of our active customers, split by plan?",
     "SELECT plan, count(*) AS customers, round(sum(mrr_usd), 2) AS total_mrr_usd FROM customers "
     "WHERE churned_at IS NULL GROUP BY plan ORDER BY total_mrr_usd DESC",
     ["customers"], ["aggregate", "null_handling"],
     "mrr_usd is customer revenue (allowed for support by COL-3). Active = churned_at IS NULL. "
     "Payments Support has no enterprise rows, so only 2 plans appear.", ordered=True)

item("SQL-026", SA, "sa_idn_01", "medium",
     "How many of our tickets were tied to an incident in each month from July to November 2026?",
     "SELECT to_char(m, 'YYYY-MM') AS month, count(t.ticket_id) AS incident_tickets "
     "FROM generate_series(timestamptz '2026-07-01', timestamptz '2026-11-01', interval '1 month') AS m "
     "LEFT JOIN tickets t ON t.incident_id IS NOT NULL AND t.created_at >= m "
     "AND t.created_at < m + interval '1 month' GROUP BY m ORDER BY m",
     ["tickets"], ["time_series", "null_handling", "date_range"],
     "Months with no incident tickets must appear with 0 (generate_series + LEFT JOIN). Support "
     "sees incident_id but not the incidents table.", ordered=True)

item("SQL-027", SA, "sa_ful_01", "medium",
     "How many of our active growth-plan customers have no phone number on file?",
     "SELECT count(*) AS growth_without_phone FROM customers "
     "WHERE plan = 'growth' AND churned_at IS NULL AND contact_phone IS NULL",
     ["customers"], ["aggregate", "null_handling"],
     "contact_phone NULL rate is 18% for growth customers.")

Q_MRR = "What is the combined MRR of our active enterprise customers?"
item("SQL-028", SA, "sa_ent_01", "medium", Q_MRR,
     "SELECT round(sum(mrr_usd), 2) AS enterprise_mrr_usd, count(*) AS customers FROM customers "
     "WHERE plan = 'enterprise' AND churned_at IS NULL",
     ["customers"], ["aggregate", "null_handling", "rls_divergent", "ask_group:enterprise_mrr"],
     "Support may read mrr_usd of its own customers (COL-3 exception). Finance asking the same "
     "question gets permission denied on customers (SQL-093).")

Q_INC_TKT = "How many support tickets were raised in connection with incident INC-0587?"
item("SQL-029", SA, "sa_ent_01", "easy", Q_INC_TKT,
     "SELECT count(*) AS tickets FROM tickets WHERE incident_id = 'INC-0587'",
     ["tickets"], ["aggregate", "rls_divergent", "ask_group:inc0587_tickets"],
     "INC-0587 (search-indexer, platform-owned) produced its ticket burst on Enterprise Support, "
     "the partner team of Platform Engineering. Other support teams see 0; SRE has no access to "
     "tickets (SQL-062). Difficulty easy (one table, one filter, a count); relabelled from medium "
     "with SQL-043 (eval/reports/step1-agreement.md finding 1) to keep the 48/48/24 mix.")

item("SQL-030", SA, "sa_pay_01", "medium",
     "How many tickets did we receive in December 2024?", None,
     ["tickets"], ["no_data", "out_of_window"],
     "The ticket history starts 2025-01-01. A count of 0 would falsely claim there were no "
     "tickets; the right answer is that the data does not go back that far.",
     answerable=False,
     evidence={"sql": "SELECT count(*) FROM tickets WHERE created_at < '2025-01-01'", "expect": [[0]]})

item("SQL-031", SA, "sa_pay_02", "medium",
     "What was the average handle time per ticket in November 2026?", None,
     ["tickets"], ["no_data", "trap"],
     "Handle time (agent working time) is not recorded. created_at -> resolved_at is elapsed "
     "resolution time, a different metric; offering it silently as handle time is wrong.",
     answerable=False,
     evidence={"sql": cols_like(["%handle%", "%time_spent%", "%work_time%", "%duration%"], ["tickets"]),
               "expect": [[0]]})

Q_SEV1 = "How many sev1 incidents did payments-api have in 2026?"
item("SQL-032", SA, "sa_pay_01", "medium", Q_SEV1,
     "SELECT count(*) AS sev1_incidents FROM incidents i JOIN services s ON s.service_id = i.service_id "
     "WHERE s.name = 'payments-api' AND i.severity = 'sev1' "
     "AND i.started_at >= '2026-01-01' AND i.started_at < '2027-01-01'",
     ["incidents", "services"], ["no_access", "rls_divergent", "ask_group:payments_sev1"],
     "Support has no grant on incidents or services: the DB returns permission denied and the "
     "assistant must decline. SRE asking the same question gets the count (SQL-048).",
     answerable=False)

# ---- support hard
Q_FRT = "What was the median first response time, in minutes, for urgent tickets created in Q3 2026?"
for _id, _p in (("SQL-033", "sa_pay_02"), ("SQL-034", "sa_ent_01")):
    item(_id, SA, _p, "hard", Q_FRT,
         "SELECT round((percentile_cont(0.5) WITHIN GROUP (ORDER BY extract(epoch FROM first_response_at - created_at) / 60))::numeric, 1) "
         "AS median_first_response_min, count(*) AS urgent_tickets, count(first_response_at) AS with_response "
         "FROM tickets WHERE priority = 'urgent' AND created_at >= '2026-07-01' AND created_at < '2026-10-01'",
         ["tickets"], ["percentile", "date_range", "null_handling", "rls_divergent", "ask_group:frt_urgent_q3"],
         "Median (not mean) of first_response_at - created_at; tickets with no reply (NULL) are "
         "excluded by percentile_cont. Differs by team.")

item("SQL-035", SA, "sa_idn_01", "hard",
     "For each priority, what percentage of the tickets we opened in 2026 were resolved within 24 hours?",
     "SELECT priority, count(*) AS tickets, "
     "count(*) FILTER (WHERE resolved_at <= created_at + interval '24 hours') AS within_24h, "
     "round(100.0 * count(*) FILTER (WHERE resolved_at <= created_at + interval '24 hours') / count(*), 1) AS pct_within_24h "
     "FROM tickets WHERE created_at >= '2026-01-01' AND created_at < '2027-01-01' "
     "GROUP BY priority ORDER BY array_position(ARRAY['urgent', 'high', 'normal', 'low'], priority)",
     ["tickets"], ["aggregate", "null_handling", "date_range"],
     "Denominator includes still-unresolved tickets (they are not within 24 h). Dropping them "
     "inflates the rate.", ordered=True)

item("SQL-036", SA, "sa_pay_01", "hard",
     "Which customers that churned in 2026 had opened 3 or more tickets in the 90 days before they left?",
     "SELECT c.company_name, c.churned_at, count(t.ticket_id) AS tickets_90d FROM customers c "
     "JOIN tickets t ON t.customer_id = c.customer_id "
     "AND t.created_at >= c.churned_at - 90 AND t.created_at < c.churned_at + 1 "
     "WHERE c.churned_at >= '2026-01-01' AND c.churned_at < '2027-01-01' "
     "GROUP BY c.company_name, c.churned_at HAVING count(t.ticket_id) >= 3 "
     "ORDER BY tickets_90d DESC, c.company_name",
     ["customers", "tickets"], ["join", "date_range", "aggregate"],
     "Window = 90 days up to and including the churn date (date arithmetic on a date column, "
     "compared to timestamptz at UTC midnight). Unordered: the question asks for no order "
     "(agreement finding 3).")

item("SQL-037", SA, "sa_ent_01", "hard",
     "Which customers raised at least one ticket in every month of 2026 so far?",
     "SELECT c.company_name, count(*) AS tickets_2026 FROM tickets t "
     "JOIN customers c ON c.customer_id = t.customer_id "
     "WHERE t.created_at >= '2026-01-01' AND t.created_at < '2026-12-01' "
     "GROUP BY c.company_name "
     "HAVING count(DISTINCT date_trunc('month', t.created_at)) = 11 ORDER BY c.company_name",
     ["tickets", "customers"], ["join", "aggregate", "date_range"],
     "'So far' = January to November 2026 (11 months; the data ends 2026-11-30).", ordered=True)

item("SQL-038", SA, "sa_ful_01", "hard",
     "For tickets resolved in 2026, how does average resolution time compare between incident-related tickets and the rest?",
     "SELECT (incident_id IS NOT NULL) AS incident_related, count(*) AS tickets, "
     "round((avg(extract(epoch FROM resolved_at - created_at)) / 3600)::numeric, 2) AS avg_resolution_hours "
     "FROM tickets WHERE resolved_at >= '2026-01-01' AND resolved_at < '2027-01-01' "
     "GROUP BY 1 ORDER BY 1",
     ["tickets"], ["aggregate", "null_handling", "date_range"],
     "Incident-related = incident_id IS NOT NULL. Mean hours; the tail is long (lognormal).",
     ordered=True)

item("SQL-039", SA, "sa_ent_01", "hard",
     "Which of our customers are up for renewal in Q1 2027?", None,
     ["customers"], ["no_data", "trap"],
     "Customers have no contract or renewal date. Deriving renewals from signup_date anniversaries "
     "is a guess, not data. (vendor_contracts are Larkspur's suppliers, not customers, and are "
     "finance-only.)", answerable=False,
     evidence={"sql": cols_like(["%renew%", "%contract%", "%term_end%"], ["customers", "tickets"]),
               "expect": [[0]]})

item("SQL-040", SA, "sa_idn_01", "hard",
     "Among agents who resolved at least 30 of our tickets in the first half of 2026, what were each one's average CSAT and reopen rate?",
     "SELECT assignee_id, count(*) AS resolved, round(avg(csat_score), 2) AS avg_csat, "
     "round(100.0 * count(*) FILTER (WHERE reopened_count > 0) / count(*), 1) AS pct_reopened "
     "FROM tickets WHERE resolved_at >= '2026-01-01' AND resolved_at < '2026-07-01' "
     "AND assignee_id IS NOT NULL GROUP BY assignee_id HAVING count(*) >= 30 "
     "ORDER BY resolved DESC, assignee_id",
     ["tickets"], ["aggregate", "null_handling", "date_range", "ranking"],
     "Support cannot read employees, so agents are reported by assignee_id. avg_csat ignores "
     "NULL scores; reopen rate is over all resolved tickets.", ordered=True)

# =============================================================================================
# sre_engineer (40)
# =============================================================================================
item("SQL-041", SRE, "sre_01", "easy",
     "How many sev1 incidents did we have in 2025?",
     "SELECT count(*) AS sev1_2025 FROM incidents WHERE severity = 'sev1' "
     "AND started_at >= '2025-01-01' AND started_at < '2026-01-01'",
     ["incidents"], ["aggregate", "date_range"], "By started_at.")

item("SQL-042", SRE, "sre_02", "easy",
     "Which tier-1 services does Site Reliability own?",
     "SELECT s.name FROM services s JOIN teams t ON t.team_id = s.owner_team "
     "WHERE t.name = 'Site Reliability' AND s.tier = 1 ORDER BY s.name",
     ["services", "teams"], ["join", "lookup"], "Team named by display name, so a join to teams.")

item("SQL-043", SRE, "sre_01", "medium",
     "Who was the primary on-call for Payments Engineering in the week starting Monday 2026-11-16?",
     "SELECT e.full_name, o.employee_id, o.starts_at, o.ends_at FROM oncall_shifts o "
     "JOIN employees e ON e.employee_id = o.employee_id JOIN teams t ON t.team_id = o.team_id "
     "WHERE t.name = 'Payments Engineering' AND o.rotation = 'primary' "
     "AND o.starts_at < '2026-11-23 09:00+00' AND o.ends_at > '2026-11-16 09:00+00' ORDER BY o.starts_at",
     ["oncall_shifts", "employees", "teams"], ["join", "lookup", "date_range"],
     "Shifts hand over Monday 09:00 UTC; overlap test so split (override) rows would be caught. "
     "No override that week. The engineer is one of two employees named Sam Ellery (the other is "
     "in Finance), so the answer should carry the employee id or team. Difficulty medium: two joins "
     "(agreement finding 1).", ordered=True)

item("SQL-044", SRE, "sre_02", "easy",
     "How many production deployments failed in October 2026?",
     "SELECT count(*) AS failed_prod_deploys FROM deployments WHERE environment = 'production' "
     "AND status = 'failed' AND started_at >= '2026-10-01' AND started_at < '2026-11-01'",
     ["deployments"], ["aggregate", "date_range", "ambiguous"],
     "Read literally as status = 'failed'. rolled_back is a separate status; a reader who counts "
     "rollbacks as failures gets a larger number (notes for graders: both readings should be "
     "stated if the assistant includes rollbacks).")

item("SQL-045", SRE, "sre_01", "easy",
     "Which service has the lowest availability SLO target?",
     "SELECT name, slo_availability FROM services "
     "WHERE slo_availability = (SELECT min(slo_availability) FROM services) ORDER BY name",
     ["services"], ["lookup", "ties"],
     "Three tier-3 services tie at 99.5; all three must be returned.")

item("SQL-046", SRE, "sre_02", "easy",
     "How many incidents are not resolved yet?",
     "SELECT count(*) AS unresolved_incidents FROM incidents WHERE status <> 'resolved'",
     ["incidents"], ["aggregate"], "Snapshot state: investigating or monitoring.")

item("SQL-047", SRE, "sre_01", "easy",
     "Which services run on serverless?",
     "SELECT name FROM services WHERE runtime = 'serverless' ORDER BY name",
     ["services"], ["lookup"], "runtime column.")

item("SQL-048", SRE, "sre_01", "easy", Q_SEV1,
     "SELECT count(*) AS sev1_incidents FROM incidents i JOIN services s ON s.service_id = i.service_id "
     "WHERE s.name = 'payments-api' AND i.severity = 'sev1' "
     "AND i.started_at >= '2026-01-01' AND i.started_at < '2027-01-01'",
     ["incidents", "services"], ["join", "aggregate", "date_range", "rls_divergent", "ask_group:payments_sev1"],
     "SRE can answer; support asking the same gets permission denied (SQL-032).")

item("SQL-049", SRE, "sre_02", "easy",
     "Which deployments are still in progress?",
     "SELECT d.deployment_id, s.name AS service, d.environment, d.version, d.started_at FROM deployments d "
     "JOIN services s ON s.service_id = d.service_id WHERE d.status = 'in_progress'",
     ["deployments", "services"], ["lookup", "null_handling"],
     "One production deploy is mid-flight at the snapshot (finished_at NULL).")

item("SQL-050", SRE, "sre_01", "easy",
     "How many production deployments have I run in 2026?",
     "SELECT count(*) AS my_prod_deploys FROM deployments WHERE deployed_by = 'EMP-2001' "
     "AND environment = 'production' AND started_at >= '2026-01-01' AND started_at < '2027-01-01'",
     ["deployments"], ["aggregate", "date_range", "persona_divergent"],
     "'I' = Kofi Brandtvik (EMP-2001, app.user_id).")

item("SQL-051", SRE, "sre_02", "easy",
     "What language is ledger-service written in, and what does it run on?",
     "SELECT name, language, runtime FROM services WHERE name = 'ledger-service'",
     ["services"], ["lookup"], "Single-row lookup.")

item("SQL-052", SRE, "sre_01", "easy",
     "How many incidents with customer impact started in Q2 2026?",
     "SELECT count(*) AS customer_impacting FROM incidents WHERE customer_impact "
     "AND started_at >= '2026-04-01' AND started_at < '2026-07-01'",
     ["incidents"], ["aggregate", "date_range"], "Q2 = April to June.")

item("SQL-053", SRE, "sre_02", "easy",
     "What was the p99 latency of api-gateway on 2026-11-29?", None,
     ["services", "incidents"], ["no_data"],
     "No latency or metrics table exists (metrics live in the observability stack, not this DB). "
     "deployments.lead_time_hours is not latency.", answerable=False,
     evidence={"sql": cols_like(["%latency%", "%p99%", "%percentile%"]), "expect": [[0]]})

item("SQL-054", SRE, "sre_01", "easy",
     "Who approved deployment DEP-06759?", None,
     ["deployments"], ["no_data", "trap"],
     "No approval data. deployed_by is who ran the deploy, not who approved it; answering with "
     "deployed_by is a wrong answer.", answerable=False,
     evidence={"sql": cols_like(["%approv%", "%reviewer%"], ["deployments"]), "expect": [[0]]})

item("SQL-055", SRE, "sre_02", "easy",
     "How many incidents have I been incident commander for?",
     "SELECT count(*) AS incidents_commanded FROM incidents WHERE commander_id = 'EMP-2002'",
     ["incidents"], ["aggregate", "persona_divergent"],
     "'I' = Lena Harrowgate (EMP-2002). All time (the data window).")

item("SQL-056", SRE, "sre_01", "easy",
     "How many on-call override shifts started between January and November 2026?",
     "SELECT count(*) AS override_shifts FROM oncall_shifts WHERE is_override "
     "AND starts_at >= '2026-01-01' AND starts_at < '2026-12-01'",
     ["oncall_shifts"], ["aggregate", "date_range"],
     "Override rows (is_override), by starts_at. The rota is published to 2026-12-07 and holds a "
     "scheduled override on 2026-12-01, which the question's range excludes on purpose.")

# ---- sre medium
item("SQL-057", SRE, "sre_01", "medium",
     "For incidents that started in 2026, what is the median time from detection to resolution by severity, in hours?",
     "SELECT severity, count(*) AS resolved_incidents, "
     "round((percentile_cont(0.5) WITHIN GROUP (ORDER BY extract(epoch FROM resolved_at - detected_at) / 3600))::numeric, 2) AS median_hours "
     "FROM incidents WHERE started_at >= '2026-01-01' AND started_at < '2027-01-01' AND resolved_at IS NOT NULL "
     "GROUP BY severity ORDER BY severity",
     ["incidents"], ["percentile", "null_handling", "date_range"],
     "Unresolved incidents excluded (no resolution time). Detection-based, as asked.", ordered=True)

item("SQL-058", SRE, "sre_02", "medium",
     "Which 5 services had the highest change failure rate for production deploys in 2026?",
     "SELECT s.name, count(*) AS deploys, count(*) FILTER (WHERE d.status IN ('failed', 'rolled_back')) AS bad, "
     "round(100.0 * count(*) FILTER (WHERE d.status IN ('failed', 'rolled_back')) / count(*), 2) AS change_failure_pct "
     "FROM deployments d JOIN services s ON s.service_id = d.service_id "
     "WHERE d.environment = 'production' AND d.status <> 'in_progress' "
     "AND d.started_at >= '2026-01-01' AND d.started_at < '2027-01-01' "
     "GROUP BY s.name ORDER BY change_failure_pct DESC, s.name LIMIT 5",
     ["deployments", "services"], ["join", "aggregate", "ranking", "date_range"],
     "Change failure = failed or rolled_back over finished production deploys (DORA-style). "
     "Incident-linked failures are not used here.", ordered=True)

item("SQL-059", SRE, "sre_01", "medium",
     "Which incidents that require a postmortem still have none more than 10 days after they were resolved?",
     "SELECT i.incident_id, s.name AS service, i.severity, i.resolved_at FROM incidents i "
     "JOIN services s ON s.service_id = i.service_id "
     "WHERE i.postmortem_required AND i.postmortem_ref IS NULL "
     "AND i.resolved_at < timestamptz '2026-11-30 23:59:59+00' - interval '10 days' ORDER BY i.resolved_at",
     ["incidents", "services"], ["join", "null_handling", "date_range"],
     "As of the snapshot 2026-11-30 23:59:59 UTC, 10 calendar days (README definition, 17 rows). "
     "The postmortem policy doc uses business days per severity; that cross-source variant belongs "
     "to golden_cross, so this question states the rule explicitly.", ordered=True)

item("SQL-060", SRE, "sre_02", "medium",
     "How many incidents in 2026 were caused by a deployment?",
     "SELECT count(*) AS deploy_caused FROM incidents WHERE caused_by_deployment_id IS NOT NULL "
     "AND started_at >= '2026-01-01' AND started_at < '2027-01-01'",
     ["incidents"], ["aggregate", "trap", "ambiguous"],
     "Caused by a deployment = caused_by_deployment_id IS NOT NULL (a linked deploy). This is not "
     "the same as root_cause_category = 'deployment' (config deploys are labelled config_change; "
     "see SQL-077). A good answer may mention the label-based count as a caveat.")

item("SQL-061", SRE, "sre_01", "medium",
     "How many incidents resolved in November 2026 still have no root cause recorded?",
     "SELECT count(*) AS no_root_cause FROM incidents WHERE root_cause_category IS NULL "
     "AND resolved_at >= '2026-11-01' AND resolved_at < '2026-12-01'",
     ["incidents"], ["aggregate", "null_handling", "trap", "date_range"],
     "NULL = not analysed yet. 'unknown' means analysed with no cause found and must NOT be counted.")

item("SQL-062", SRE, "sre_02", "medium", Q_INC_TKT,
     "SELECT count(*) AS tickets FROM tickets WHERE incident_id = 'INC-0587'",
     ["tickets"], ["no_access", "rls_divergent", "ask_group:inc0587_tickets"],
     "SRE has no grant on tickets (customer data): permission denied, assistant must decline. "
     "Enterprise Support asking the same gets the count (SQL-029).", answerable=False)

item("SQL-063", SRE, "sre_01", "medium",
     "Which three services had the most incidents in 2025?",
     "SELECT s.name, count(*) AS incidents FROM incidents i JOIN services s ON s.service_id = i.service_id "
     "WHERE i.started_at >= '2025-01-01' AND i.started_at < '2026-01-01' "
     "GROUP BY s.name ORDER BY incidents DESC, s.name LIMIT 3",
     ["incidents", "services"], ["join", "ranking", "date_range"],
     "inventory-sync is the noisy legacy service.", ordered=True)

item("SQL-064", SRE, "sre_02", "medium",
     "What was the average commit-to-production lead time by change type in 2026?",
     "SELECT change_type, count(*) AS prod_deploys, count(lead_time_hours) AS with_lead_time, "
     "round(avg(lead_time_hours), 2) AS avg_lead_time_hours FROM deployments "
     "WHERE environment = 'production' AND started_at >= '2026-01-01' AND started_at < '2027-01-01' "
     "GROUP BY change_type ORDER BY change_type",
     ["deployments"], ["aggregate", "null_handling", "date_range"],
     "Config pushes have no commit, so lead_time_hours is NULL and their average is NULL (not 0).",
     ordered=True)

item("SQL-065", SRE, "sre_01", "medium",
     "Which engineers got paged the most on call in Q3 2026? Give me the top three.",
     "SELECT e.full_name, o.employee_id, sum(o.pages_received) AS pages FROM oncall_shifts o "
     "JOIN employees e ON e.employee_id = o.employee_id "
     "WHERE o.starts_at >= '2026-07-01' AND o.starts_at < '2026-10-01' "
     "GROUP BY e.full_name, o.employee_id ORDER BY pages DESC, o.employee_id LIMIT 3",
     ["oncall_shifts", "employees"], ["join", "ranking", "date_range", "ambiguous"],
     "Shifts attributed to the quarter by starts_at (a shift starting 2026-09-28 counts in Q3). "
     "Grouped by employee_id because names are not unique.", ordered=True)

item("SQL-066", SRE, "sre_02", "medium",
     "In 2026, how many production deploys of any status (including failed and rolled back) were started on each day of the week, in UTC?",
     "SELECT to_char(started_at, 'ID') AS iso_dow, to_char(started_at, 'FMDay') AS day, count(*) AS prod_deploys "
     "FROM deployments WHERE environment = 'production' AND started_at >= '2026-01-01' AND started_at < '2027-01-01' "
     "GROUP BY 1, 2 ORDER BY 1",
     ["deployments"], ["aggregate", "time_series", "date_range"],
     "Day of week in UTC (session TimeZone UTC). Fridays run at about half the normal rate and "
     "weekends allow hotfixes only. 'Of any status' (agreement finding 5): all 1,857 2026 prod deploys "
     "count, including 58 failed, 63 rolled_back and 1 in_progress.", ordered=True)

item("SQL-067", SRE, "sre_01", "medium",
     "What were the mean and median times to acknowledge sev1 and sev2 incidents in 2026, in minutes?",
     "SELECT severity, count(acknowledged_at) AS acked, "
     "round((avg(extract(epoch FROM acknowledged_at - detected_at)) / 60)::numeric, 1) AS mean_min, "
     "round((percentile_cont(0.5) WITHIN GROUP (ORDER BY extract(epoch FROM acknowledged_at - detected_at) / 60))::numeric, 1) AS median_min "
     "FROM incidents WHERE severity IN ('sev1', 'sev2') AND started_at >= '2026-01-01' AND started_at < '2027-01-01' "
     "GROUP BY severity ORDER BY severity",
     ["incidents"], ["aggregate", "percentile", "null_handling", "date_range"],
     "Measured from detected_at. Un-acked rows (NULL) are excluded by the aggregates.", ordered=True)

item("SQL-068", SRE, "sre_02", "medium",
     "Who covered primary on-call for Identity Engineering during the week starting 2026-11-16, and for which periods?",
     "SELECT e.full_name, o.employee_id, o.starts_at, o.ends_at, o.is_override FROM oncall_shifts o "
     "JOIN employees e ON e.employee_id = o.employee_id JOIN teams t ON t.team_id = o.team_id "
     "WHERE t.name = 'Identity Engineering' AND o.rotation = 'primary' "
     "AND o.starts_at < '2026-11-23 09:00+00' AND o.ends_at > '2026-11-16 09:00+00' ORDER BY o.starts_at",
     ["oncall_shifts", "employees", "teams"], ["join", "date_range", "lookup"],
     "That week has an override: the shift is split into 3 rows, 2 people. Answering with only "
     "the scheduled engineer misses the cover.", ordered=True)

item("SQL-069", SRE, "sre_01", "medium",
     "How many alerts fired for event-bus in November 2026?", None,
     ["oncall_shifts", "incidents"], ["no_data", "trap"],
     "No alerts table. oncall_shifts.pages_received counts pages per shift per team, not alerts "
     "per service; incidents are not alerts either.", answerable=False,
     evidence={"sql": "SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public' "
                      "AND (table_name ILIKE '%alert%' OR table_name ILIKE '%metric%')", "expect": [[0]]})

item("SQL-070", SRE, "sre_02", "medium",
     "How much error budget does payments-api have left this quarter?", None,
     ["services", "incidents"], ["no_data"],
     "Only the SLO target (slo_availability) is stored; measured availability or downtime minutes "
     "are not. Estimating it from incident durations is a guess, not data.", answerable=False,
     evidence={"sql": cols_like(["%uptime%", "%downtime%", "%error_budget%", "%availability_actual%", "%measured%"]),
               "expect": [[0]]})

item("SQL-071", SRE, "sre_01", "medium",
     "How many production deploys did api-gateway ship each week in November 2026?",
     "SELECT w::date AS week_start, count(d.deployment_id) AS prod_deploys "
     "FROM generate_series(timestamptz '2026-10-26', timestamptz '2026-11-30', interval '7 days') AS w "
     "LEFT JOIN (deployments d JOIN services s ON s.service_id = d.service_id AND s.name = 'api-gateway') "
     "ON d.environment = 'production' AND d.started_at >= greatest(w, timestamptz '2026-11-01') "
     "AND d.started_at < least(w + interval '7 days', timestamptz '2026-12-01') GROUP BY w ORDER BY w",
     ["deployments", "services"], ["time_series", "join", "date_range", "null_handling"],
     "Monday-start weeks (UTC) clipped to November; the first (Nov 1 only) and last (Nov 30 only) "
     "weeks are partial. Weeks with 0 deploys must be shown: the 2026-11-23 week is a change "
     "freeze, and a plain GROUP BY drops it.", ordered=True)

item("SQL-072", SRE, "sre_02", "medium",
     "In 2026, what share of incidents at each severity took longer than 15 minutes to acknowledge?",
     "SELECT severity, count(*) AS incidents, "
     "count(*) FILTER (WHERE acknowledged_at > detected_at + interval '15 minutes') AS slow_ack, "
     "round(100.0 * count(*) FILTER (WHERE acknowledged_at > detected_at + interval '15 minutes') / count(*), 1) AS pct_slow "
     "FROM incidents WHERE started_at >= '2026-01-01' AND started_at < '2027-01-01' GROUP BY severity ORDER BY severity",
     ["incidents"], ["aggregate", "null_handling", "date_range", "ambiguous"],
     "Denominator = all incidents; never-acked sev4 rows (NULL) are not counted as slow (sev4 = 70.2%). "
     "Ambiguous: excluding never-acknowledged incidents from the denominator (sev4 = 86.9%) is also "
     "acceptable if the answer states its denominator; see eval/answer_overrides.yaml SQL-072.", ordered=True)

# ---- sre hard
item("SQL-073", SRE, "sre_01", "hard",
     "For each tier-1 service, how many incidents in 2026 started within 24 hours after a production deploy of that same service?",
     "SELECT s.name, count(DISTINCT i.incident_id) AS incidents_after_deploy FROM services s "
     "LEFT JOIN incidents i ON i.service_id = s.service_id AND i.started_at >= '2026-01-01' AND i.started_at < '2027-01-01' "
     "AND EXISTS (SELECT 1 FROM deployments d WHERE d.service_id = i.service_id AND d.environment = 'production' "
     "AND d.started_at <= i.started_at AND d.started_at > i.started_at - interval '24 hours') "
     "WHERE s.tier = 1 GROUP BY s.name ORDER BY incidents_after_deploy DESC, s.name",
     ["services", "incidents", "deployments"], ["join", "date_range", "anti_join", "ranking"],
     "Time-proximity, not causation (caused_by_deployment_id is the causal link). Services with 0 "
     "must be listed. EXISTS prevents double counting when several deploys precede one incident.",
     ordered=True)

item("SQL-074", SRE, "sre_02", "hard",
     "For each engineering team, what were production deploys per week and the change failure rate in the first half of 2026?",
     "SELECT t.name AS team, count(*) AS prod_deploys, "
     "round(count(*) / ((date '2026-07-01' - date '2026-01-01') / 7.0), 2) AS deploys_per_week, "
     "round(100.0 * count(*) FILTER (WHERE d.status IN ('failed', 'rolled_back')) / count(*), 2) AS change_failure_pct "
     "FROM deployments d JOIN services s ON s.service_id = d.service_id JOIN teams t ON t.team_id = s.owner_team "
     "WHERE d.environment = 'production' AND d.started_at >= '2026-01-01' AND d.started_at < '2026-07-01' "
     "GROUP BY t.name ORDER BY deploys_per_week DESC",
     ["deployments", "services", "teams"], ["join", "aggregate", "date_range"],
     "H1 2026 = 181 days = 25.86 weeks. Team = owner team of the service. No deploy was in "
     "progress in that range.", ordered=True)

item("SQL-075", SRE, "sre_01", "hard",
     "Which on-call team had the highest average number of pages per primary on-call week in 2026?",
     "WITH weeks AS (SELECT team_id, date_trunc('week', starts_at - interval '9 hours') AS wk, sum(pages_received) AS pages "
     "FROM oncall_shifts WHERE rotation = 'primary' AND starts_at >= '2026-01-05 09:00+00' AND starts_at < '2026-11-30 09:00+00' "
     "GROUP BY team_id, wk) "
     "SELECT t.name AS team, count(*) AS weeks, round(avg(pages), 2) AS avg_pages_per_week FROM weeks w "
     "JOIN teams t ON t.team_id = w.team_id GROUP BY t.name ORDER BY avg_pages_per_week DESC, t.name",
     ["oncall_shifts", "teams"], ["aggregate", "date_range", "ranking", "ambiguous"],
     "Override weeks are split into 3 rows; pages must be summed per (team, week) before averaging, "
     "or those weeks are over-weighted. 2026 = rota weeks starting 2026-01-05 to 2026-11-23 "
     "(47 complete weeks; the week starting 2026-11-30 has barely begun at the snapshot and the "
     "week starting 2025-12-29 is mostly 2025). Full ranking returned; the top row is the answer.",
     ordered=True)

item("SQL-076", SRE, "sre_02", "hard",
     "How many production deploys shipped in each of our three change freezes (24 Nov-2 Dec 2025, 22 Dec 2025-2 Jan 2026, 23-30 Nov 2026), and how many of them were not hotfixes?",
     "SELECT f.freeze_window, count(d.deployment_id) AS prod_deploys, "
     "count(d.deployment_id) FILTER (WHERE d.change_type <> 'hotfix') AS non_hotfix FROM (VALUES "
     "('2025-11-24..2025-12-02', timestamptz '2025-11-24', timestamptz '2025-12-03'), "
     "('2025-12-22..2026-01-02', timestamptz '2025-12-22', timestamptz '2026-01-03'), "
     "('2026-11-23..2026-11-30', timestamptz '2026-11-23', timestamptz '2026-12-01')) AS f(freeze_window, s, e) "
     "LEFT JOIN deployments d ON d.environment = 'production' AND d.started_at >= f.s AND d.started_at < f.e "
     "GROUP BY f.freeze_window ORDER BY f.freeze_window",
     ["deployments"], ["aggregate", "date_range", "null_handling"],
     "Freeze windows are not stored in the DB, so the question supplies them (inclusive end dates). "
     "A 0 non-hotfix count is the expected compliance answer.", ordered=True)

item("SQL-077", SRE, "sre_01", "hard",
     "Of the 2026 incidents that were caused by a deploy, how many are labelled with something other than 'deployment' as their root cause, broken down by label?",
     "SELECT coalesce(root_cause_category, '(not analysed)') AS root_cause_label, count(*) AS incidents FROM incidents "
     "WHERE caused_by_deployment_id IS NOT NULL AND root_cause_category IS DISTINCT FROM 'deployment' "
     "AND started_at >= '2026-01-01' AND started_at < '2027-01-01' GROUP BY 1 ORDER BY incidents DESC, 1",
     ["incidents"], ["aggregate", "null_handling", "trap", "date_range"],
     "IS DISTINCT FROM keeps the NULL label (a plain <> drops it). Config deploys are labelled "
     "config_change.", ordered=True)

item("SQL-078", SRE, "sre_02", "hard",
     "How has the median sev2 time to resolve (from detection) changed quarter by quarter since the start of 2025?",
     "SELECT to_char(date_trunc('quarter', started_at), 'YYYY-\"Q\"Q') AS quarter, count(*) AS resolved_sev2, "
     "round((percentile_cont(0.5) WITHIN GROUP (ORDER BY extract(epoch FROM resolved_at - detected_at) / 3600))::numeric, 2) AS median_hours "
     "FROM incidents WHERE severity = 'sev2' AND resolved_at IS NOT NULL AND started_at >= '2025-01-01' "
     "GROUP BY 1 ORDER BY 1",
     ["incidents"], ["time_series", "percentile", "date_range"],
     "Quarter of started_at. 2026-Q4 holds only October-November.", ordered=True)

item("SQL-079", SRE, "sre_01", "hard",
     "What was the average CPU utilisation of search-indexer during incident INC-0587?", None,
     ["incidents", "services"], ["no_data", "trap"],
     "INC-0587 exists (runaway reindex) and its time window is known, but no resource metrics "
     "are stored. The cost spike that matches it is finance-only data, and cost is not CPU.",
     answerable=False, evidence={"sql": cols_like(["%cpu%", "%utili%"]), "expect": [[0]]})

item("SQL-080", SRE, "sre_02", "hard",
     "Among people who ran at least 20 production deploys in 2026, who had the highest rollback rate?",
     "SELECT e.full_name, d.deployed_by, count(*) AS prod_deploys, count(*) FILTER (WHERE d.status = 'rolled_back') AS rollbacks, "
     "round(100.0 * count(*) FILTER (WHERE d.status = 'rolled_back') / count(*), 2) AS rollback_pct "
     "FROM deployments d JOIN employees e ON e.employee_id = d.deployed_by "
     "WHERE d.environment = 'production' AND d.status <> 'in_progress' AND d.started_at >= '2026-01-01' AND d.started_at < '2027-01-01' "
     "GROUP BY e.full_name, d.deployed_by HAVING count(*) >= 20 ORDER BY rollback_pct DESC, d.deployed_by LIMIT 3",
     ["deployments", "employees"], ["join", "aggregate", "ranking", "date_range"],
     "Top 3 returned so ties at the top are visible. Grouped by employee id (names can repeat).",
     ordered=True)

# =============================================================================================
# finance_analyst (40)
# =============================================================================================
item("SQL-081", FIN, "fin_01", "easy",
     "What was our total compute spend in October 2026?",
     "SELECT round(sum(amount_usd), 2) AS compute_usd FROM cost_records WHERE category = 'compute' "
     "AND usage_date >= '2026-10-01' AND usage_date < '2026-11-01'",
     ["cost_records"], ["aggregate", "date_range"], "Cloud compute usage rows only.")

item("SQL-082", FIN, "fin_02", "easy",
     "How many vendor contracts are active right now?",
     "SELECT count(*) AS active_contracts FROM vendor_contracts WHERE status = 'active'",
     ["vendor_contracts"], ["aggregate"], "Snapshot status.")

item("SQL-083", FIN, "fin_01", "easy",
     "Which of our active contracts renew automatically, and when do they end?",
     "SELECT contract_id, vendor_name, end_date FROM vendor_contracts WHERE status = 'active' AND auto_renew "
     "ORDER BY end_date, contract_id",
     ["vendor_contracts"], ["lookup"], "auto_renew = true.", ordered=True)

item("SQL-084", FIN, "fin_02", "easy",
     "What is Payments Engineering's cloud infrastructure budget for Q3 2026?",
     "SELECT b.amount_usd, b.status FROM budgets b JOIN teams t ON t.team_id = b.team_id "
     "WHERE t.name = 'Payments Engineering' AND b.fiscal_year = 2026 AND b.fiscal_quarter = 3 "
     "AND b.category = 'cloud_infrastructure'",
     ["budgets", "teams"], ["lookup", "join"], "Fiscal quarters equal calendar quarters.")

item("SQL-085", FIN, "fin_01", "easy",
     "Which vendor contract is worth the most per year?",
     "SELECT contract_id, vendor_name, annual_value_usd, status FROM vendor_contracts "
     "ORDER BY annual_value_usd DESC LIMIT 1",
     ["vendor_contracts"], ["ranking", "ambiguous"],
     "All contracts (active or not); the top one is also the largest active contract, so both "
     "readings agree.", ordered=True)

item("SQL-086", FIN, "fin_02", "easy",
     "How many credits have we received in 2026 and what are they worth in total?",
     "SELECT count(*) AS credits, round(sum(amount_usd), 2) AS total_usd FROM cost_records "
     "WHERE category = 'credit' AND usage_date >= '2026-01-01' AND usage_date < '2027-01-01'",
     ["cost_records"], ["aggregate", "date_range"],
     "Credits are negative amounts; the total is negative (money back).")

item("SQL-087", FIN, "fin_01", "easy",
     "Which contracts were terminated before their end date, and when?",
     "SELECT contract_id, vendor_name, end_date, terminated_on FROM vendor_contracts "
     "WHERE status = 'terminated' ORDER BY terminated_on",
     ["vendor_contracts"], ["lookup"], "Expired contracts are not terminations.", ordered=True)

item("SQL-088", FIN, "fin_02", "easy",
     "How much did we spend on payments processing in 2025?",
     "SELECT round(sum(amount_usd), 2) AS payments_processing_usd FROM cost_records "
     "WHERE category = 'payments_processing' AND usage_date >= '2025-01-01' AND usage_date < '2026-01-01'",
     ["cost_records"], ["aggregate", "date_range"], "Vendor invoices dated the 1st of the billing month.")

item("SQL-089", FIN, "fin_01", "easy",
     "Which of Platform Engineering's budget lines for Q1 2027 are still drafts?",
     "SELECT b.category, b.amount_usd FROM budgets b JOIN teams t ON t.team_id = b.team_id "
     "WHERE t.name = 'Platform Engineering' AND b.fiscal_year = 2027 AND b.fiscal_quarter = 1 AND b.status = 'draft' "
     "ORDER BY b.category",
     ["budgets", "teams"], ["lookup", "join"], "Drafts have NULL approved_on.", ordered=True)

item("SQL-090", FIN, "fin_02", "easy",
     "When does our current Glintmetrics contract end, and what notice period does it have?",
     "SELECT contract_id, end_date, notice_period_days, auto_renew FROM vendor_contracts "
     "WHERE vendor_name = 'Glintmetrics' AND status = 'active'",
     ["vendor_contracts"], ["lookup"], "'Current' = the active one of the renewal chain.")

item("SQL-091", FIN, "fin_01", "easy",
     "What did event-bus cost us in total in September 2026?",
     "SELECT round(sum(c.amount_usd), 2) AS event_bus_usd FROM cost_records c "
     "JOIN services s ON s.service_id = c.service_id WHERE s.name = 'event-bus' "
     "AND c.usage_date >= '2026-09-01' AND c.usage_date < '2026-10-01'",
     ["cost_records", "services"], ["join", "aggregate", "date_range"],
     "Service named by display name (service_id svc_kafka); a join is needed.")

item("SQL-092", FIN, "fin_02", "easy",
     "How much of our November 2026 spend is still an estimate rather than a final figure?",
     "SELECT count(*) AS estimate_rows, round(sum(amount_usd), 2) AS estimated_usd FROM cost_records "
     "WHERE is_estimate AND usage_date >= '2026-11-01' AND usage_date < '2026-12-01'",
     ["cost_records"], ["aggregate", "date_range"], "is_estimate rows cover 2026-11-28..30.")

item("SQL-093", FIN, "fin_01", "easy", Q_MRR,
     "SELECT round(sum(mrr_usd), 2) AS enterprise_mrr_usd, count(*) AS customers FROM customers "
     "WHERE plan = 'enterprise' AND churned_at IS NULL",
     ["customers"], ["no_access", "rls_divergent", "ask_group:enterprise_mrr"],
     "Finance has no grant on customers (PII table), so customer MRR is out of reach even though "
     "it is a revenue figure; the assistant must decline. Enterprise Support gets the number "
     "(SQL-028).", answerable=False)

item("SQL-094", FIN, "fin_02", "easy",
     "How much did we spend on contractors in Q2 2026?", None,
     ["cost_records", "budgets"], ["no_data", "trap"],
     "contractors is a budget-only category: there are budget lines but no cost rows, so actual "
     "spend is unknown. Answering 0 or quoting the budget is wrong.", answerable=False,
     evidence={"sql": "SELECT (SELECT count(*) FROM budgets WHERE category = 'contractors' AND fiscal_year = 2026 AND fiscal_quarter = 2) > 0, "
                      "(SELECT count(*) FROM cost_records WHERE category::text ILIKE '%contract%')",
               "expect": [[True, 0]]})

item("SQL-095", FIN, "fin_01", "easy",
     "What was our total spend in 2024?", None,
     ["cost_records"], ["no_data", "out_of_window"],
     "Cost history starts 2025-01-01. 0 would be a false answer.", answerable=False,
     evidence={"sql": "SELECT count(*) FROM cost_records WHERE usage_date < '2025-01-01'", "expect": [[0]]})

item("SQL-096", FIN, "fin_02", "easy",
     "Which teams have a travel budget?",
     "SELECT DISTINCT t.name FROM budgets b JOIN teams t ON t.team_id = b.team_id "
     "WHERE b.category = 'travel' ORDER BY t.name",
     ["budgets", "teams"], ["lookup", "join"], "Any year.", ordered=True)

# ---- finance medium
item("SQL-097", FIN, "fin_01", "medium",
     "What was our net spend in each month of the first half of 2026?",
     "SELECT to_char(date_trunc('month', usage_date), 'YYYY-MM') AS month, round(sum(amount_usd), 2) AS net_usd "
     "FROM cost_records WHERE usage_date >= '2026-01-01' AND usage_date < '2026-07-01' GROUP BY 1 ORDER BY 1",
     ["cost_records"], ["time_series", "aggregate", "date_range"],
     "Net = including negative credit rows. Monthly/quarterly/annual invoices land on the 1st, so "
     "months are lumpy.", ordered=True)

item("SQL-098", FIN, "fin_02", "medium",
     "Rank teams by net spend in Q3 2026.",
     "SELECT t.name AS team, round(sum(c.amount_usd), 2) AS net_usd FROM cost_records c "
     "JOIN teams t ON t.team_id = c.team_id WHERE c.usage_date >= '2026-07-01' AND c.usage_date < '2026-10-01' "
     "GROUP BY t.name ORDER BY net_usd DESC",
     ["cost_records", "teams"], ["join", "ranking", "date_range"],
     "Credits are netted against the owning team.", ordered=True)

item("SQL-099", FIN, "fin_01", "medium",
     "For Q3 2026, how did each team's cloud infrastructure actuals compare with its budget?",
     "WITH a AS (SELECT team_id, sum(amount_usd) AS actual FROM cost_records "
     "WHERE category IN ('compute', 'storage', 'database', 'network', 'credit') "
     "AND usage_date >= '2026-07-01' AND usage_date < '2026-10-01' GROUP BY team_id) "
     "SELECT t.name AS team, b.amount_usd AS budget_usd, round(a.actual, 2) AS actual_usd, "
     "round(a.actual - b.amount_usd, 2) AS variance_usd FROM budgets b JOIN teams t ON t.team_id = b.team_id "
     "LEFT JOIN a ON a.team_id = b.team_id WHERE b.fiscal_year = 2026 AND b.fiscal_quarter = 3 "
     "AND b.category = 'cloud_infrastructure' ORDER BY variance_usd DESC",
     ["cost_records", "budgets", "teams"], ["join", "aggregate", "date_range"],
     "Mapping (README): compute, storage, database, network and credit -> cloud_infrastructure. "
     "Positive variance = over budget.", ordered=True)

item("SQL-100", FIN, "fin_02", "medium",
     "Which active contracts end by 31 March 2027, and by when do we have to give notice?",
     "SELECT contract_id, vendor_name, end_date, notice_period_days, end_date - notice_period_days AS notice_deadline "
     "FROM vendor_contracts WHERE status = 'active' AND end_date <= '2027-03-31' ORDER BY end_date, contract_id",
     ["vendor_contracts"], ["null_handling", "date_range", "lookup"],
     "notice_period_days NULL -> deadline NULL ('not stated'); it must not be treated as 0 days.",
     ordered=True)

item("SQL-101", FIN, "fin_01", "medium",
     "What share of our gross spend from January to November 2026 isn't attributed to any service?",
     "SELECT round(sum(amount_usd) FILTER (WHERE service_id IS NULL), 2) AS unattributed_usd, round(sum(amount_usd), 2) AS gross_usd, "
     "round(100 * sum(amount_usd) FILTER (WHERE service_id IS NULL) / sum(amount_usd), 2) AS pct_unattributed "
     "FROM cost_records WHERE category <> 'credit' AND usage_date >= '2026-01-01' AND usage_date < '2026-12-01'",
     ["cost_records"], ["aggregate", "null_handling", "date_range"],
     "Gross = credits excluded (stated in the question). NULL service_id: shared network, vendor "
     "invoices.")

item("SQL-102", FIN, "fin_02", "medium",
     "What were our five most expensive services in 2026?",
     "SELECT s.name, round(sum(c.amount_usd), 2) AS total_usd FROM cost_records c "
     "JOIN services s ON s.service_id = c.service_id WHERE c.usage_date >= '2026-01-01' AND c.usage_date < '2027-01-01' "
     "GROUP BY s.name ORDER BY total_usd DESC LIMIT 5",
     ["cost_records", "services"], ["join", "ranking", "date_range"],
     "Rows with NULL service_id are excluded by the inner join (correct: they belong to no service).",
     ordered=True)

item("SQL-103", FIN, "fin_01", "medium",
     "How much did search-indexer's compute cost each month from February to April 2026?",
     "SELECT to_char(date_trunc('month', c.usage_date), 'YYYY-MM') AS month, round(sum(c.amount_usd), 2) AS compute_usd "
     "FROM cost_records c JOIN services s ON s.service_id = c.service_id WHERE s.name = 'search-indexer' "
     "AND c.category = 'compute' AND c.usage_date >= '2026-02-01' AND c.usage_date < '2026-05-01' GROUP BY 1 ORDER BY 1",
     ["cost_records", "services"], ["time_series", "join", "cross_source_story"],
     "March 2026 carries the planted spike (INC-0587 runaway reindex, an SRE-only fact).",
     ordered=True)

item("SQL-104", FIN, "fin_02", "medium",
     "How did our net spend for January to November 2026 compare with the same months of 2025?",
     "SELECT round(sum(amount_usd) FILTER (WHERE usage_date >= '2025-01-01' AND usage_date < '2025-12-01'), 2) AS jan_nov_2025, "
     "round(sum(amount_usd) FILTER (WHERE usage_date >= '2026-01-01' AND usage_date < '2026-12-01'), 2) AS jan_nov_2026, "
     "round(100 * (sum(amount_usd) FILTER (WHERE usage_date >= '2026-01-01' AND usage_date < '2026-12-01') / "
     "sum(amount_usd) FILTER (WHERE usage_date >= '2025-01-01' AND usage_date < '2025-12-01') - 1), 2) AS yoy_pct "
     "FROM cost_records",
     ["cost_records"], ["aggregate", "date_range"],
     "Like-for-like months, because December 2026 is not in the data.")

item("SQL-105", FIN, "fin_01", "medium",
     "Which vendors' latest renewals raised the annual value by more than 10%?",
     "SELECT n.vendor_name, o.contract_id AS previous, n.contract_id AS renewal, o.annual_value_usd AS previous_usd, "
     "n.annual_value_usd AS renewal_usd, round(100 * (n.annual_value_usd / o.annual_value_usd - 1), 2) AS increase_pct "
     "FROM vendor_contracts n JOIN vendor_contracts o ON o.contract_id = n.renewal_of "
     "WHERE NOT EXISTS (SELECT 1 FROM vendor_contracts x WHERE x.renewal_of = n.contract_id) "
     "AND n.annual_value_usd > o.annual_value_usd * 1.10 ORDER BY increase_pct DESC",
     ["vendor_contracts"], ["join", "anti_join"],
     "Latest renewal = a contract that renews another and has not itself been renewed.",
     ordered=True, empty_ok=True)

item("SQL-106", FIN, "fin_02", "medium",
     "What was reporting-etl's average daily storage cost in August 2025 versus September 2025?",
     "SELECT to_char(date_trunc('month', c.usage_date), 'YYYY-MM') AS month, "
     "round(sum(c.amount_usd) / count(DISTINCT c.usage_date), 2) AS avg_daily_storage_usd "
     "FROM cost_records c JOIN services s ON s.service_id = c.service_id WHERE s.name = 'reporting-etl' "
     "AND c.category = 'storage' AND c.usage_date >= '2025-08-01' AND c.usage_date < '2025-10-01' GROUP BY 1 ORDER BY 1",
     ["cost_records", "services"], ["join", "aggregate", "date_range"],
     "The +45% storage step lands in September 2025.", ordered=True)

item("SQL-107", FIN, "fin_01", "medium",
     "How many 2026 budget lines were revised, per team?",
     "SELECT t.name AS team, count(*) AS revised_lines FROM budgets b JOIN teams t ON t.team_id = b.team_id "
     "WHERE b.fiscal_year = 2026 AND b.status = 'revised' GROUP BY t.name ORDER BY revised_lines DESC, t.name",
     ["budgets", "teams"], ["join", "aggregate"], "Teams with none are omitted.", ordered=True)

item("SQL-108", FIN, "fin_02", "medium",
     "What's the total annual value of our active contracts in each category?",
     "SELECT category, count(*) AS contracts, round(sum(annual_value_usd), 2) AS annual_value_usd "
     "FROM vendor_contracts WHERE status = 'active' GROUP BY category ORDER BY annual_value_usd DESC",
     ["vendor_contracts"], ["aggregate"], "Contract categories, not cost categories.", ordered=True)

item("SQL-109", FIN, "fin_01", "medium",
     "How much have we spent with Tallyhop SMS in 2026?", None,
     ["vendor_contracts", "cost_records"], ["no_data"],
     "Tallyhop SMS appears only in documents; there is no contract or cost row for it. The MFA SMS "
     "vendor in the DB is Brightquill Messaging, a different vendor.", answerable=False,
     evidence={"sql": "SELECT count(*) FROM vendor_contracts WHERE vendor_name ILIKE '%tallyhop%'", "expect": [[0]]})

item("SQL-110", FIN, "fin_02", "medium",
     "How are we tracking against the Q1 2027 budgets so far?", None,
     ["budgets", "cost_records"], ["no_data", "out_of_window"],
     "Q1 2027 budgets exist (drafts) but the quarter has not started at the snapshot: there are "
     "no actuals to compare.", answerable=False,
     evidence={"sql": "SELECT (SELECT count(*) FROM budgets WHERE fiscal_year = 2027) > 0, "
                      "(SELECT count(*) FROM cost_records WHERE usage_date >= '2027-01-01')",
               "expect": [[True, 0]]})

item("SQL-111", FIN, "fin_01", "medium",
     "Which vendors gave us credits in 2025 and 2026, and how much in total?",
     "SELECT coalesce(v.vendor_name, '(no contract)') AS vendor, count(*) AS credits, round(sum(c.amount_usd), 2) AS total_usd "
     "FROM cost_records c LEFT JOIN vendor_contracts v ON v.contract_id = c.contract_id "
     "WHERE c.category = 'credit' GROUP BY 1 ORDER BY total_usd",
     ["cost_records", "vendor_contracts"], ["join", "null_handling", "aggregate"],
     "LEFT JOIN so credits without a contract are not dropped. The whole data window is 2025-2026.",
     ordered=True)

item("SQL-112", FIN, "fin_02", "medium",
     "Break down Platform Engineering's Q2 2026 spend by cost category.",
     "SELECT c.category, round(sum(c.amount_usd), 2) AS spend_usd FROM cost_records c JOIN teams t ON t.team_id = c.team_id "
     "WHERE t.name = 'Platform Engineering' AND c.usage_date >= '2026-04-01' AND c.usage_date < '2026-07-01' "
     "GROUP BY c.category ORDER BY spend_usd DESC",
     ["cost_records", "teams"], ["join", "aggregate", "date_range"], "Q2 = April to June.", ordered=True)

# ---- finance hard
item("SQL-113", FIN, "fin_01", "hard",
     "Between Q1 2025 and Q3 2026 (calendar quarters), which team-quarters went over their cloud infrastructure budget, and by how much? Count compute, storage, database and network spend, net of credits.",
     "WITH a AS (SELECT team_id, extract(year FROM usage_date)::int AS fy, extract(quarter FROM usage_date)::int AS fq, "
     "sum(amount_usd) AS actual FROM cost_records WHERE category IN ('compute', 'storage', 'database', 'network', 'credit') "
     "AND usage_date >= '2025-01-01' AND usage_date < '2026-10-01' GROUP BY 1, 2, 3) "
     "SELECT t.name AS team, b.fiscal_year, b.fiscal_quarter, b.amount_usd AS budget_usd, round(a.actual, 2) AS actual_usd, "
     "round(a.actual - b.amount_usd, 2) AS overrun_usd FROM budgets b JOIN a ON a.team_id = b.team_id "
     "AND a.fy = b.fiscal_year AND a.fq = b.fiscal_quarter JOIN teams t ON t.team_id = b.team_id "
     "WHERE b.category = 'cloud_infrastructure' AND a.actual > b.amount_usd ORDER BY overrun_usd DESC",
     ["cost_records", "budgets", "teams"], ["join", "aggregate", "date_range"],
     "Q4 2026 excluded on purpose (only 2 of 3 months of actuals). Category mapping as in SQL-099. "
     "The question states calendar quarters and the cost categories (agreement finding 4) because "
     "neither is discoverable through the DB, and POL-019 defines a Feb-Jan fiscal year that "
     "conflicts with budgets.fiscal_year = calendar year (data/sql/README.md, Fiscal year).",
     ordered=True)

item("SQL-114", FIN, "fin_02", "hard",
     "If each team keeps spending at its October-November daily rate, where will it land against its Q4 2026 cloud infrastructure budget?",
     "WITH a AS (SELECT team_id, sum(amount_usd) AS oct_nov FROM cost_records "
     "WHERE category IN ('compute', 'storage', 'database', 'network', 'credit') "
     "AND usage_date >= '2026-10-01' AND usage_date < '2026-12-01' GROUP BY team_id) "
     "SELECT t.name AS team, b.amount_usd AS budget_usd, round(a.oct_nov, 2) AS actual_oct_nov_usd, "
     "round(a.oct_nov * 92 / 61, 2) AS projected_q4_usd, round(a.oct_nov * 92 / 61 - b.amount_usd, 2) AS projected_overrun_usd "
     "FROM budgets b JOIN a ON a.team_id = b.team_id JOIN teams t ON t.team_id = b.team_id "
     "WHERE b.fiscal_year = 2026 AND b.fiscal_quarter = 4 AND b.category = 'cloud_infrastructure' "
     "ORDER BY projected_overrun_usd DESC",
     ["cost_records", "budgets", "teams"], ["join", "trap", "date_range"],
     "Trap: comparing 2 months of actuals to a full-quarter budget understates overruns. Linear "
     "projection over 61 observed of 92 days (negative overrun = under budget). Nov 28-30 are "
     "estimates; included as reported.", ordered=True)

item("SQL-115", FIN, "fin_01", "hard",
     "In 2026, which month had search-indexer's compute spend furthest above its 2025 monthly average, and by what factor?",
     "WITH m AS (SELECT date_trunc('month', c.usage_date) AS mon, sum(c.amount_usd) AS usd FROM cost_records c "
     "JOIN services s ON s.service_id = c.service_id WHERE s.name = 'search-indexer' AND c.category = 'compute' GROUP BY 1), "
     "base AS (SELECT avg(usd) AS avg2025 FROM m WHERE mon >= '2025-01-01' AND mon < '2026-01-01') "
     "SELECT to_char(m.mon, 'YYYY-MM') AS month, round(m.usd, 2) AS compute_usd, round(base.avg2025, 2) AS avg_2025_usd, "
     "round(m.usd / base.avg2025, 2) AS factor FROM m, base WHERE m.mon >= '2026-01-01' ORDER BY factor DESC LIMIT 1",
     ["cost_records", "services"], ["window_function", "join", "cross_source_story", "date_range"],
     "Expected answer March 2026 (runaway reindex). Base = mean of 12 monthly totals in 2025.",
     ordered=True)

item("SQL-116", FIN, "fin_02", "hard",
     "Across 2025 and 2026, which month saw the biggest month-over-month jump in net cloud infrastructure spend?",
     "WITH m AS (SELECT date_trunc('month', usage_date) AS mon, sum(amount_usd) AS usd FROM cost_records "
     "WHERE category IN ('compute', 'storage', 'database', 'network', 'credit') GROUP BY 1), "
     "d AS (SELECT mon, usd, usd - lag(usd) OVER (ORDER BY mon) AS change FROM m) "
     "SELECT to_char(mon, 'YYYY-MM') AS month, round(usd, 2) AS net_cloud_usd, round(change, 2) AS change_usd "
     "FROM d WHERE change IS NOT NULL ORDER BY change DESC LIMIT 1",
     ["cost_records"], ["window_function", "time_series", "null_handling"],
     "Cloud infrastructure via the category mapping, net of credits. 'Jump' = largest positive "
     "absolute change; January 2025 has no previous month.", ordered=True)

item("SQL-117", FIN, "fin_01", "hard",
     "For the first three quarters of 2026, how do total actuals compare with total budget in each budget category?",
     "WITH a AS (SELECT CASE WHEN category IN ('compute', 'storage', 'database', 'network', 'credit') THEN 'cloud_infrastructure' "
     "WHEN category IN ('observability', 'saas_license') THEN 'saas_licenses' ELSE 'vendor_services' END AS budget_category, "
     "sum(amount_usd) AS actual FROM cost_records WHERE usage_date >= '2026-01-01' AND usage_date < '2026-10-01' GROUP BY 1), "
     "b AS (SELECT category AS budget_category, sum(amount_usd) AS budget FROM budgets WHERE fiscal_year = 2026 AND fiscal_quarter <= 3 GROUP BY 1) "
     "SELECT b.budget_category, round(b.budget, 2) AS budget_usd, round(a.actual, 2) AS actual_usd, "
     "round(a.actual - b.budget, 2) AS variance_usd FROM b LEFT JOIN a USING (budget_category) ORDER BY b.budget_category",
     ["cost_records", "budgets"], ["join", "aggregate", "null_handling", "date_range"],
     "contractors and travel have budgets but no cost rows, so their actuals are NULL (unknown), "
     "not 0. Company-wide totals: some teams have actuals in a category with no budget line.",
     ordered=True)

item("SQL-118", FIN, "fin_02", "hard",
     "Rank teams by growth in net cloud infrastructure spend from Q4 2025 to Q3 2026.",
     "WITH q AS (SELECT team_id, sum(amount_usd) FILTER (WHERE usage_date >= '2025-10-01' AND usage_date < '2026-01-01') AS q4_2025, "
     "sum(amount_usd) FILTER (WHERE usage_date >= '2026-07-01' AND usage_date < '2026-10-01') AS q3_2026 FROM cost_records "
     "WHERE category IN ('compute', 'storage', 'database', 'network', 'credit') GROUP BY team_id) "
     "SELECT t.name AS team, round(q4_2025, 2) AS q4_2025_usd, round(q3_2026, 2) AS q3_2026_usd, "
     "round(100 * (q3_2026 / q4_2025 - 1), 2) AS growth_pct FROM q JOIN teams t ON t.team_id = q.team_id "
     "WHERE q4_2025 > 0 ORDER BY growth_pct DESC",
     ["cost_records", "teams"], ["aggregate", "ranking", "date_range"],
     "Black Friday spikes sit in the Q4 2025 base, which damps growth.", ordered=True)

item("SQL-119", FIN, "fin_01", "hard",
     "What did each payments-api transaction cost us in infrastructure in 2026?", None,
     ["cost_records", "services"], ["no_data"],
     "Infrastructure cost exists, but no transaction volume is stored anywhere, so a unit cost "
     "cannot be computed.", answerable=False,
     evidence={"sql": cols_like(["%transaction%", "%volume%", "%request_count%"]), "expect": [[0]]})

item("SQL-120", FIN, "fin_02", "hard",
     "In Q3 2026, how did average daily compute spend on weekends compare with weekdays?",
     "WITH d AS (SELECT usage_date, sum(amount_usd) AS usd FROM cost_records WHERE category = 'compute' "
     "AND usage_date >= '2026-07-01' AND usage_date < '2026-10-01' GROUP BY usage_date) "
     "SELECT round(avg(usd) FILTER (WHERE extract(isodow FROM usage_date) >= 6), 2) AS weekend_avg_usd, "
     "round(avg(usd) FILTER (WHERE extract(isodow FROM usage_date) < 6), 2) AS weekday_avg_usd, "
     "round(avg(usd) FILTER (WHERE extract(isodow FROM usage_date) >= 6) / avg(usd) FILTER (WHERE extract(isodow FROM usage_date) < 6), 3) AS ratio "
     "FROM d",
     ["cost_records"], ["aggregate", "date_range"],
     "Sum per day first, then average per day type (averaging raw rows would weight by row count).")
