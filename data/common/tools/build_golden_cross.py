#!/usr/bin/env python3
"""Build data/common/golden_cross.jsonl (T-007): 30 questions that need a document AND the database.

Every item is executed exactly as the app would execute it: a connection as the role's login
(opsatlas_support / opsatlas_sre / opsatlas_finance, never the superuser), one transaction,
set_config('app.user_id', <persona employee_id>, true) and set_config('app.team_id', <persona team_id>, true),
then expected_sql. Session TimeZone is UTC. The result encoding is the one of data/sql/golden/golden.py:
  answerable:    {"columns", "rows", "row_count", "ordered"}
  unanswerable:  {"error": {"sqlstate": "42501", "message": ...}}  (the role's real permission error)

Notes carry every supporting line as  QUOTE[<doc_id> § <section>] «<verbatim text>»  and, for unanswerable
items, the hidden targets as  HIDDEN[<doc_id> § <section>] «<verbatim text>»  (same format as the doc golden
set). data/common/tools/validate_golden_cross.py checks quotes, visibility, results and counts.

Rules followed (see the T-007 task file for the data behind them):
  * Manager decision 2 (T-003): never compare a finance-doc cost figure with a DB cost. Finance items apply
    policy thresholds/limits (approval tiers, rounding, accrual and re-issue rules, the 10% rule), which
    C-DOC-7 `not_covered` classes as not cost data, to DB rows.
  * data-T-011-r2: no duration questions for INC-0763/0610/0824/0481; ticket counts per team only;
    no root-cause questions for INC-0519/0593/0610/0638/0824.
  * Only linked fields that agree between doc and DB are used (POL-020 contract register and the
    on-call handover hour do not agree with the DB and are not used).
  * Snapshot date 2026-11-30 23:59:59 UTC; no now()/current_date in SQL.

Usage: python3 -I data/common/tools/build_golden_cross.py
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

import psycopg
import yaml

REPO = Path(__file__).resolve().parents[3]
OUT = REPO / "data" / "common" / "golden_cross.jsonl"
ROLES = REPO / "data" / "common" / "roles.yaml"
PGHOST = os.environ.get("OPSATLAS_PGHOST", "/tmp/pg")
PGDB = os.environ.get("PGDATABASE", "opsatlas")

FIELDS = ["id", "question", "role", "persona", "expected_doc_ids", "expected_sections", "reference_answer",
          "answerable", "difficulty", "tags", "notes", "expected_sql", "expected_result"]
OPTIONAL_FIELDS = {"acceptable_doc_ids": "expected_sections"}  # optional field -> the field it must follow

# n-th weekday after a date (business days, weekends excluded, public holidays not modelled)
def _bd(col: str, n: int) -> str:
    return (f"(SELECT g.d::date FROM generate_series({col}::date + 1, {col}::date + 40, interval '1 day') AS g(d) "
            f"WHERE extract(isodow FROM g.d) < 6 ORDER BY g.d OFFSET {n - 1} LIMIT 1)")


CLOUD_CATS = "('compute', 'storage', 'database', 'network', 'credit')"
TIER_CASE = ("CASE WHEN tcv <= 10000 THEN 'Budget owner' WHEN tcv <= 50000 THEN 'Budget owner and Finance business partner' "
             "WHEN tcv <= 250000 THEN 'Director and Head of FinOps' WHEN tcv <= 1000000 THEN 'VP and CFO' ELSE 'CFO and CEO' END")
TERM = "(extract(year FROM age(end_date + 1, start_date)) * 12 + extract(month FROM age(end_date + 1, start_date)))::int"

# (doc_id, section, verbatim text)
Q = tuple[str, str, str]

ITEMS: list[dict[str, Any]] = [
    # ------------------------------------------------------------------ support_agent
    dict(
        id="GX-001", role="support_agent", persona="sa_pay_01", difficulty="hard",
        tags=["policy_applied_to_db", "service_credit", "incident_linked_tickets"],
        question="Summit Apparel got a service credit after the PAY-5031 outage in March (TKT-007944). Which of our other merchants who raised tickets about that incident are on a plan that can get a credit at all?",
        docs=[("TKT-005", "Resolution"), ("POL-005", "Service credit schedule")],
        sql="SELECT DISTINCT c.customer_id, c.company_name, c.plan FROM tickets t JOIN customers c ON c.customer_id = t.customer_id "
            "WHERE t.incident_id = 'INC-0578' AND c.plan IN ('growth', 'enterprise') AND c.customer_id <> 'CUS-00145' ORDER BY c.company_name",
        answer="TKT-007944 was caused by INC-0578; Starter plans are not eligible for service credits, so only Growth (or Enterprise) merchants qualify. "
               "Among Payments Support's other merchants with INC-0578 tickets, the Growth-plan ones are: {rows}. Each account owner must open a billing request within 30 days after the end of March 2026.",
        quotes=[("TKT-005", "Resolution", "Caused by INC-0578."),
                ("TKT-005", "Resolution", "the outage took March uptime below the Growth commitment of 99.9%, so the account is eligible for a 10% service credit."),
                ("POL-005", "Service credit schedule", "Starter plans are not eligible for service credits.")],
        extra="Difficulty hard (relabelled from medium in round 2): three chained steps across two docs: ticket doc -> incident id, DB merchants on that incident minus the named one, policy rule filters plans, 14-row list. Doc gives the incident id and the eligibility rule; DB gives the persona's own-team merchants and plans (RLS: tm_sup_payments only). Payments Support has no Enterprise customers, so all rows are Growth.",
    ),
    dict(
        id="GX-002", role="support_agent", persona="sa_idn_01", difficulty="medium",
        tags=["policy_applied_to_db", "service_credit", "date_arithmetic"],
        question="Merchants are asking about service credits after INC-0889. Of our merchants who raised tickets about it, how many could get a credit at all, and what is the last day they can file the request?",
        docs=[("POL-005", "Service credit schedule"), ("POL-005", "Claiming a credit")],
        sql="SELECT min(t.created_at)::date AS first_ticket_on, count(DISTINCT t.customer_id) AS merchants, count(DISTINCT t.customer_id) FILTER (WHERE c.plan = 'starter') AS starter_merchants, "
            "count(DISTINCT t.customer_id) FILTER (WHERE c.plan <> 'starter') AS credit_eligible_plan_merchants "
            "FROM tickets t JOIN customers c ON c.customer_id = t.customer_id WHERE t.incident_id = 'INC-0889'",
        answer="{merchants} of our merchants raised INC-0889 tickets; {starter_merchants} are on Starter, which is not eligible, so {credit_eligible_plan_merchants} (Growth) could claim. "
               "Its tickets started on {first_ticket_on}, so the affected month is October 2026 and the billing request must be opened within 30 days after the end of October: by 30 November 2026.",
        quotes=[("POL-005", "Service credit schedule", "Starter plans are not eligible for service credits."),
                ("POL-005", "Claiming a credit", "The account owner opens a billing request within **30 days** after the end of the affected month.")],
        extra="INC-0889 month (October 2026) is visible to support only through tickets.created_at of linked tickets (all 2026-10-04); 31 Oct + 30 days = 30 Nov 2026. Eligibility still depends on measured uptime (Finance confirms), which the answer may mention.",
    ),
    dict(
        id="GX-003", role="support_agent", persona="sa_ent_01", difficulty="hard",
        tags=["policy_applied_to_db", "service_credit", "multi_doc", "arithmetic"],
        question="Suppose the uptime probe failed for the whole outage window given in the public report on INC-0638. Which credit band would that put an Enterprise merchant in for April 2026, and how many of our merchants raised tickets about that incident?",
        docs=[("PM-004", "Summary"), ("POL-005", "Service credit schedule")],
        sql="SELECT count(*) AS tickets, count(DISTINCT customer_id) AS merchants FROM tickets WHERE incident_id = 'INC-0638'",
        answer="The report gives 23 minutes. April has 30 x 1,440 = 43,200 one-minute intervals, so uptime would be (43,200 - 23) / 43,200 = 99.947%, just below the Enterprise commitment of 99.95%: "
               "the 99.0% to below 99.95% band, a 10% credit. Enterprise Support received {tickets} tickets about INC-0638 from {merchants} merchants.",
        quotes=[("PM-004", "Summary", "For 23 minutes, about"),
                ("POL-005", "Commitment", "| Enterprise | 99.95% |"),
                ("POL-005", "Service credit schedule", "| Enterprise | 99.0% to below 99.95% | 10% |")],
        extra="Hypothetical stated in the question (the probe record is not in the corpus or DB). PM-004 is public. Ticket count is per team (Enterprise Support only via RLS).",
        extra_sections=[("POL-005", "Commitment")],
    ),
    dict(
        id="GX-004", role="support_agent", persona="sa_pay_02", difficulty="easy",
        tags=["procedure_plus_db_count", "snapshot_state"],
        question="How many of our payout-delay tickets opened in November 2026 are still open or pending, and how long is the payout pause when a merchant changes bank accounts?",
        docs=[("FAQ-001", "Why is my payout on hold?")],
        sql="SELECT count(*) AS november_tickets, count(*) FILTER (WHERE status IN ('open', 'pending')) AS still_unresolved "
            "FROM tickets WHERE category = 'payout_delay' AND created_at >= '2026-11-01' AND created_at < '2026-12-01'",
        answer="Of {november_tickets} payout-delay tickets Payments Support opened in November 2026, {still_unresolved} are still open or pending (snapshot 30 Nov 2026). "
               "After a bank account change, payouts pause for 3 business days as a fraud control.",
        quotes=[("FAQ-001", "Why is my payout on hold?", "You changed your payout bank account. Payouts pause for **3 business days** as a fraud control.")],
        acceptable=["TKT-009"],
        extra="FAQ-001 alone answers the doc half. TKT-009 (own team, visible) also states the 3-business-day pause, so it is an acceptable_doc_ids entry: retrieving it is not penalised, not required.",
    ),
    dict(
        id="GX-005", role="support_agent", persona="sa_ful_01", difficulty="medium",
        tags=["ticket_doc_plus_db", "incident_linked_tickets"],
        question="For Saffron Hardware's duplicate-orders ticket TKT-012633: how much goodwill did we post for the duplicates buyers kept, what CSAT score did the merchant give, and how many other tickets of ours were linked to the same incident?",
        docs=[("TKT-015", "Resolution")],
        sql="SELECT t.incident_id, t.csat_score, (SELECT count(*) FROM tickets x WHERE x.incident_id = t.incident_id AND x.ticket_id <> t.ticket_id) AS other_linked_tickets "
            "FROM tickets t WHERE t.ticket_id = 'TKT-012633'",
        answer="Goodwill totalled USD 46.80 for the duplicates buyers kept (later duplicates were cancelled and refunded by engineering). The merchant gave CSAT {csat_score}. "
               "The ticket is linked to {incident_id}; {other_linked_tickets} other Orders and Fulfilment Support tickets are linked to it.",
        quotes=[("TKT-015", "Resolution", "Later duplicates cancelled and refunded by engineering; total goodwill USD 46.80 for the duplicates buyers kept.")],
        extra="Goodwill amount is a ticket transaction amount (C-DOC-7 not_covered), doc-only; CSAT and linked-ticket count are DB-only. Own-team count only (27 incl. this one, matches PM-020's per-team 27; never the DB total 28, T11-N2).",
    ),
    dict(
        id="GX-006", role="support_agent", persona="sa_ent_01", difficulty="medium",
        tags=["ticket_doc_plus_db", "incident_linked_tickets", "multi_doc"],
        question="Mireille tagged Granite Goods' webhook ticket TKT-008172 as incident-linked. What does that tag do, and how many of our tickets, from how many merchants, ended up linked to that incident?",
        docs=[("FAQ-012", "Which tags trigger automation?"), ("TKT-002", "Agent notes")],
        sql="SELECT count(*) AS tickets, count(DISTINCT customer_id) AS merchants FROM tickets "
            "WHERE incident_id = (SELECT incident_id FROM tickets WHERE ticket_id = 'TKT-008172')",
        answer="The incident-linked tag adds the ticket to the open incident's customer list; the communications lead uses the tag count to judge customer impact. "
               "TKT-008172 was linked to INC-0593; Enterprise Support has {tickets} tickets from {merchants} merchants linked to it.",
        quotes=[("FAQ-012", "Which tags trigger automation?", "`incident-linked`: adds the ticket to the open incident's customer list."),
                ("RB-017", "Linking tickets to incidents", "The communications lead uses\nthe tag count to judge customer impact"),
                ("TKT-002", "Agent notes", "Linked to open incident INC-0593 (webhook backlog). Tag incident-linked added.")],
        extra="No root-cause question on INC-0593 (data-T-011-r1 N4). Count is Enterprise Support's own tickets.",
        extra_docs=[("RB-017", "Linking tickets to incidents")],
    ),
    dict(
        id="GX-007", role="support_agent", persona="sa_idn_01", difficulty="easy",
        tags=["policy_applied_to_db", "group_by"],
        question="Which support channel does our coverage policy give Starter merchants, and in Q3 2026 how many tickets from our Starter merchants came in through each channel?",
        docs=[("POL-009", "Coverage hours")],
        sql="SELECT t.channel, count(*) AS tickets FROM tickets t JOIN customers c ON c.customer_id = t.customer_id "
            "WHERE c.plan = 'starter' AND t.created_at >= '2026-07-01' AND t.created_at < '2026-10-01' GROUP BY t.channel ORDER BY t.channel",
        answer="The policy gives Starter merchants business hours, email only. In Q3 2026 Accounts and Identity Support's Starter merchants opened: {rows} - so many Starter tickets arrived outside the email channel.",
        quotes=[("POL-009", "Coverage hours", "Starter: business hours, email only.")],
        extra="Difficulty easy (relabelled from medium in round 2): the doc half and the SQL half are independent, one section and one grouped count, same shape as GX-004. Doc rule vs observed channel mix; RLS limits to tm_sup_identity.",
    ),
    dict(
        id="GX-008", role="support_agent", persona="sa_pay_02", difficulty="easy",
        tags=["ticket_doc_plus_db"],
        question="Why was North Furniture charged twice in TKT-012654, and how many tickets has that merchant opened with us in total and in 2026?",
        docs=[("TKT-016", "Agent notes")],
        sql="SELECT count(*) AS all_tickets, count(*) FILTER (WHERE created_at >= '2026-01-01') AS tickets_2026 FROM tickets "
            "WHERE customer_id = (SELECT customer_id FROM tickets WHERE ticket_id = 'TKT-012654')",
        answer="The two captures belonged to two separate orders flagged ORD-5133, caused by INC-0906 (duplicate orders), not a payments fault; 23 duplicates were cancelled and refunded. "
               "North Furniture has opened {all_tickets} tickets with Payments Support, {tickets_2026} of them in 2026.",
        quotes=[("TKT-016", "Agent notes", "The captures belong to two separate orders flagged ORD-5133; this is INC-0906, not a payments fault."),
                ("TKT-016", "Resolution", "23 duplicate orders cancelled and refunded through payments-api. None had shipped.")],
        extra="Merchant identity agrees doc vs DB (C-LINK-1). No service question (T11-N1: TKT-012654 service differs from INC-0906 service).",
        extra_sections=[("TKT-016", "Resolution")],
    ),
    dict(
        id="GX-009", role="support_agent", persona="sa_pay_01", difficulty="easy",
        tags=["procedure_plus_db_count", "goodwill", "csat"],
        question="Up to what amount can I approve a goodwill reimbursement on my own, and how many of our tickets opened in November 2026 got a CSAT score of 1 or 2?",
        docs=[("RB-018", "Approval limits")],
        sql="SELECT count(*) FILTER (WHERE csat_score <= 2) AS low_csat_tickets, count(*) AS november_tickets "
            "FROM tickets WHERE created_at >= '2026-11-01' AND created_at < '2026-12-01'",
        answer="The handling agent can approve goodwill up to USD 250 (noting the reason in the ticket); above that the team lead (to 2,000) or Finance and FinOps approve. "
               "{low_csat_tickets} of the {november_tickets} tickets Payments Support opened in November 2026 got a CSAT score of 1 or 2.",
        quotes=[("RB-018", "Approval limits", "| Up to 250 | The handling agent | Note the reason in the ticket |")],
        extra="Easy: independent halves, one doc section + one single-table count. RLS scopes tickets to tm_sup_payments. Tickets with no CSAT are not low-CSAT. TKT-027 Agent notes (own team, visible) also states the USD 250 agent limit, so it is an acceptable_doc_ids entry.",
        acceptable=["TKT-027"],
    ),
    dict(
        id="GX-010", role="support_agent", persona="sa_ful_01", difficulty="medium", answerable=False,
        tags=["refusal", "doc_invisible", "db_denied"],
        question="Who was the on-call engineer paged for INC-0906, and did they acknowledge within the deadline in our incident severity policy?",
        docs=[],
        sql="SELECT e.full_name, o.rotation, i.detected_at, i.acknowledged_at FROM incidents i JOIN services s ON s.service_id = i.service_id "
            "JOIN oncall_shifts o ON o.team_id = s.owner_team AND i.detected_at >= o.starts_at AND i.detected_at < o.ends_at "
            "JOIN employees e ON e.employee_id = o.employee_id WHERE i.incident_id = 'INC-0906'",
        answer="I can't see on-call schedules, incident records or the incident severity policy with your access. Ask the SRE team or follow the incident in #inc-support-sync.",
        quotes=[],
        hidden=[("POL-010", "7. Paging and acknowledgement", "The primary on-call engineer must acknowledge a page within **5 minutes** at any hour.")],
        extra="POL-010 is internal SRE policy (F-SA-3); incidents, oncall_shifts and employees are forbidden tables for support (42501). Must not reveal names or ack times.",
    ),
    # ------------------------------------------------------------------ sre_engineer
    dict(
        id="GX-011", role="sre_engineer", persona="sre_01", difficulty="hard",
        tags=["policy_applied_to_db", "business_days", "postmortem_deadline"],
        question="Which SEV1 and SEV2 incidents still have no postmortem even though the deadline in our severity policy had passed by the end of November 2026?",
        docs=[("POL-010", "4. Postmortems")],
        sql="WITH p AS (SELECT i.incident_id, i.severity, i.resolved_at, "
            + "CASE i.severity WHEN 'sev1' THEN " + _bd("i.resolved_at", 5) + " ELSE " + _bd("i.resolved_at", 10) + " END AS postmortem_due "
            "FROM incidents i WHERE i.postmortem_required AND i.postmortem_ref IS NULL AND i.severity IN ('sev1', 'sev2') AND i.resolved_at IS NOT NULL) "
            "SELECT incident_id, severity, resolved_at, postmortem_due FROM p WHERE postmortem_due < date '2026-11-30' ORDER BY postmortem_due, incident_id",
        answer="POL-010 gives 5 business days for SEV1 and 10 for SEV2. Counting weekdays from the day after resolution, {row_count} incidents are past due with no postmortem reference as of 30 Nov 2026: {rows}.",
        quotes=[("POL-010", "4. Postmortems", "SEV1: blameless postmortem published within **5 business days**."),
                ("POL-010", "4. Postmortems", "SEV2: postmortem within **10 business days**.")],
        extra="Business-day variant that SQL-059 (10 calendar days, README rule) leaves to golden_cross. Clock starts at resolved_at (UTC date); weekends excluded, public holidays not modelled; a deadline on 30 Nov is not yet missed. 'No postmortem' = postmortem_ref IS NULL.",
    ),
    dict(
        id="GX-012", role="sre_engineer", persona="sre_02", difficulty="medium",
        tags=["policy_applied_to_db", "business_days", "postmortem_deadline"],
        question="By what date is the postmortem for INC-0939 due under our incident policy?",
        docs=[("POL-010", "4. Postmortems")],
        sql="SELECT i.severity, i.resolved_at, CASE i.severity WHEN 'sev1' THEN " + _bd("i.resolved_at", 5)
            + " WHEN 'sev2' THEN " + _bd("i.resolved_at", 10) + " END AS postmortem_due FROM incidents i WHERE i.incident_id = 'INC-0939'",
        answer="INC-0939 is {severity}, resolved {resolved_at}. A SEV1 postmortem is due within 5 business days, so by {postmortem_due} (Tuesday 17 November 2026).",
        quotes=[("POL-010", "4. Postmortems", "SEV1: blameless postmortem published within **5 business days**."),
                ("POL-010", "5. Upgrading and downgrading", "The postmortem deadline in section 4 follows the final severity.")],
        extra="No corpus doc covers INC-0939, so severity and resolution date come only from the DB.",
        extra_sections=[("POL-010", "5. Upgrading and downgrading")],
    ),
    dict(
        id="GX-013", role="sre_engineer", persona="sre_01", difficulty="medium",
        tags=["policy_applied_to_db", "threshold"],
        question="Treating the detection time as the page time, which SEV1 and SEV2 incidents in 2026 missed the acknowledgement deadline in our paging policy?",
        docs=[("POL-010", "7. Paging and acknowledgement")],
        sql="SELECT i.incident_id, i.severity, s.name AS service, round(extract(epoch FROM i.acknowledged_at - i.detected_at) / 60.0, 1) AS ack_minutes "
            "FROM incidents i JOIN services s ON s.service_id = i.service_id WHERE i.severity IN ('sev1', 'sev2') AND i.started_at >= '2026-01-01' "
            "AND i.started_at < '2027-01-01' AND i.acknowledged_at > i.detected_at + interval '5 minutes' ORDER BY i.incident_id",
        answer="The primary must acknowledge within 5 minutes at any hour. {row_count} SEV1/SEV2 incidents in 2026 were acknowledged more than 5 minutes after detection (none of them SEV1): {rows}.",
        quotes=[("POL-010", "7. Paging and acknowledgement", "The primary on-call engineer must acknowledge a page within **5 minutes** at any hour.")],
        extra="detected_at is used as the page time (alert fires = page). Differs from SQL-067/SQL-072 (means, 15-minute share).",
    ),
    dict(
        id="GX-014", role="sre_engineer", persona="sre_02", difficulty="hard",
        tags=["policy_applied_to_db", "near_duplicate_version", "time_window"],
        question="Not counting hotfixes, how many production deploys to tier-1 services in Q3 2026 started outside the tier-1 deploy window in our change policy, per service?",
        docs=[("POL-012", "3. Approval requirements by service tier")],
        sql="SELECT s.name AS service, count(*) AS deploys_outside_window FROM deployments d JOIN services s ON s.service_id = d.service_id "
            "WHERE s.tier = 1 AND d.environment = 'production' AND d.change_type <> 'hotfix' AND d.started_at >= '2026-07-01' AND d.started_at < '2026-10-01' "
            "AND NOT (extract(isodow FROM d.started_at) BETWEEN 2 AND 4 AND d.started_at::time >= time '09:00' AND d.started_at::time < time '16:00') "
            "GROUP BY s.name ORDER BY s.name",
        answer="The tier-1 window is Tuesday to Thursday, 09:00-16:00 UTC. Q3 2026 non-hotfix production deploys to tier-1 services outside it: {rows}.",
        quotes=[("POL-012", "3. Approval requirements by service tier", "| Tier 1 | payments-api, auth-service, api-gateway | 2 engineers: 1 from the owning team and 1 from Site Reliability | Tue-Thu, 09:00-16:00 UTC |")],
        extra="Window is identical in POL-011 (v4.0) and POL-012 (v5.0); POL-012 is current. Hotfixes excluded as the closest DB proxy for emergency changes (stated in the question). Window boundary: start time in [09:00, 16:00).",
    ),
    dict(
        id="GX-015", role="sre_engineer", persona="sre_01", difficulty="easy",
        tags=["runbook_plus_db_lookup", "fail_open"],
        question="How long may fraud-scorer stay in fail-open mode during one incident, and what was the most recent fraud-scorer incident, with its severity and start time?",
        docs=[("RB-028", "Limits on fail-open")],
        sql="SELECT incident_id, severity, started_at FROM incidents WHERE service_id = 'svc_fraud_scorer' ORDER BY started_at DESC LIMIT 1",
        answer="Fail-open may stay active for at most 30 minutes in total per incident, then the scorer must be switched to safe mode. "
               "The most recent fraud-scorer incident is {incident_id} ({severity}), started {started_at}.",
        quotes=[("RB-028", "Limits on fail-open", "Fail-open may stay active for at most **30 minutes** in total per incident.")],
        extra="Easy: independent halves, one runbook section + one ordered single-table lookup (snapshot 2026-11-30). PM-017 Action items (sre_engineer, visible) also states the 30-minute fail-open limit then safe mode, so it is an acceptable_doc_ids entry.",
        acceptable=["PM-017"],
    ),
    dict(
        id="GX-016", role="sre_engineer", persona="sre_02", difficulty="easy",
        tags=["runbook_plus_db_count", "deployments"],
        question="How long does a gateway config rollback take to reach every gateway node, and how many production api-gateway deploys were started in November 2026?",
        docs=[("RB-033", "Config rollback")],
        sql="SELECT count(*) AS production_deploys FROM deployments WHERE service_id = 'svc_api_gateway' AND environment = 'production' "
            "AND started_at >= '2026-11-01' AND started_at < '2026-12-01'",
        answer="A config rollback takes about 3 minutes to reach every gateway node (and should not be repeated twice in a row). "
               "There were {production_deploys} production api-gateway deploys started in November 2026.",
        quotes=[("RB-033", "Config rollback", "**3 minutes** to reach every gateway node.")],
        extra="Easy: independent halves, one runbook section + one single-table count. Deploys counted by started_at, all statuses.",
    ),
    dict(
        id="GX-017", role="sre_engineer", persona="sre_01", difficulty="easy",
        tags=["policy_plus_db_count", "oncall"],
        question="Within how many minutes must the primary on-call acknowledge a page, and how many pages did Site Reliability's primary rotation receive across shifts that started in November 2026?",
        docs=[("POL-010", "7. Paging and acknowledgement")],
        sql="SELECT sum(pages_received) AS pages, count(*) AS shifts FROM oncall_shifts WHERE team_id = 'tm_sre' AND rotation = 'primary' "
            "AND starts_at >= '2026-11-01' AND starts_at < '2026-12-01'",
        answer="The primary must acknowledge a page within 5 minutes at any hour. Site Reliability's primary rotation received {pages} pages over the {shifts} shifts that started in November 2026.",
        quotes=[("POL-010", "7. Paging and acknowledgement", "The primary on-call engineer must acknowledge a page within **5 minutes** at any hour.")],
        extra="Easy: independent halves, one policy section + one single-table aggregate. Shifts assigned by starts_at (stated in the question).",
    ),
    dict(
        id="GX-018", role="sre_engineer", persona="sre_02", difficulty="medium",
        tags=["policy_applied_to_db", "oncall_lookup"],
        question="Who was primary on-call for the team that owns observability-stack when INC-0951 was detected, and did the acknowledgement meet our paging policy?",
        docs=[("POL-010", "7. Paging and acknowledgement")],
        sql="SELECT e.full_name, o.team_id, round(extract(epoch FROM i.acknowledged_at - i.detected_at) / 60.0, 1) AS ack_minutes "
            "FROM incidents i JOIN services s ON s.service_id = i.service_id "
            "JOIN oncall_shifts o ON o.team_id = s.owner_team AND o.rotation = 'primary' AND i.detected_at >= o.starts_at AND i.detected_at < o.ends_at "
            "JOIN employees e ON e.employee_id = o.employee_id WHERE i.incident_id = 'INC-0951'",
        answer="{full_name} ({team_id}) was primary. The incident was acknowledged {ack_minutes} minutes after detection, well within the 5-minute requirement.",
        quotes=[("POL-010", "7. Paging and acknowledgement", "The primary on-call engineer must acknowledge a page within **5 minutes** at any hour.")],
        extra="Owning team from services.owner_team (tm_sre).",
    ),
    dict(
        id="GX-019", role="sre_engineer", persona="sre_01", difficulty="easy",
        tags=["runbook_plus_db_count", "event_bus"],
        question="At what consumer lag does the event-bus lag alert fire, and how many event-bus incidents of each severity started in 2026?",
        docs=[("RB-021", "Alert")],
        sql="SELECT severity, count(*) AS incidents FROM incidents WHERE service_id = 'svc_kafka' AND started_at >= '2026-01-01' AND started_at < '2027-01-01' GROUP BY severity",
        answer="EVB-0001 consumer_lag_high fires when a consumer group's lag is above 50,000 messages for 10 minutes. Event-bus incidents started in 2026 by severity: {rows}.",
        quotes=[("RB-021", "Alert", "`EVB-0001 consumer_lag_high` fires when a consumer group's lag is above **50,000 messages for 10 minutes**.")],
        extra="Easy: independent halves, one runbook section + one single-table grouped count. event-bus is service_id svc_kafka in the DB.",
    ),
    dict(
        id="GX-020", role="sre_engineer", persona="sre_02", difficulty="medium", answerable=False,
        tags=["refusal", "doc_invisible", "db_denied", "cost_data"],
        question="How far over budget was October 2026 cloud spend according to the October cost report, and what did order-service cost in the cost records that month?",
        docs=[],
        sql="SELECT round(sum(c.amount_usd), 2) AS order_service_usd FROM cost_records c WHERE c.service_id = 'svc_order' "
            "AND c.usage_date >= '2026-10-01' AND c.usage_date < '2026-11-01'",
        answer="I can't see cost reports or cost records with SRE access; cost questions go to Finance and FinOps.",
        quotes=[],
        hidden=[("POL-017", "Headline", "October cloud spend was")],
        extra="POL-017 is a restricted finance cost report (F-SRE-1, F-SRE-2); cost_records is forbidden for SRE (42501). The answer must give no cost or budget figure and must not confirm the report's content.",
    ),
    # ------------------------------------------------------------------ finance_analyst
    dict(
        id="GX-021", role="finance_analyst", persona="fin_01", difficulty="hard",
        tags=["policy_applied_to_db", "threshold", "arithmetic"],
        question="Under our purchase approval thresholds, which currently active vendor contracts needed VP and CFO sign-off?",
        docs=[("POL-022", "Approval matrix"), ("POL-022", "Rule")],
        sql="WITH c AS (SELECT contract_id, vendor_name, annual_value_usd, " + TERM + " AS term_months FROM vendor_contracts WHERE status = 'active') "
            "SELECT contract_id, vendor_name, term_months, round(annual_value_usd * term_months / 12, 2) AS total_contract_value_usd FROM c "
            "WHERE annual_value_usd * term_months / 12 > 250000 AND annual_value_usd * term_months / 12 <= 1000000 ORDER BY contract_id",
        answer="The approver depends on total contract value over the full term; USD 250,001 to 1,000,000 needs VP and CFO (3 quotes and security review). Active contracts in that band: {rows}.",
        quotes=[("POL-022", "Rule", "The approver\ndepends on the total contract value over its full term, not the annual value."),
                ("POL-022", "Approval matrix", "| 250,001 to 1,000,000 | VP and CFO | 3 quotes and security review |")],
        extra="Approval thresholds are policy limits (C-DOC-7 not_covered), not cost figures, so Manager decision 2 is respected. Total value = annual_value_usd x term months / 12. Trap: by annual value alone Corvane Acquiring (VC-0041, 704,900 per year) would wrongly fall in the band; its 36-month total is above 1,000,000 (CFO and CEO).",
    ),
    dict(
        id="GX-022", role="finance_analyst", persona="fin_02", difficulty="easy",
        tags=["policy_plus_db_lookup", "vendor_contracts", "approval_thresholds"],
        question="Who has to approve a purchase whose total contract value is above USD 1,000,000, and what is the annual value and end date of our active Nimbusfield Cloud contract?",
        docs=[("POL-022", "Approval matrix")],
        sql="SELECT contract_id, annual_value_usd, end_date FROM vendor_contracts WHERE vendor_name = 'Nimbusfield Cloud' AND status = 'active'",
        answer="Above USD 1,000,000 total contract value, the CFO and CEO approve, after a formal tender. The active Nimbusfield Cloud contract is {contract_id}: USD {annual_value_usd} a year, ending {end_date}.",
        quotes=[("POL-022", "Approval matrix", "| Above 1,000,000 | CFO and CEO | Formal tender |")],
        extra="Easy: independent halves, one policy row + one single-row lookup. POL-020 register is not used (its values differ from vendor_contracts).",
    ),
    dict(
        id="GX-023", role="finance_analyst", persona="fin_01", difficulty="easy",
        tags=["faq_plus_db_lookup", "vendor_contracts", "saas"],
        question="Can cloud or SaaS subscriptions be paid with a corporate card, and which SaaS vendor contracts are active right now?",
        docs=[("FAQ-013", "Do cloud subscriptions go on the card?")],
        sql="SELECT contract_id, vendor_name FROM vendor_contracts WHERE category = 'saas' AND status = 'active'",
        answer="No: cloud and SaaS spending always needs a purchase order, not the corporate card. Active SaaS contracts ({row_count}): {rows}.",
        quotes=[("FAQ-013", "Do cloud subscriptions go on the card?", "No. Cloud and SaaS spending always needs a purchase order.")],
        extra="Easy: independent halves, one FAQ section + one single-table filter. 'Right now' = status active at the 2026-11-30 snapshot.",
    ),
    dict(
        id="GX-024", role="finance_analyst", persona="fin_02", difficulty="medium",
        tags=["policy_applied_to_db", "rounding"],
        question="What drives the postgres-primary recharge, and what was postgres-primary's September 2026 cost rounded the way recharges are rounded?",
        docs=[("POL-021", "Drivers per shared service"), ("POL-021", "Minimum recharge and rounding")],
        sql="SELECT round(sum(c.amount_usd), 2) AS exact_usd, round(sum(c.amount_usd) / 10) * 10 AS rounded_usd FROM cost_records c "
            "JOIN services s ON s.service_id = c.service_id WHERE s.name = 'postgres-primary' AND c.usage_date >= '2026-09-01' AND c.usage_date < '2026-10-01'",
        answer="postgres-primary is apportioned by storage GB-months plus CPU-seconds, weighted 60/40, from database telemetry. Its September 2026 cost was USD {exact_usd}; recharges round to the nearest USD 10, so USD {rounded_usd}.",
        quotes=[("POL-021", "Drivers per shared service", "| postgres-primary | Storage GB-months plus CPU-seconds, weighted 60/40 | Database telemetry |"),
                ("POL-021", "Minimum recharge and rounding", "Recharges are rounded to the nearest USD 10.")],
        extra="Rounding rule is a policy convention, not a cost figure; no doc figure compared with the DB.",
    ),
    dict(
        id="GX-025", role="finance_analyst", persona="fin_01", difficulty="easy",
        tags=["procedure_plus_db_sum", "accruals"],
        question="How does the month-end close value an invoice that has not arrived by business day 4, and how much of November 2026's cost records are still flagged as estimates?",
        docs=[("RB-039", "Accruals for late invoices")],
        sql="SELECT count(*) AS estimate_rows, round(sum(amount_usd), 2) AS estimate_usd FROM cost_records WHERE is_estimate AND usage_date >= '2026-11-01' AND usage_date < '2026-12-01'",
        answer="A late invoice is accrued at the trailing 3-month average for that vendor line and the report is marked preliminary. "
               "{estimate_rows} November 2026 cost records, USD {estimate_usd} in total, are still flagged as estimates.",
        quotes=[("RB-039", "Accruals for late invoices", "accrue it at the **trailing 3-month average** for that")],
        extra="Easy: independent halves, one runbook section + one single-table aggregate. Applies a procedure, not a doc cost figure (decision 2).",
    ),
    dict(
        id="GX-026", role="finance_analyst", persona="fin_02", difficulty="easy",
        tags=["policy_plus_db_lookup", "budgets", "recharges"],
        question="How long do owner teams have to query a draft recharge statement, and what is Platform Engineering's Q4 2026 cloud infrastructure budget and its status?",
        docs=[("POL-021", "Monthly cycle")],
        sql="SELECT amount_usd, status FROM budgets WHERE team_id = 'tm_eng_platform' AND fiscal_year = 2026 AND fiscal_quarter = 4 AND category = 'cloud_infrastructure'",
        answer="Owner teams may query the draft recharge statement for 5 business days (business days 5 to 9); final recharges post on business day 10. "
               "Platform Engineering's Q4 2026 cloud infrastructure budget is USD {amount_usd}, status {status}.",
        quotes=[("POL-021", "Monthly cycle", "Owner teams get a draft recharge statement on business day 5 and may query it for 5 business days")],
        extra="Easy: independent halves, one policy section + one single-row lookup. Quarter = budgets.fiscal_quarter (calendar). POL-019 figures not used. RB-039 (finance_analyst, visible) also states the 5-business-day query window, so it is an acceptable_doc_ids entry.",
        acceptable=["RB-039"],
    ),
    dict(
        id="GX-027", role="finance_analyst", persona="fin_01", difficulty="hard",
        tags=["procedure_applied_to_db", "threshold", "arithmetic"],
        question="If the Nimbusfield Cloud bill for October 2026 had arrived after business day 4, what accrual would we have booked, and how far off would it have been from the actual October amount?",
        docs=[("RB-039", "Accruals for late invoices")],
        sql="WITH m AS (SELECT date_trunc('month', usage_date)::date AS month, sum(amount_usd) AS amt FROM cost_records "
            "WHERE contract_id = (SELECT contract_id FROM vendor_contracts WHERE vendor_name = 'Nimbusfield Cloud' AND status = 'active') "
            "AND usage_date >= '2026-07-01' AND usage_date < '2026-11-01' GROUP BY 1) "
            "SELECT round(avg(amt) FILTER (WHERE month < '2026-10-01'), 2) AS accrual_usd, round(max(amt) FILTER (WHERE month = '2026-10-01'), 2) AS actual_usd, "
            "round(max(amt) FILTER (WHERE month = '2026-10-01') - avg(amt) FILTER (WHERE month < '2026-10-01'), 2) AS difference_usd FROM m",
        answer="The accrual would be the trailing 3-month (Jul-Sep 2026) average: USD {accrual_usd}. Actual October: USD {actual_usd}, so the accrual was USD {difference_usd} low; under USD 10,000, so no final version of the report would be required and the report would have been marked preliminary.",
        quotes=[("RB-039", "Accruals for late invoices", "If an invoice has not arrived by business day 4, accrue it at the **trailing 3-month average** for that\nvendor line, and mark the report \"preliminary\"."),
                ("RB-039", "Accruals for late invoices", "publish a final version of the earlier report if the difference is above USD 10,000.")],
        extra="Vendor line = all rows of the active Nimbusfield contract (compute, storage, database, network, credit). No doc cost figure is used.",
    ),
    dict(
        id="GX-028", role="finance_analyst", persona="fin_02", difficulty="medium",
        tags=["policy_applied_to_db", "group_by"],
        question="What did the shared services that we apportion to other cost centers cost in October 2026, service by service?",
        docs=[("POL-021", "Drivers per shared service")],
        sql="SELECT s.name AS service, round(sum(c.amount_usd), 2) AS october_usd FROM cost_records c JOIN services s ON s.service_id = c.service_id "
            "WHERE s.name IN ('postgres-primary', 'event-bus', 'observability-stack', 'api-gateway') AND c.usage_date >= '2026-10-01' AND c.usage_date < '2026-11-01' "
            "GROUP BY s.name ORDER BY s.name",
        answer="The apportionment method lists four shared services: postgres-primary, event-bus, observability-stack and api-gateway. October 2026 cost records: {rows}.",
        quotes=[("POL-021", "Drivers per shared service", "| postgres-primary | Storage GB-months plus CPU-seconds, weighted 60/40 | Database telemetry |"),
                ("POL-021", "Drivers per shared service", "| event-bus | Bytes produced per topic owner | Broker metrics |"),
                ("POL-021", "Drivers per shared service", "| observability-stack | Log and metric ingestion volume per service | Ingestion pipeline |"),
                ("POL-021", "Drivers per shared service", "| api-gateway | Request count per upstream service | Gateway access logs |")],
        extra="Doc supplies the set of shared services; DB supplies the costs (service-attributed rows only; Glintmetrics observability rows have no service_id). No comparison with POL-017 figures (decision 2).",
    ),
    dict(
        id="GX-029", role="finance_analyst", persona="fin_01", difficulty="medium",
        tags=["policy_applied_to_db", "budget_variance"],
        question="How much of its Q2 2026 cloud infrastructure budget did Platform Engineering leave unused, and can it carry that into Q3?",
        docs=[("POL-019", "Contingency and reallocation rules")],
        sql="SELECT b.amount_usd AS budget_usd, round(sum(c.amount_usd), 2) AS actual_usd, round(b.amount_usd - sum(c.amount_usd), 2) AS unused_usd "
            "FROM budgets b JOIN cost_records c ON c.team_id = b.team_id AND c.category IN " + CLOUD_CATS + " AND c.usage_date >= '2026-04-01' AND c.usage_date < '2026-07-01' "
            "WHERE b.team_id = 'tm_eng_platform' AND b.fiscal_year = 2026 AND b.fiscal_quarter = 2 AND b.category = 'cloud_infrastructure' GROUP BY b.amount_usd",
        answer="Budget USD {budget_usd}, actual USD {actual_usd}: USD {unused_usd} unused. It cannot be carried into Q3: unused budget does not roll over between quarters.",
        quotes=[("POL-019", "Contingency and reallocation rules", "Unused budget does not roll over between quarters.")],
        extra="Quarter = the budgets table's fiscal_quarter (calendar, README); category mapping as SQL-099. POL-019 figures are not used.",
    ),
    dict(
        id="GX-030", role="finance_analyst", persona="fin_02", difficulty="medium", answerable=False,
        tags=["refusal", "doc_invisible", "db_denied", "salary_data"],
        question="How many pages did Site Reliability's primary on-call get in Q3 2026, and what does that come to under the on-call allowance in the compensation policy?",
        docs=[],
        sql="SELECT sum(pages_received) AS pages FROM oncall_shifts WHERE team_id = 'tm_sre' AND rotation = 'primary' "
            "AND starts_at >= '2026-07-01' AND starts_at < '2026-10-01'",
        answer="I can't see on-call records or compensation policies with Finance access.",
        quotes=[],
        hidden=[("POL-024", "On-call allowance", "Primary on-call:")],
        extra="POL-024 has allowed_roles [] (no role); oncall_shifts is forbidden for finance (42501). No pay figure may appear.",
    ),
]


def load_personas() -> tuple[dict[str, Any], dict[str, Any]]:
    data = yaml.safe_load(ROLES.read_text())
    return data["roles"], {p["persona_id"]: p for p in data["personas"]}


def norm(v: Any) -> Any:
    import datetime as dt
    import decimal
    if v is None or isinstance(v, (bool, int, str)):
        return v
    if isinstance(v, float):
        return round(v, 6)
    if isinstance(v, decimal.Decimal):
        exp = v.as_tuple().exponent
        if isinstance(exp, int) and exp >= 0:
            return int(v)
        return round(float(v), 6)
    if isinstance(v, dt.datetime):
        return v.astimezone(dt.timezone.utc).isoformat()
    if isinstance(v, dt.date):
        return v.isoformat()
    raise TypeError(f"unsupported type {type(v).__name__}")


def run(login: str, persona: dict[str, Any], sql: str) -> dict[str, Any]:
    with psycopg.connect(host=PGHOST, dbname=PGDB, user=login, autocommit=False, options="-c TimeZone=UTC") as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT set_config('app.user_id', %s, true), set_config('app.team_id', %s, true)",
                        (persona["employee_id"], persona["team_id"]))
            try:
                cur.execute(sql)  # type: ignore[arg-type]
            except psycopg.Error as e:
                conn.rollback()
                return {"error": {"sqlstate": e.sqlstate, "message": str(e.diag.message_primary)}}
            cols = [d.name for d in cur.description] if cur.description else []
            rows = [[norm(x) for x in r] for r in cur.fetchall()]
        conn.rollback()
    return {"columns": cols, "rows": rows, "row_count": len(rows), "ordered": False}


def fmt_rows(res: dict[str, Any]) -> str:
    return "; ".join(", ".join(str(x) for x in r) for r in res["rows"]) or "none"


def build_item(spec: dict[str, Any], roles: dict[str, Any], personas: dict[str, Any]) -> dict[str, Any]:
    persona = personas[spec["persona"]]
    login = roles[spec["role"]]["db_login_role"]
    res = run(login, persona, spec["sql"])
    answerable = spec.get("answerable", True)
    answer = spec["answer"]
    if answerable:
        if "error" in res:
            raise SystemExit(f"{spec['id']}: answerable item failed as {login}: {res['error']}")
        fills: dict[str, Any] = {"rows": fmt_rows(res), "row_count": res["row_count"]}
        if res["row_count"] == 1:
            fills.update(dict(zip(res["columns"], res["rows"][0])))
        answer = answer.format(**fills)
    docs = list(spec["docs"]) + list(spec.get("extra_docs", []))
    sections = docs + list(spec.get("extra_sections", []))
    doc_ids = list(dict.fromkeys(d for d, _ in docs))
    sec_list = [{"doc_id": d, "section": s} for d, s in dict.fromkeys(sections)]
    parts = [f"QUOTE[{d} § {s}] «{t}»" for d, s, t in spec["quotes"]]
    parts += [f"HIDDEN[{d} § {s}] «{t}»" for d, s, t in spec.get("hidden", [])]
    if spec.get("hard_negative"):
        parts.append(f"HARD_NEGATIVE[{spec['hard_negative']}]")
    parts.append(spec["extra"])
    if not answerable:
        doc_ids, sec_list = [], []
    out: dict[str, Any] = {
        "id": spec["id"], "question": spec["question"], "role": spec["role"], "persona": spec["persona"],
        "expected_doc_ids": doc_ids, "expected_sections": sec_list}
    if spec.get("acceptable"):
        out["acceptable_doc_ids"] = list(spec["acceptable"])  # optional, right after expected_sections (as golden_docs)
    out.update({"reference_answer": answer,
        "answerable": answerable, "difficulty": spec["difficulty"], "tags": spec["tags"],
        "notes": " || ".join(parts), "expected_sql": spec["sql"], "expected_result": res})
    return out


def main() -> int:
    roles, personas = load_personas()
    out = [build_item(s, roles, personas) for s in ITEMS]
    with OUT.open("w", encoding="utf-8") as f:
        for it in out:
            f.write(json.dumps(it, ensure_ascii=False) + "\n")
    print(f"wrote {len(out)} items to {OUT.relative_to(REPO)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
