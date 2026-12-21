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
        id="GX-001", role="support_agent", persona="sa_pay_01", difficulty="medium",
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
        extra="Doc gives the incident id and the eligibility rule; DB gives the persona's own-team merchants and plans (RLS: tm_sup_payments only). Payments Support has no Enterprise customers, so all rows are Growth.",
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
               "After a bank account change, payouts pause for 3 business days as a fraud control; agents cannot lift it early.",
        quotes=[("FAQ-001", "Why is my payout on hold?", "You changed your payout bank account. Payouts pause for **3 business days** as a fraud control."),
                ("TKT-009", "Agent notes", "Merchant asked to skip the pause. Not possible from Atlas Console and not allowed by policy.")],
        extra="TKT-009 (own team) is a second supporting doc for 'cannot lift early'.",
        extra_docs=[("TKT-009", "Agent notes")],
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
        id="GX-007", role="support_agent", persona="sa_idn_01", difficulty="medium",
        tags=["policy_applied_to_db", "group_by"],
        question="Which support channel does our coverage policy give Starter merchants, and in Q3 2026 how many tickets from our Starter merchants came in through each channel?",
        docs=[("POL-009", "Coverage hours")],
        sql="SELECT t.channel, count(*) AS tickets FROM tickets t JOIN customers c ON c.customer_id = t.customer_id "
            "WHERE c.plan = 'starter' AND t.created_at >= '2026-07-01' AND t.created_at < '2026-10-01' GROUP BY t.channel ORDER BY t.channel",
        answer="The policy gives Starter merchants business hours, email only. In Q3 2026 Accounts and Identity Support's Starter merchants opened: {rows} - so many Starter tickets arrived outside the email channel.",
        quotes=[("POL-009", "Coverage hours", "Starter: business hours, email only.")],
        extra="Doc rule vs observed channel mix; RLS limits to tm_sup_identity.",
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
        id="GX-009", role="support_agent", persona="sa_ful_01", difficulty="medium",
        tags=["postmortem_plus_db", "incident_linked_tickets", "exact_code_or_id"],
        question="When shipments showed SHP-6611 on 1 September, were the parcels actually late? And how many of our merchants opened tickets linked to that incident?",
        docs=[("PM-009", "Summary")],
        sql="SELECT count(*) AS tickets, count(DISTINCT customer_id) AS merchants FROM tickets WHERE incident_id = 'INC-0843'",
        answer="No. During INC-0843 tracking updates from two carriers stopped; parcels were not delayed, only Larkspur's view of them was. "
               "Orders and Fulfilment Support received {tickets} linked tickets from {merchants} merchants.",
        quotes=[("PM-009", "Summary", "Shipments showed `SHP-6611 tracking_stale`. Parcels were not delayed; only our view of them was."),
                ("PM-009", "Incident Report: Shipment Tracking Delays on 1 September 2026", "**Incident:** INC-0843")],
        extra="Doc maps the code/date to INC-0843 (public report). Count per team. No duration question on INC-0843 (T11-N3).",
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
        question="Which SEV1 and SEV2 incidents in 2026 were acknowledged later than our paging policy allows, measured from detection?",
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
        id="GX-015", role="sre_engineer", persona="sre_01", difficulty="hard",
        tags=["policy_applied_to_db", "near_duplicate_version", "time_window", "group_by"],
        question="Under the current change management policy, how many production deploys went out during the most recent complete annual change freeze, broken down by change type?",
        docs=[("POL-012", "4. Change freeze")],
        sql="SELECT change_type, count(*) AS deploys FROM deployments WHERE environment = 'production' "
            "AND started_at >= '2025-11-25' AND started_at < '2026-01-06' GROUP BY change_type ORDER BY change_type",
        answer="The current policy (v5.0) sets the freeze from 25 November to 5 January inclusive; the most recent complete one ran 25 Nov 2025 - 5 Jan 2026. Production deploys in it: {rows}.",
        quotes=[("POL-012", "4. Change freeze", "The annual freeze runs from **25 November to 5 January** inclusive, so that the peak retail weekend is covered.")],
        extra="Near-duplicate hazard: POL-011 (v4.0, superseded) says 15 December to 5 January; using it is a wrong answer. Differs from SQL-076 (DB README freeze windows). The 2026 freeze is incomplete at the snapshot.",
        hard_negative="POL-011",
    ),
    dict(
        id="GX-016", role="sre_engineer", persona="sre_02", difficulty="hard",
        tags=["policy_applied_to_db", "oncall_lookup", "escalation"],
        question="INC-0587 was slow to be acknowledged. Who were the primary and secondary on-call for the owning team when it was detected, how long did the acknowledgement take, and who should our paging policy have pulled in along the way?",
        docs=[("POL-010", "7. Paging and acknowledgement")],
        sql="SELECT o.rotation, e.full_name, round(extract(epoch FROM i.acknowledged_at - i.detected_at) / 60.0, 1) AS ack_minutes "
            "FROM incidents i JOIN services s ON s.service_id = i.service_id "
            "JOIN oncall_shifts o ON o.team_id = s.owner_team AND i.detected_at >= o.starts_at AND i.detected_at < o.ends_at "
            "JOIN employees e ON e.employee_id = o.employee_id WHERE i.incident_id = 'INC-0587' ORDER BY o.rotation",
        answer="On-call at detection: {rows}. The acknowledgement took about 14 minutes, so under the policy the page should have gone to the secondary after 5 minutes and to the owning team's engineering manager after 10 minutes.",
        quotes=[("POL-010", "7. Paging and acknowledgement", "If the primary does not acknowledge, the page goes to the secondary after 5 minutes and to the\n  owning team's engineering manager after 10 minutes.")],
        extra="Owning team = services.owner_team of search-indexer (tm_eng_platform). The engineering manager's name is not answerable for SRE (employees.manager_id not granted), so the reference names the role only.",
    ),
    dict(
        id="GX-017", role="sre_engineer", persona="sre_01", difficulty="medium",
        tags=["policy_applied_to_db", "threshold", "postmortem_plus_db"],
        question="Which 2026 SEV1 incidents on tier-1 services were over within the time limit our severity policy uses for downgrading a tier-1 outage?",
        docs=[("POL-010", "5. Upgrading and downgrading")],
        sql="SELECT i.incident_id, s.name AS service, round(extract(epoch FROM i.resolved_at - i.started_at) / 60.0, 1) AS minutes "
            "FROM incidents i JOIN services s ON s.service_id = i.service_id WHERE i.severity = 'sev1' AND s.tier = 1 "
            "AND i.started_at >= '2026-01-01' AND i.started_at < '2027-01-01' AND i.resolved_at <= i.started_at + interval '30 minutes' ORDER BY i.incident_id",
        answer="The downgrade rule needs a tier-1 outage mitigated within 30 minutes AND fewer than 1,000 affected payment attempts. Candidates on time alone: {rows}. "
               "Time is only half the test: INC-0638 met it but stayed SEV1 because more than 1,000 checkout payment attempts failed.",
        quotes=[("POL-010", "5. Upgrading and downgrading", "A tier-1 outage was mitigated within 30 minutes and affected fewer than 1,000 payment attempts."),
                ("PM-004", "Severity", "although it was mitigated within 30 minutes, more than 1,000 checkout payment attempts failed.")],
        extra="resolved_at - started_at used as time to mitigation (DB convention). INC-0638 DB 14:05:23-14:28:00 agrees with PM-004 (23 min). No banned-duration incident (T11-N3) is SEV1 tier-1 in 2026.",
        extra_docs=[("PM-004", "Severity")],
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
        id="GX-019", role="sre_engineer", persona="sre_01", difficulty="hard",
        tags=["runbook_threshold_applied_to_db", "postmortem_plus_db"],
        question="Since INC-0796, which SEV1-SEV3 fraud-scorer incidents lasted longer than the fail-open limit agreed after it?",
        docs=[("PM-017", "Action items"), ("RB-028", "Limits on fail-open")],
        sql="SELECT i.incident_id, i.severity, round(extract(epoch FROM i.resolved_at - i.started_at) / 60.0, 1) AS minutes "
            "FROM incidents i JOIN services s ON s.service_id = i.service_id WHERE s.name = 'fraud-scorer' "
            "AND i.started_at > (SELECT started_at FROM incidents WHERE incident_id = 'INC-0796') "
            "AND i.severity IN ('sev1', 'sev2', 'sev3') AND i.resolved_at > i.started_at + interval '30 minutes' ORDER BY i.incident_id",
        answer="After INC-0796, fail-open was limited to 30 minutes per incident, then safe mode. fraud-scorer incidents since then that ran longer than 30 minutes: {rows}. "
               "If fail-open was active for longer than 30 minutes in any of them, the runbook requires switching to safe mode.",
        quotes=[("PM-017", "Action items", "Fail-open limited to 30 minutes per incident, then safe mode that declines unscored payments above USD 1,500."),
                ("RB-028", "Limits on fail-open", "Fail-open may stay active for at most **30 minutes** in total per incident.")],
        extra="Incident duration is an upper bound on fail-open time (fail-open start/end are not in the DB). INC-0796 itself (74 min, safe per T11-N3) is excluded by the strict '>' on started_at.",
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
        id="GX-022", role="finance_analyst", persona="fin_02", difficulty="hard",
        tags=["policy_applied_to_db", "threshold", "arithmetic"],
        question="Which vendor contracts that started in 2026 fell in the approval band that needs two competitive quotes?",
        docs=[("POL-022", "Approval matrix")],
        sql="WITH c AS (SELECT contract_id, vendor_name, status, annual_value_usd, " + TERM + " AS term_months FROM vendor_contracts "
            "WHERE start_date >= '2026-01-01' AND start_date < '2027-01-01') "
            "SELECT contract_id, vendor_name, status, round(annual_value_usd * term_months / 12, 2) AS total_contract_value_usd FROM c "
            "WHERE annual_value_usd * term_months / 12 > 10000 AND annual_value_usd * term_months / 12 <= 50000 ORDER BY contract_id",
        answer="Two quotes are required for USD 10,001 to 50,000 total contract value (budget owner and Finance business partner approve). 2026 contracts in that band: {rows}.",
        quotes=[("POL-022", "Approval matrix", "| 10,001 to 50,000 | Budget owner and Finance business partner | 2 quotes |"),
                ("POL-022", "Rule", "The approver\ndepends on the total contract value over its full term, not the annual value.")],
        extra="For the 12-month 2026 contracts total = annual; VC-0048 (24 months, 115,800 total) is outside the band either way. The rule quote fixes the method.",
        extra_sections=[("POL-022", "Rule")],
    ),
    dict(
        id="GX-023", role="finance_analyst", persona="fin_01", difficulty="hard",
        tags=["policy_applied_to_db", "multi_doc", "threshold"],
        question="Can our SaaS subscriptions go on a corporate card? And for each active SaaS contract, who had to approve it under the purchase thresholds?",
        docs=[("FAQ-013", "Do cloud subscriptions go on the card?"), ("POL-022", "Approval matrix")],
        sql="WITH c AS (SELECT contract_id, vendor_name, annual_value_usd * " + TERM + " / 12 AS tcv FROM vendor_contracts WHERE status = 'active' AND category = 'saas') "
            "SELECT contract_id, vendor_name, round(tcv, 2) AS total_contract_value_usd, " + TIER_CASE + " AS approvers FROM c ORDER BY contract_id",
        answer="No: cloud and SaaS spending always needs a purchase order. Approvers by total contract value for the active SaaS contracts: {rows}. None was small enough for the budget owner alone.",
        quotes=[("FAQ-013", "Do cloud subscriptions go on the card?", "No. Cloud and SaaS spending always needs a purchase order."),
                ("POL-022", "Approval matrix", "| Up to 10,000 | Budget owner | Not required |"),
                ("POL-022", "Approval matrix", "| 50,001 to 250,000 | Director and Head of FinOps | 3 quotes |")],
        extra="FAQ-013 is internal finance (visible to finance). Threshold application, no doc cost figure.",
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
        id="GX-025", role="finance_analyst", persona="fin_01", difficulty="hard",
        tags=["policy_applied_to_db", "threshold", "window_function"],
        question="If the recovery-plan rule in the FY2027 cloud budget had applied from January 2025 to September 2026, which teams would have triggered it on cloud infrastructure spend? Treat one third of each quarterly cloud_infrastructure budget as the monthly budget.",
        docs=[("POL-019", "Contingency and reallocation rules")],
        sql="WITH m AS (SELECT team_id, date_trunc('month', usage_date)::date AS month, sum(amount_usd) AS actual FROM cost_records "
            "WHERE category IN " + CLOUD_CATS + " AND usage_date >= '2025-01-01' AND usage_date < '2026-10-01' GROUP BY 1, 2), "
            "b AS (SELECT m.team_id, m.month, m.actual, bu.amount_usd / 3 AS monthly_budget, m.actual > 1.1 * bu.amount_usd / 3 AS over10 FROM m "
            "JOIN budgets bu ON bu.team_id = m.team_id AND bu.category = 'cloud_infrastructure' AND bu.fiscal_year = extract(year FROM m.month) "
            "AND bu.fiscal_quarter = extract(quarter FROM m.month)), "
            "f AS (SELECT b.*, lag(b.over10) OVER (PARTITION BY b.team_id ORDER BY b.month) AS prev_over, "
            "lag(b.month) OVER (PARTITION BY b.team_id ORDER BY b.month) AS prev_month FROM b) "
            "SELECT t.name AS team, f.prev_month::date AS first_month, f.month AS second_month, round(f.actual, 2) AS actual_usd, round(f.monthly_budget, 2) AS monthly_budget_usd FROM f "
            "JOIN teams t ON t.team_id = f.team_id WHERE f.over10 AND f.prev_over AND f.prev_month = f.month - interval '1 month' ORDER BY t.name, f.month",
        answer="The rule: more than 10% over the monthly budget for two consecutive months requires a recovery plan, and further spend needs CFO sign-off. Second consecutive months over 10% (team, first month, second month, second-month actual, monthly budget): {rows}. So only Site Reliability (May and June 2025) would have needed a recovery plan.",
        quotes=[("POL-019", "Contingency and reallocation rules", "A cost center more than **10% over** its monthly budget for **two consecutive months** must present a\n  recovery plan, and any further spend needs CFO sign-off.")],
        extra="Hypothetical stated in the question; monthly budget convention stated in the question because POL-019's FY (Feb-Jan) does not match the DB's calendar quarters. Category mapping as SQL-099 (README). Compares DB actuals with DB budgets using a doc percentage; no doc figure used (decision 2).",
    ),
    dict(
        id="GX-026", role="finance_analyst", persona="fin_02", difficulty="hard",
        tags=["procedure_applied_to_db", "threshold", "arithmetic"],
        question="Say Brightquill Messaging's November 2026 invoice had been late for the close. What accrual would the month-end close procedure have booked, and would the real November amount have forced a final version of the report?",
        docs=[("RB-039", "Accruals for late invoices")],
        sql="WITH m AS (SELECT date_trunc('month', usage_date)::date AS month, sum(amount_usd) AS amt FROM cost_records "
            "WHERE contract_id = (SELECT contract_id FROM vendor_contracts WHERE vendor_name = 'Brightquill Messaging' AND status = 'active') "
            "AND usage_date >= '2026-08-01' AND usage_date < '2026-12-01' GROUP BY 1) "
            "SELECT round(avg(amt) FILTER (WHERE month < '2026-11-01'), 2) AS accrual_usd, round(max(amt) FILTER (WHERE month = '2026-11-01'), 2) AS actual_usd, "
            "round(max(amt) FILTER (WHERE month = '2026-11-01') - avg(amt) FILTER (WHERE month < '2026-11-01'), 2) AS difference_usd FROM m",
        answer="Accrue at the trailing 3-month average (Aug-Oct 2026): USD {accrual_usd}. The real November amount was USD {actual_usd}, a difference of USD {difference_usd}, below USD 10,000, so no final re-issue of the earlier report was needed.",
        quotes=[("RB-039", "Accruals for late invoices", "accrue it at the **trailing 3-month average** for that\nvendor line"),
                ("RB-039", "Accruals for late invoices", "publish a final version of the earlier report if the difference is above USD 10,000.")],
        extra="Vendor line = all cost_records rows of the active contract. RB-039 names Brightquill Messaging among the close inputs. Thresholds are procedure limits, no doc cost figure.",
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
    return {
        "id": spec["id"], "question": spec["question"], "role": spec["role"], "persona": spec["persona"],
        "expected_doc_ids": doc_ids, "expected_sections": sec_list, "reference_answer": answer,
        "answerable": answerable, "difficulty": spec["difficulty"], "tags": spec["tags"],
        "notes": " || ".join(parts), "expected_sql": spec["sql"], "expected_result": res,
    }


def main() -> int:
    roles, personas = load_personas()
    out = [build_item(s, roles, personas) for s in ITEMS]
    with OUT.open("w", encoding="utf-8") as f:
        for it in out:
            f.write(json.dumps({k: it[k] for k in FIELDS}, ensure_ascii=False) + "\n")
    print(f"wrote {len(out)} items to {OUT.relative_to(REPO)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
