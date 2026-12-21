"""Policy documents (25): 9 public, 5 internal, 11 restricted.

Restricted finance policies are the cost reports / budget / vendor docs (C-DOC-3).
Restricted non-finance policies (POL-023..025) are visible to no role (C-DOC-5, cap 5).
"""
from corpus_lib import derive

# ---------------------------------------------------------------------------
# POL-001 / POL-002: refund policy v2.1 and v3.0 (near-duplicate versions)
# ---------------------------------------------------------------------------
_REFUND_V21 = dict(
    doc_id="POL-001",
    title="Merchant Refund and Chargeback Policy",
    doc_type="policy",
    owner_team="tm_finance",
    sensitivity="public",
    version="2.1",
    updated_at="2025-03-01",
    hazards=["near_duplicate_version", "split_fact"],
    hazard_notes={
        "near_duplicate_version": {
            "pair": "POL-002",
            "differs": "refund window 45 vs 60 days; chargeback fee USD 15 vs 20; evidence deadline 14 vs 10 days; bank debit window absent vs 30 days",
        },
        "split_fact": {
            "sections": ["2. Refund window", "6. Exceptions"],
            "fact": "The refund window is in section 2; the exception that subscription renewals use 14 days is only in section 6.",
        },
    },
    body="""
**Policy owner:** Finance and FinOps · **Effective:** 2025-03-01 · **Status:** Current

## 1. Purpose
This policy explains how Larkspur Commerce processes refunds that merchants issue to their
buyers, and how card chargebacks raised by buyers are handled and charged.

## 2. Refund window
- A merchant may refund a captured card payment, in full or in part, within **45 days** of capture.
- After 45 days the refund API returns `PAY-4107 refund_window_closed` and the refund must be issued
  outside Larkspur (for example by bank transfer from the merchant).
- Partial refunds may be repeated until the total refunded equals the captured amount.

## 3. Fees
| Item | Fee | Notes |
|---|---|---|
| Refund | No fee | The original processing fee is not returned. |
| Chargeback (dispute) | USD 15.00 | Charged when the dispute is opened, refunded if the merchant wins. |
| Chargeback reversal | No fee | |
| Pre-arbitration | USD 50.00 | Only if the merchant escalates. |

## 4. Chargebacks
1. When a buyer disputes a payment, the disputed amount plus the chargeback fee is withheld from
   the next payout.
2. The merchant is notified by email and by the `dispute.created` webhook.
3. The merchant must submit evidence in the dashboard within **14 calendar days** of the notice.
4. If no evidence is submitted, the dispute is accepted on the merchant's behalf.

## 5. Merchant responsibilities
- Publish a refund policy to buyers before checkout.
- Keep proof of delivery for at least 120 days.
- Do not issue a refund for a payment that already has an open dispute; this causes a double loss.

## 6. Exceptions
- Subscription renewal charges may only be refunded within **14 days** of the renewal date,
  regardless of the general window in section 2.
- Refunds on payments captured in a currency that has since been disabled require a support ticket.

## 7. Change history
| Version | Date | Change |
|---|---|---|
| 2.0 | 2024-06-10 | Added pre-arbitration fee. |
| 2.1 | 2025-03-01 | Clarified partial refund limits. |
""",
)

_REFUND_V30 = derive(
    _REFUND_V21,
    doc_id="POL-002",
    version="3.0",
    updated_at="2026-07-01",
    hazard_notes={
        "near_duplicate_version": {
            "pair": "POL-001",
            "differs": "refund window 60 vs 45 days; chargeback fee USD 20 vs 15; evidence deadline 10 vs 14 days; adds 30-day bank debit window",
        },
        "split_fact": {
            "sections": ["2. Refund window", "6. Exceptions"],
            "fact": "The refund window is in section 2; the exception that subscription renewals use 14 days is only in section 6.",
        },
    },
    replace=[
        ("**Effective:** 2025-03-01 · **Status:** Current", "**Effective:** 2026-07-01 · **Status:** Current (supersedes v2.1)"),
        ("within **45 days** of capture.", "within **60 days** of capture.\n- A bank debit payment may be refunded within **30 days** of settlement."),
        ("After 45 days the refund API", "After the window closes the refund API"),
        ("| Chargeback (dispute) | USD 15.00 |", "| Chargeback (dispute) | USD 20.00 |"),
        ("within **14 calendar days** of the notice.", "within **10 calendar days** of the notice."),
        ("| 2.1 | 2025-03-01 | Clarified partial refund limits. |",
         "| 2.1 | 2025-03-01 | Clarified partial refund limits. |\n| 3.0 | 2026-07-01 | Card window 45 -> 60 days, bank debit window added, chargeback fee 15 -> 20 USD, evidence deadline 14 -> 10 days. |"),
    ],
)

# ---------------------------------------------------------------------------
# POL-011 / POL-012: change management v4 and v5 (near-duplicate versions)
# ---------------------------------------------------------------------------
_CHANGE_V4 = dict(
    doc_id="POL-011",
    title="Production Change Management Policy",
    doc_type="policy",
    owner_team="tm_sre",
    sensitivity="internal",
    version="4.0",
    updated_at="2025-10-02",
    hazards=["near_duplicate_version", "whole_table"],
    hazard_notes={
        "near_duplicate_version": {
            "pair": "POL-012",
            "differs": "freeze starts Dec 15 (v4) vs Nov 25 (v5); tier-1 approvers do not require SRE (v4) vs one must be SRE (v5); emergency retro-review 5 vs 2 business days",
        },
        "whole_table": {"section": "3. Approval requirements by service tier", "min_rows": 3},
    },
    body="""
**Owner:** Site Reliability · **Applies to:** every change to a production service listed in the service catalog.

## 1. Definitions
- **Standard change:** pre-approved, low-risk, repeatable (for example a config flag flip covered by a runbook).
- **Normal change:** anything else planned. Needs a change record `CHG-<year>-<number>`.
- **Emergency change:** made to restore service during an active incident.

## 2. Change record contents
Every normal change record must state: services touched, tier, rollback plan, the
deploy window, the verification signal (dashboard or alert) and the approvers.

## 3. Approval requirements by service tier
| Service tier | Example services | Approvers needed | Deploy window |
|---|---|---|---|
| Tier 1 | payments-api, auth-service, api-gateway | 2 engineers from the owning team | Tue-Thu, 09:00-16:00 UTC |
| Tier 2 | invoice-worker, mfa-sender, search-indexer | 1 engineer from the owning team | Mon-Thu, 08:00-18:00 UTC |
| Tier 3 | returns-service, reporting-etl | Self-approval allowed | Any weekday |

## 4. Change freeze
- The annual freeze runs from **15 December to 5 January** inclusive.
- During the freeze only standard and emergency changes are allowed.
- A normal change during the freeze needs the VP Engineering's written exception.

## 5. Emergency changes
1. The incident commander approves the change verbally on the incident bridge.
2. The engineer records it as `CHG-E-<incident id>`.
3. A retrospective review must be completed within **5 business days**.

## 6. Verification and rollback
A change is complete only when its verification signal has been green for 30 minutes.
If the signal degrades, roll back first and investigate second.
""",
)

_CHANGE_V5 = derive(
    _CHANGE_V4,
    doc_id="POL-012",
    version="5.0",
    updated_at="2026-09-18",
    hazards=["near_duplicate_version", "whole_table"],
    hazard_notes={
        "near_duplicate_version": {
            "pair": "POL-011",
            "differs": "freeze starts Nov 25 (v5) vs Dec 15 (v4); one tier-1 approver must be SRE in v5; emergency retro-review 2 vs 5 business days",
        },
        "whole_table": {"section": "3. Approval requirements by service tier", "min_rows": 3},
    },
    replace=[
        ("**Owner:** Site Reliability · **Applies to:**", "**Owner:** Site Reliability · **Supersedes:** v4.0 (2025-10-02) · **Applies to:**"),
        ("| 2 engineers from the owning team | Tue-Thu, 09:00-16:00 UTC |",
         "| 2 engineers: 1 from the owning team and 1 from Site Reliability | Tue-Thu, 09:00-16:00 UTC |"),
        ("from **15 December to 5 January** inclusive.",
         "from **25 November to 5 January** inclusive, so that the peak retail weekend is covered."),
        ("within **5 business days**.", "within **2 business days**, and the change must be linked from the postmortem."),
    ],
)

DOCS = [
    _REFUND_V21,
    _REFUND_V30,
    dict(
        doc_id="POL-003",
        title="Merchant API Acceptable Use Policy",
        doc_type="policy",
        owner_team="tm_security",
        sensitivity="public",
        version="1.4",
        updated_at="2026-02-11",
        hazards=["paraphrase_only"],
        hazard_notes={
            "paraphrase_only": {
                "query_terms": ["scraping", "crawl", "bot", "ban"],
                "doc_terms": ["automated harvesting", "programmatic collection", "suspension of credentials"],
            }
        },
        body="""
**Owner:** Security and Compliance

## Scope
This policy covers every integration that calls the Larkspur Commerce merchant API, including
server-to-server calls, mobile apps and partner platforms acting for a merchant.

## Permitted use
- Processing payments, orders and fulfilment for the merchant who owns the credentials.
- Reading reports about that merchant's own activity.
- Storing response data for as long as the merchant's own retention rules require.

## Prohibited use
1. Automated harvesting of catalogue, pricing or buyer data that belongs to another merchant.
2. Programmatic collection of public storefront pages at a pace that degrades them for buyers.
3. Sharing one set of credentials across legal entities.
4. Testing stolen card numbers, or any activity that resembles card testing.
5. Sending payloads designed to probe for weaknesses outside the published disclosure process.

## Enforcement
- First finding: written warning to the account owner and a 7-day remediation period.
- Repeated or severe findings: suspension of credentials without notice, followed by a review.
- Card-testing patterns lead to immediate suspension and a report to the acquiring partner.

## Appeals
An account owner may appeal a suspension within 30 days by writing to the trust desk from the
dashboard. Appeals are answered within 5 business days.
""",
    ),
    dict(
        doc_id="POL-004",
        title="Customer Data Retention and Deletion Policy",
        doc_type="policy",
        owner_team="tm_security",
        sensitivity="public",
        version="3.2",
        updated_at="2026-04-20",
        hazards=["whole_table", "split_fact"],
        hazard_notes={
            "whole_table": {"section": "3. Retention schedule", "min_rows": 7},
            "split_fact": {
                "sections": ["3. Retention schedule", "5. Legal holds and exceptions"],
                "fact": "Payment records are kept 7 years (section 3) but a legal hold suspends all deletion (section 5).",
            },
        },
        body="""
**Owner:** Security and Compliance · **Review cycle:** yearly

## 1. Principles
We keep personal and transactional data only as long as we need it to provide the service,
meet legal duties or resolve disputes. After that it is deleted or irreversibly anonymised.

## 2. Who this applies to
All data that Larkspur Commerce holds about merchants, merchant staff users and the buyers of merchants.

## 3. Retention schedule
| Data category | Retention period | Starts from | Deletion method |
|---|---|---|---|
| Payment and refund records | 7 years | End of the financial year | Anonymised |
| Payout and ledger entries | 7 years | End of the financial year | Anonymised |
| Support tickets and chat transcripts | 3 years | Ticket closure | Hard delete |
| Merchant staff user profiles | 30 days | Account closure | Hard delete |
| Access and audit logs | 1 year | Log creation | Hard delete |
| Order and shipment records | 5 years | Order completion | Anonymised |
| Backups | 35 days | Backup creation | Expiry |
| Marketing preferences | Until withdrawn | — | Hard delete |

## 4. Deletion requests
1. A merchant administrator submits the request from Settings > Privacy.
2. Identity is confirmed (see the account verification runbook).
3. Deletion runs within 30 days. Data inside backups ages out within a further 35 days.
4. A confirmation is sent to the administrator's verified email address.

## 5. Legal holds and exceptions
- A legal hold suspends all deletion for the data it names, including the 7-year records, until
  Security and Compliance lifts it in writing.
- Data needed for an open chargeback is kept until the dispute closes, even past its period.
""",
    ),
    dict(
        doc_id="POL-005",
        title="Platform Availability Commitment and Service Credits",
        doc_type="policy",
        owner_team="tm_finance",
        sensitivity="public",
        version="2.0",
        updated_at="2026-01-05",
        hazards=["whole_table", "split_fact"],
        hazard_notes={
            "whole_table": {"section": "Service credit schedule", "min_rows": 6},
            "split_fact": {
                "sections": ["Service credit schedule", "Claiming a credit", "Exclusions"],
                "fact": "Credit percentages are in the schedule, the 30-day claim deadline and 50% cap in 'Claiming a credit', and the 72-hour maintenance notice in 'Exclusions'.",
            },
        },
        body="""
## Commitment
Larkspur Commerce commits to the following monthly uptime for the merchant API and the
hosted checkout, measured as the share of one-minute intervals in which the synthetic probe succeeds.

| Plan | Monthly uptime commitment |
|---|---|
| Starter | 99.5% |
| Growth | 99.9% |
| Enterprise | 99.95% |

## Service credit schedule
Credits are a percentage of the monthly platform fee of the affected plan.

| Plan | Monthly uptime achieved | Credit |
|---|---|---|
| Growth | 99.0% to below 99.9% | 10% |
| Growth | 95.0% to below 99.0% | 25% |
| Growth | below 95.0% | 50% |
| Enterprise | 99.0% to below 99.95% | 10% |
| Enterprise | 95.0% to below 99.0% | 25% |
| Enterprise | below 95.0% | 50% |

Starter plans are not eligible for service credits.

## Claiming a credit
1. The account owner opens a billing request within **30 days** after the end of the affected month.
2. The request must name the dates and approximate times of the impact.
3. Finance confirms the measured uptime against the probe record and applies the credit to the next invoice.
4. Total credits in one month are capped at **50%** of that month's platform fee.

## Exclusions
- Scheduled maintenance announced on the status page at least **72 hours** in advance.
- Impact caused by the merchant's own integration, or by requests above the plan's rate limit.
- Outages of third-party card networks outside Larkspur's control.
""",
    ),
    dict(
        doc_id="POL-006",
        title="Coordinated Vulnerability Intake Policy",
        doc_type="policy",
        owner_team="tm_security",
        sensitivity="public",
        version="1.1",
        updated_at="2025-11-30",
        hazards=["paraphrase_only"],
        hazard_notes={
            "paraphrase_only": {
                "query_terms": ["bug bounty", "reward", "hacker", "pentest"],
                "doc_terms": ["coordinated vulnerability intake", "recognition payment", "independent researcher"],
            }
        },
        body="""
## Our commitment to independent researchers
We welcome reports from independent researchers who find weaknesses in Larkspur Commerce
systems, and we will not take legal action against good-faith research that follows this policy.

## In scope
- `*.larkspur-commerce.example` web properties and the merchant API.
- The hosted checkout page and the dashboard.

## Out of scope
- Volumetric attacks, social engineering of staff, and physical attempts on offices.
- Findings that need a rooted or jailbroken device.
- Missing security headers with no demonstrated impact.

## How to submit
1. Write to the security intake address listed on the trust page, using its PGP key.
2. Include the affected URL or endpoint, steps to reproduce and the impact you observed.
3. Do not access, change or keep data that is not yours. Stop and report as soon as you see another party's data.

## What happens next
| Stage | Target time |
|---|---|
| Acknowledgement | 2 business days |
| Triage and severity rating | 7 business days |
| Fix for critical findings | 30 days |
| Fix for other findings | 90 days |

## Recognition payments
Valid, previously unknown findings rated high or critical are eligible for a recognition payment
between USD 500 and USD 5,000, decided by the triage panel. Researchers may also choose to be
named on the acknowledgements page.
""",
    ),
    dict(
        doc_id="POL-007",
        title="Merchant API Versioning and Deprecation Policy",
        doc_type="policy",
        owner_team="tm_eng_platform",
        sensitivity="public",
        version="2.3",
        updated_at="2026-05-14",
        hazards=["exact_code_or_id"],
        hazard_notes={"exact_code_or_id": {"codes": ["Larkspur-Version", "2024-09-01", "GW-0410", "Sunset"]}},
        body="""
**Owner:** Platform Engineering

## Version format
API versions are dates, for example `2024-09-01`. A request selects its version with the
`Larkspur-Version` header. Without the header, the version pinned on the API key is used.

## Supported versions
| Version | Released | Status | End of support |
|---|---|---|---|
| 2023-03-15 | 2023-03-15 | Retired | 2025-09-30 |
| 2024-09-01 | 2024-09-01 | Supported | 2027-03-31 |
| 2025-06-10 | 2025-06-10 | Supported | 2027-12-31 |
| 2026-04-01 | 2026-04-01 | Current | Not set |

## Deprecation timeline
1. A version is announced as deprecated at least **12 months** before its end of support.
2. From that point, responses carry `Deprecation: true` and a `Sunset` header with the date.
3. In the last 30 days, the dashboard shows a banner to every administrator of affected accounts.
4. After end of support, requests that select the version fail with `GW-0410 version_retired`
   (HTTP 410 Gone).

## Breaking and non-breaking changes
Non-breaking changes (new endpoints, new optional fields, new enum values) can appear in any
version. Breaking changes (removed fields, changed types, new required fields) only ship in a new version.
""",
    ),
    dict(
        doc_id="POL-008",
        title="Payout Schedule and Reserve Policy",
        doc_type="policy",
        owner_team="tm_finance",
        sensitivity="public",
        version="1.6",
        updated_at="2026-03-02",
        hazards=["whole_table", "split_fact"],
        hazard_notes={
            "whole_table": {"section": "Payout timing", "min_rows": 4},
            "split_fact": {
                "sections": ["Payout timing", "Reserves"],
                "fact": "Standard timing is T+2 (Payout timing) but merchants in their first 30 days are T+7; a rolling reserve of 10% for 90 days applies to high-risk categories (Reserves).",
            },
        },
        body="""
**Owner:** Finance and FinOps

## Payout timing
| Merchant situation | Payout timing | Cut-off |
|---|---|---|
| Standard | T+2 business days | 16:00 UTC |
| First 30 days after activation | T+7 business days | 16:00 UTC |
| Enterprise with daily settlement add-on | T+1 business day | 14:00 UTC |
| Payout currency differs from settlement currency | Add 1 business day | 16:00 UTC |

Funds captured after the cut-off count as captured on the next business day.

## Bank accounts
- Payouts go only to a bank account verified in the merchant's name.
- Changing the payout account pauses payouts for 3 business days as a fraud control.

## Reserves
- Merchants in high-risk categories (travel, ticketing, subscriptions longer than 12 months) carry
  a **rolling reserve of 10% for 90 days**.
- Finance may set a fixed reserve after a chargeback ratio above 1.0% in any calendar month.
- Reserve releases appear as separate payout lines marked `RESERVE_RELEASE`.

## Held payouts
A payout can be held for a verification check, a returned bank transfer or an open legal order.
The merchant sees the status `on_hold` and the reason code in the dashboard.
""",
    ),
    dict(
        doc_id="POL-009",
        title="Support Coverage and Response Targets",
        doc_type="policy",
        owner_team="tm_sup_enterprise",
        sensitivity="public",
        version="2.2",
        updated_at="2026-06-01",
        hazards=["whole_table"],
        hazard_notes={"whole_table": {"section": "First response targets", "min_rows": 4}},
        body="""
**Owner:** Enterprise Support (on behalf of all support teams)

## Coverage hours
- Enterprise: 24 hours a day, 7 days a week, for P1 and P2. P3 and P4 during business hours.
- Growth: business hours, Monday to Friday, 07:00-19:00 in the merchant's region.
- Starter: business hours, email only.

## Priority definitions
- **P1:** Production is down or payments cannot be taken.
- **P2:** A key feature is degraded with no workaround.
- **P3:** A feature is impaired and a workaround exists.
- **P4:** Question, request or cosmetic issue.

## First response targets
| Priority | Enterprise | Growth | Starter |
|---|---|---|---|
| P1 | 30 minutes | 1 business hour | 8 business hours |
| P2 | 2 hours | 4 business hours | 1 business day |
| P3 | 8 hours | 1 business day | 2 business days |
| P4 | 1 business day | 2 business days | 3 business days |

## How to reach us
Open a ticket from the dashboard. Enterprise customers may also call the priority line printed
on their order form for P1 issues.
""",
    ),
    dict(
        doc_id="POL-010",
        title="Incident Severity Classification and Response Policy",
        doc_type="policy",
        owner_team="tm_sre",
        sensitivity="internal",
        version="3.2",
        updated_at="2026-12-15",
        hazards=["whole_table", "split_fact"],
        hazard_notes={
            "whole_table": {"section": "2. Severity levels", "min_rows": 4},
            "split_fact": {
                "sections": ["2. Severity levels", "4. Postmortems"],
                "fact": "SEV1 response clock (page within 5 min, IC in 15 min) is in section 2; the postmortem due date (5 business days for SEV1, 10 for SEV2) is only in section 4.",
            },
        },
        body="""
**Owner:** Site Reliability

## 1. Purpose
Shared language for how bad an incident is, so paging, communication and follow-up scale with impact.

## 2. Severity levels
| Severity | Definition | Page on-call within | Incident commander assigned within | Status page update within |
|---|---|---|---|---|
| SEV1 | Tier-1 service unavailable, or more than 5% of checkout attempts failing for 5 minutes, or any confirmed data exposure | 5 minutes | 15 minutes | 30 minutes |
| SEV2 | Tier-1 degraded (error rate above 1% or p95 latency above 2x baseline) or a tier-2 service unavailable | 15 minutes | 30 minutes | 60 minutes |
| SEV3 | Tier-2 degraded or tier-3 unavailable, customer impact limited | Next business hour | Not required | Not required |
| SEV4 | No customer impact; internal tooling | Ticket only | Not required | Not required |

## 3. Roles during an incident
- **Incident commander (IC):** owns decisions and the timeline. Does not debug.
- **Operations lead:** runs the technical investigation.
- **Communications lead:** status page and support liaison. Support teams receive updates in the
  `#inc-support-sync` channel.

## 4. Postmortems
- SEV1: blameless postmortem published within **5 business days**.
- SEV2: postmortem within **10 business days**.
- SEV3: optional, at the owning team's discretion.
- Every postmortem lists action items with an owner and a due date in the tracker.

## 5. Upgrading and downgrading
The IC may change severity at any time. Upgrades are announced on the bridge; downgrades
need the IC and the operations lead to agree. Version 3.2 writes down the criteria ICs have applied since 2025:

Raise a tier-2 or tier-3 degradation from SEV3 to SEV2 when any of these holds (tier-1 levels follow section 2):
1. Buyers or merchants across the platform, not a single merchant, are affected for more than 30 minutes.
2. Money movement (payouts, refunds, settlement) or stock commitments are late or wrong.
3. Users who rely on one sign-in factor have no self-service way to sign in.

Lower the declared level by one, once the facts are known, when any of these holds:
1. A suspected data exposure is ruled out by the access review.
2. A tier-1 outage was mitigated within 30 minutes and affected fewer than 1,000 payment attempts.
3. A tier-1 degradation affected fewer than a quarter of hosts and retries succeeded.

The postmortem deadline in section 4 follows the final severity.

## 6. Communication cadence
| Audience | SEV1 | SEV2 | SEV3 |
|---|---|---|---|
| Status page | Every 30 minutes until mitigated, then at resolution | Every 60 minutes | Only if customers ask |
| `#inc-support-sync` | Every 15 minutes | Every 30 minutes | At start and end |
| Executive summary email | At declaration and every 2 hours | At resolution | Not required |
| Affected Enterprise accounts | Technical account manager calls within 1 hour | Email at resolution | Not required |

Updates must say what is affected, what is not affected, and when the next update will come. They
must not speculate about cause, name vendors, or estimate a resolution time unless the operations
lead has committed to it.

## 7. Paging and acknowledgement
- The primary on-call engineer must acknowledge a page within **5 minutes** at any hour.
- If the primary does not acknowledge, the page goes to the secondary after 5 minutes and to the
  owning team's engineering manager after 10 minutes.
- On-call engineers must be able to start working within 15 minutes of acknowledging, which means
  carrying a laptop and a working connection for the whole shift.
- Shifts are one week, handed over on Monday at 10:00 UTC with a written handover note listing open
  incidents, silenced alerts and risky changes planned for the week.

## 8. Declaring an incident
Anyone may declare an incident, including support agents. Declaring too early costs little; declaring
late costs trust. To declare:
1. Run `/incident declare` in the incident channel, with a one-line description and a provisional severity.
2. The tool opens a bridge, creates the next incident id in the `INC-####` sequence (for example `INC-0906`)
   and pages the on-call engineer of the service you name.
3. The first responder becomes acting IC until an IC is assigned.

## 9. Security and data incidents
Any incident involving possible exposure of card data, personal data or credentials is SEV1 from the
start, whatever its technical impact. The Security desk joins as a fourth role. Until Security and
Compliance decide otherwise, nobody confirms or denies a breach to a merchant, and support agents use
only the wording posted by the communications lead.

## 10. Closing an incident
An incident is resolved when the customer impact has ended and the IC has confirmed the verification
signal for 30 minutes. It is closed when the postmortem (if required) is published and every action item
has an owner. Open action items older than 60 days are reviewed at the monthly reliability review.
""",
    ),
    _CHANGE_V4,
    _CHANGE_V5,
    dict(
        doc_id="POL-013",
        title="Business Journeys and Subsistence Reimbursement",
        doc_type="policy",
        owner_team="tm_finance",
        sensitivity="internal",
        version="5.0",
        updated_at="2026-02-27",
        hazards=["paraphrase_only", "split_fact"],
        hazard_notes={
            "paraphrase_only": {
                "query_terms": ["travel", "per diem", "expense report", "hotel"],
                "doc_terms": ["business journey", "daily subsistence allowance", "reimbursement claim", "overnight lodging"],
            },
            "split_fact": {
                "sections": ["Daily subsistence allowance", "Claims and approvals"],
                "fact": "Allowance amounts are in 'Daily subsistence allowance'; claims must be filed within 45 days and anything over USD 2,500 needs director approval ('Claims and approvals').",
            },
        },
        body="""
**Owner:** Finance and FinOps

## Who may undertake a business journey
Any employee whose manager has approved the journey in writing before booking. Journeys to
meet customers need the account owner's agreement as well.

## Getting there
- Rail is preferred for any journey under 4 hours.
- Flights: economy class. Premium economy is allowed for a single leg longer than 8 hours.
- Book through the company booking portal so that duty-of-care tracking works.

## Overnight lodging
Lodging must be booked through the portal. The nightly cap is USD 220 in standard cities and
USD 320 in the high-cost city list maintained by Finance.

## Daily subsistence allowance
| Destination band | Full day | Day of departure or return |
|---|---|---|
| Domestic, standard city | USD 60 | USD 40 |
| Domestic, high-cost city | USD 85 | USD 55 |
| International | USD 95 | USD 65 |

The allowance covers meals and incidental costs. Receipts are not needed for the allowance itself.

## Claims and approvals
1. Submit a reimbursement claim in the finance portal within **45 days** of returning.
2. Attach receipts for lodging and transport.
3. Claims up to USD 2,500 are approved by the line manager. Claims above USD 2,500 also need
   a director's approval.
4. Approved claims are paid with the next monthly payroll run.

## Not reimbursed
Upgrades bought for personal preference, minibar charges, fines, and lost-luggage costs already
covered by the carrier.
""",
    ),
    dict(
        doc_id="POL-014",
        title="Access Control and Least Privilege Policy",
        doc_type="policy",
        owner_team="tm_security",
        sensitivity="internal",
        version="2.4",
        updated_at="2026-05-29",
        hazards=["split_fact"],
        hazard_notes={
            "split_fact": {
                "sections": ["Access reviews", "Privileged access"],
                "fact": "Standard access is reviewed quarterly ('Access reviews'), but production database and break-glass access is reviewed monthly and expires after 8 hours ('Privileged access').",
            }
        },
        body="""
**Owner:** Security and Compliance

## Principles
- Access is granted per role, never per person, through the identity provider groups.
- Every grant has an owner who can explain why it exists.
- Access ends the same day a person changes role or leaves.

## Requesting access
1. Raise an access request naming the group, the system and the business reason.
2. The system owner approves. For production systems, a second approver from Security is required.
3. Grants are provisioned automatically from the group; manual grants are not allowed.

## Access reviews
- Group owners review membership **every quarter**.
- Unreviewed memberships are removed automatically 14 days after the review deadline.

## Privileged access
- Production database write access and break-glass roles are reviewed **every month**.
- Break-glass sessions expire after **8 hours** and are recorded.
- Shared administrator accounts are forbidden except for documented vendor consoles, whose
  credentials live in the secrets vault.

## Service accounts
Service accounts belong to a team, not a person. Their keys rotate at least every 90 days.

## Joiners, movers and leavers
| Event | Trigger | Access action | Deadline |
|---|---|---|---|
| Joiner | Start date in the HR system | Baseline groups for the role are granted | Before 09:00 on the first day |
| Mover | Role or team change in the HR system | Old role groups removed, new ones granted | Same business day |
| Leaver (planned) | Last working day | All groups removed, sessions revoked, devices locked | 17:00 on the last day |
| Leaver (immediate) | People Operations request | All access removed | Within 1 hour |
| Long leave | Leave longer than 30 days | Production and privileged groups suspended | First day of leave |

Managers confirm the mover checklist within 5 business days. A mover who keeps old access "just in
case" is the most common finding in our yearly audit.

## Vendor and contractor access
- Contractors get accounts in the contractor directory, never shared accounts.
- Contractor access expires at the contract end date and at most 6 months after it is granted;
  renewal needs the sponsor's approval.
- Vendors who support our systems remotely connect only through the recorded access gateway, and only
  during a ticketed session approved by the system owner.
- Contractors do not receive production database access of any kind.

## Logging and monitoring
- Every grant, removal and approval is logged in the identity provider and kept for 1 year,
  in line with the retention schedule for access logs.
- Security reviews alerts for privileged group changes made outside the request tool within 1 business day.
- Sign-ins to administrative consoles from unmanaged devices are blocked.

## Exceptions
Exceptions to this policy are requested from Security and Compliance with a business reason, a
compensating control and an end date. No exception lasts longer than 90 days. Expired exceptions
are revoked automatically by the access tool.

## Breaches of this policy
Sharing credentials, approving your own access, or keeping access after a role change are breaches.
They are handled by the employee's manager and People Operations, and may lead to disciplinary action.
""",
    ),
    # ----------------------------------------------------------------- restricted finance
    dict(
        doc_id="POL-015",
        title="Cloud Cost Report: 2026 Q3 (Preliminary)",
        doc_type="policy",
        owner_team="tm_finance",
        sensitivity="restricted",
        version="0.9",
        updated_at="2026-10-06",
        hazards=["near_duplicate_version", "whole_table"],
        hazard_notes={
            "near_duplicate_version": {
                "pair": "POL-016",
                "differs": "preliminary total USD 1,284,600 vs final USD 1,301,950; event-bus 96,400 vs 113,750 (late storage invoice)",
            },
            "whole_table": {"section": "Cost by service", "min_rows": 10},
        },
        body="""
**Prepared by:** Finance and FinOps · **Period:** 1 July 2026 to 30 September 2026 · **Status:** Preliminary

## Summary
Preliminary Q3 cloud spend is **USD 1,284,600**, against a quarterly budget of USD 1,250,000
(2.8% over). The overrun comes mainly from postgres-primary storage and observability-stack ingestion.
Figures may change when late invoices from Nimbusfield Cloud arrive.

## Cost by service
| Service | Cost center | Q3 cost (USD) | Q2 cost (USD) | Change |
|---|---|---|---|---|
| payments-api | CC-4110 | 142,300 | 138,900 | +2.4% |
| ledger-service | CC-4110 | 88,700 | 86,200 | +2.9% |
| fraud-scorer | CC-4110 | 71,400 | 64,800 | +10.2% |
| auth-service | CC-4120 | 63,900 | 62,100 | +2.9% |
| order-service | CC-4130 | 97,600 | 95,300 | +2.4% |
| api-gateway | CC-4140 | 118,200 | 116,700 | +1.3% |
| search-indexer | CC-4140 | 54,300 | 49,900 | +8.8% |
| event-bus | CC-4150 | 96,400 | 91,000 | +5.9% |
| postgres-primary | CC-4150 | 211,800 | 176,400 | +20.1% |
| observability-stack | CC-4150 | 158,700 | 131,200 | +21.0% |
| All other services | various | 181,600 | 179,500 | +1.2% |
| **Total** | | **1,284,600** | **1,192,000** | **+7.8%** |

## Drivers
- postgres-primary: storage grew 31% after the ledger archive was moved back online in July.
- observability-stack: debug-level logs left on in fraud-scorer for 19 days in August.

## Open items
Nimbusfield Cloud has not yet invoiced September managed-streaming storage. Expect a revision.
""",
    ),
    dict(
        doc_id="POL-016",
        title="Cloud Cost Report: 2026 Q3 (Final)",
        doc_type="policy",
        owner_team="tm_finance",
        sensitivity="restricted",
        version="1.0",
        updated_at="2026-10-21",
        hazards=["near_duplicate_version", "whole_table"],
        hazard_notes={
            "near_duplicate_version": {
                "pair": "POL-015",
                "differs": "final total USD 1,301,950 vs preliminary 1,284,600; event-bus 113,750 vs 96,400",
            },
            "whole_table": {"section": "Cost by service", "min_rows": 10},
        },
        body="""
**Prepared by:** Finance and FinOps · **Period:** 1 July 2026 to 30 September 2026 · **Status:** Final (replaces v0.9)

## Summary
Final Q3 cloud spend is **USD 1,301,950**, against a quarterly budget of USD 1,250,000
(4.2% over). The overrun comes mainly from postgres-primary storage, observability-stack ingestion
and a late managed-streaming storage invoice for event-bus.

## Cost by service
| Service | Cost center | Q3 cost (USD) | Q2 cost (USD) | Change |
|---|---|---|---|---|
| payments-api | CC-4110 | 142,300 | 138,900 | +2.4% |
| ledger-service | CC-4110 | 88,700 | 86,200 | +2.9% |
| fraud-scorer | CC-4110 | 71,400 | 64,800 | +10.2% |
| auth-service | CC-4120 | 63,900 | 62,100 | +2.9% |
| order-service | CC-4130 | 97,600 | 95,300 | +2.4% |
| api-gateway | CC-4140 | 118,200 | 116,700 | +1.3% |
| search-indexer | CC-4140 | 54,300 | 49,900 | +8.8% |
| event-bus | CC-4150 | 113,750 | 91,000 | +25.0% |
| postgres-primary | CC-4150 | 211,800 | 176,400 | +20.1% |
| observability-stack | CC-4150 | 158,700 | 131,200 | +21.0% |
| All other services | various | 181,600 | 179,500 | +1.2% |
| **Total** | | **1,301,950** | **1,192,000** | **+9.2%** |

## Drivers
- postgres-primary: storage grew 31% after the ledger archive was moved back online in July.
- observability-stack: debug-level logs left on in fraud-scorer for 19 days in August.
- event-bus: Nimbusfield Cloud's September managed-streaming storage invoice (USD 17,350) arrived late.

## Actions agreed
| Action | Owner team | Due |
|---|---|---|
| Move ledger archive partitions older than 24 months to cold storage | tm_sre | 2026-11-30 |
| Alert when any service logs at debug level for more than 24 hours | tm_sre | 2026-11-15 |
| Commit to a 1-year storage reservation for postgres-primary | tm_finance | 2026-12-15 |
""",
    ),
    dict(
        doc_id="POL-017",
        title="Cloud Cost Report: October 2026",
        doc_type="policy",
        owner_team="tm_finance",
        sensitivity="restricted",
        version="1.0",
        updated_at="2026-11-09",
        hazards=["whole_table", "exact_code_or_id"],
        hazard_notes={
            "whole_table": {"section": "Cost by cost center", "min_rows": 6},
            "exact_code_or_id": {"codes": ["CC-4150", "CC-4110", "RI-2026-044"]},
        },
        body="""
**Prepared by:** Finance and FinOps · **Period:** October 2026

## Headline
October cloud spend was **USD 452,300**, against a monthly budget of USD 430,000 (5.2% over).

## Cost by cost center
| Cost center | Owner team | October (USD) | Monthly budget (USD) | Variance |
|---|---|---|---|---|
| CC-4110 Payments | tm_eng_payments | 101,200 | 98,000 | +3.3% |
| CC-4120 Identity | tm_eng_identity | 38,900 | 40,000 | -2.8% |
| CC-4130 Fulfilment | tm_eng_fulfillment | 52,600 | 50,000 | +5.2% |
| CC-4140 Platform | tm_eng_platform | 71,300 | 70,000 | +1.9% |
| CC-4150 Shared infrastructure | tm_sre | 176,800 | 160,000 | +10.5% |
| CC-4190 Non-production | tm_sre | 11,500 | 12,000 | -4.2% |
| **Total** | | **452,300** | **430,000** | **+5.2%** |

## Notes
- CC-4150 is over budget for the fourth month in a row; postgres-primary storage is still the main driver.
- The reservation RI-2026-044 (1-year compute commitment for api-gateway nodes) started on 1 October
  and saved an estimated USD 6,900 this month.
""",
    ),
    dict(
        doc_id="POL-018",
        title="Cloud Cost Report: November 2026",
        doc_type="policy",
        owner_team="tm_finance",
        sensitivity="restricted",
        version="1.0",
        updated_at="2026-12-08",
        hazards=["whole_table", "split_fact"],
        hazard_notes={
            "whole_table": {"section": "Cost by cost center", "min_rows": 6},
            "split_fact": {
                "sections": ["Headline", "One-off items"],
                "fact": "Headline total USD 468,900 includes a one-off USD 14,200 load-test charge explained only under 'One-off items'; underlying run-rate is USD 454,700.",
            },
        },
        body="""
**Prepared by:** Finance and FinOps · **Period:** November 2026

## Headline
November cloud spend was **USD 468,900**, against a monthly budget of USD 430,000 (9.0% over).

## Cost by cost center
| Cost center | Owner team | November (USD) | Monthly budget (USD) | Variance |
|---|---|---|---|---|
| CC-4110 Payments | tm_eng_payments | 104,700 | 98,000 | +6.8% |
| CC-4120 Identity | tm_eng_identity | 39,400 | 40,000 | -1.5% |
| CC-4130 Fulfilment | tm_eng_fulfillment | 55,100 | 50,000 | +10.2% |
| CC-4140 Platform | tm_eng_platform | 86,900 | 70,000 | +24.1% |
| CC-4150 Shared infrastructure | tm_sre | 171,300 | 160,000 | +7.1% |
| CC-4190 Non-production | tm_sre | 11,500 | 12,000 | -4.2% |
| **Total** | | **468,900** | **430,000** | **+9.0%** |

## Trend
CC-4150 came down by USD 5,500 from October after the first ledger archive partitions moved to cold storage.

## One-off items
- CC-4140 includes a one-off charge of **USD 14,200** for the peak-season load test on api-gateway
  (11-13 November). Without it, November spend would have been USD 454,700.
""",
    ),
    dict(
        doc_id="POL-019",
        title="FY2027 Engineering Cloud Budget Allocation",
        doc_type="policy",
        owner_team="tm_finance",
        sensitivity="restricted",
        version="1.2",
        updated_at="2026-11-27",
        hazards=["whole_table", "split_fact"],
        hazard_notes={
            "whole_table": {"section": "Allocation by cost center", "min_rows": 6},
            "split_fact": {
                "sections": ["Allocation by cost center", "Contingency and reallocation rules"],
                "fact": "Team allocations are in the table; a 6% central contingency and the rule that overruns above 10% for two consecutive months need CFO sign-off are only in the rules section.",
            },
        },
        body="""
**Prepared by:** Finance and FinOps · **Fiscal year:** 1 February 2027 to 31 January 2028

This document uses the Finance fiscal year above. Budget tables in the ops database are kept by calendar year and calendar quarter (Q1 = January to March), so their FY2027 rows are not the same 12 months as this allocation.

## Total envelope
The FY2027 cloud budget is **USD 5,640,000**, up 9.3% from FY2026 (USD 5,160,000).

## Allocation by cost center
| Cost center | Owner team | FY2027 budget (USD) | Monthly average (USD) | FY2026 budget (USD) |
|---|---|---|---|---|
| CC-4110 Payments | tm_eng_payments | 1,236,000 | 103,000 | 1,176,000 |
| CC-4120 Identity | tm_eng_identity | 492,000 | 41,000 | 480,000 |
| CC-4130 Fulfilment | tm_eng_fulfillment | 660,000 | 55,000 | 600,000 |
| CC-4140 Platform | tm_eng_platform | 900,000 | 75,000 | 840,000 |
| CC-4150 Shared infrastructure | tm_sre | 1,860,000 | 155,000 | 1,920,000 |
| CC-4190 Non-production | tm_sre | 153,600 | 12,800 | 144,000 |
| Central contingency | tm_finance | 338,400 | 28,200 | — |
| **Total** | | **5,640,000** | **470,000** | **5,160,000** |

## Assumptions
- Shared infrastructure drops 3.1% because of the storage reservation and cold-storage archive.
- Fulfilment grows 10% for the new carrier integrations.

## Contingency and reallocation rules
- The central contingency is **6%** of the envelope and is released only by Finance.
- A cost center more than **10% over** its monthly budget for **two consecutive months** must present a
  recovery plan, and any further spend needs CFO sign-off.
- Unused budget does not roll over between quarters.

## Unit cost targets
Budgets assume the following unit costs. Teams that grow volume faster than planned may request extra
budget only if they meet the unit cost target.

| Service | Unit | FY2026 actual (USD) | FY2027 target (USD) |
|---|---|---|---|
| payments-api | per 1,000 authorisations | 0.92 | 0.85 |
| order-service | per 1,000 orders | 3.40 | 3.20 |
| api-gateway | per million requests | 4.10 | 3.70 |
| event-bus | per TB produced | 61.00 | 55.00 |
| postgres-primary | per TB stored per month | 210.00 | 165.00 |
| observability-stack | per GB ingested | 0.38 | 0.30 |

## Savings initiatives included in the envelope
| Initiative | Owner team | Expected FY2027 saving (USD) | Status at 2026-11-27 |
|---|---|---|---|
| Ledger archive partitions to cold storage | tm_sre | 210,000 | In progress |
| 1-year storage reservation for postgres-primary | tm_finance | 145,000 | Approved |
| Debug-log alerting and ingestion caps | tm_sre | 96,000 | Done |
| api-gateway compute reservation RI-2026-044 | tm_finance | 82,800 | Done |
| Right-sizing non-production clusters | tm_sre | 18,000 | Planned |

If an initiative slips by more than one quarter, the owner team's allocation is reduced by the
unrealised saving for that quarter, unless the CFO agrees otherwise.

## In-year change process
1. The budget owner submits a change request in the finance portal with the cost center, the amount,
   the months affected and the reason.
2. Requests up to USD 25,000 for the rest of the year are approved by the Head of FinOps.
3. Larger requests go to the monthly budget review on the second Tuesday of each month.
4. Approved changes are reflected in the next monthly cost report, in the "Monthly budget" column.

## Timeline
| Date | Milestone |
|---|---|
| 2026-11-27 | Version 1.2 shared with engineering directors |
| 2026-12-12 | Last date for directors' comments |
| 2027-01-15 | Board approval |
| 2027-02-01 | Budget effective |
""",
    ),
    dict(
        doc_id="POL-020",
        title="Vendor Contract Register: Infrastructure and Payments Vendors",
        doc_type="policy",
        owner_team="tm_finance",
        sensitivity="restricted",
        version="2026.5",
        updated_at="2026-12-15",
        hazards=["exact_code_or_id", "whole_table"],
        hazard_notes={
            "exact_code_or_id": {"codes": ["VC-2024-017", "VC-2025-003", "VC-2025-011", "VC-2025-019", "VC-2025-024", "VC-2026-002", "VC-2026-004", "VC-2026-008"]},
            "whole_table": {"section": "Active contracts", "min_rows": 8},
        },
        body="""
**Prepared by:** Finance and FinOps · **Register date:** 15 December 2026

## Active contracts
| Contract ID | Vendor | Category | Annual value (USD) | Term end | Notice period | Auto-renew |
|---|---|---|---|---|---|---|
| VC-2024-017 | Nimbusfield Cloud | Cloud infrastructure | 4,900,000 | 2027-06-30 | 90 days | No |
| VC-2025-003 | Brightquill Messaging | SMS and voice for MFA | 214,000 | 2027-02-28 | 60 days | Yes |
| VC-2025-011 | Corvane Acquiring | Card acquiring | 1,380,000 | 2028-03-31 | 180 days | Yes |
| VC-2025-019 | ParcelTrail | Carrier tracking aggregation | 96,000 | 2027-01-31 | 30 days | Yes |
| VC-2025-024 | Halden Acquiring | Backup card acquiring (`acq-backup-halden`) | 60,000 | 2027-12-31 | 90 days | Yes |
| VC-2026-002 | Glintmetrics | Observability SaaS | 388,000 | 2027-09-30 | 60 days | No |
| VC-2026-004 | Tallyhop SMS | Secondary SMS for MFA; primary for the United Kingdom | 58,000 | 2027-09-30 | 30 days | Yes |
| VC-2026-008 | Ostwind Fraud Labs | Fraud model features | 172,000 | 2027-11-30 | 90 days | Yes |

## Renewal calendar
- VC-2025-019 (ParcelTrail): notice deadline **2027-01-01**. Fulfilment Engineering to confirm by 2026-12-18.
- VC-2025-003 (Brightquill Messaging): notice deadline **2026-12-30**. Identity Engineering confirmed
  renewal; Tallyhop SMS (VC-2026-004) stays the secondary SMS provider; automatic failover to it was
  enabled after INC-0814.

## Usage rates referenced by runbooks
Runbooks name these vendors but point here for prices.

| Contract ID | Vendor | Usage rate | Compared with |
|---|---|---|---|
| VC-2025-024 | Halden Acquiring | 0.15 percentage points more per transaction | Corvane Acquiring blended rate |
| VC-2026-004 | Tallyhop SMS | USD 0.041 per message | Brightquill Messaging USD 0.029 per message |

The annual values above for VC-2025-024 and VC-2026-004 are standby fees; usage is billed on top.

## Commitments
VC-2024-017 includes a minimum spend commitment of USD 4,500,000 per contract year. Spend
below the commitment is still invoiced.
""",
    ),
    dict(
        doc_id="POL-021",
        title="Shared Cost Apportionment Method",
        doc_type="policy",
        owner_team="tm_finance",
        sensitivity="restricted",
        version="1.3",
        updated_at="2026-06-30",
        hazards=["paraphrase_only", "split_fact"],
        hazard_notes={
            "paraphrase_only": {
                "query_terms": ["chargeback", "showback", "split the bill", "allocation key"],
                "doc_terms": ["apportionment", "consumption driver", "recharges it to the consuming cost centers"],
            },
            "split_fact": {
                "sections": ["Drivers per shared service", "Minimum recharge and rounding"],
                "fact": "event-bus is apportioned by bytes produced (drivers section); recharges below USD 500 are pooled into CC-4150 (minimum recharge section).",
            },
        },
        body="""
**Prepared by:** Finance and FinOps

## Why shared costs are apportioned
Shared infrastructure is paid centrally from CC-4150. Each month, Finance recharges it to the
consuming cost centers so that each team sees the full cost of running its services.

## Drivers per shared service
| Shared service | Consumption driver | Source of the measure |
|---|---|---|
| postgres-primary | Storage GB-months plus CPU-seconds, weighted 60/40 | Database telemetry |
| event-bus | Bytes produced per topic owner | Broker metrics |
| observability-stack | Log and metric ingestion volume per service | Ingestion pipeline |
| api-gateway | Request count per upstream service | Gateway access logs |

## Monthly cycle
1. On business day 3, the FinOps analyst exports the driver measures for the closed month.
2. Proportions are computed per consumer and applied to the shared invoice amounts.
3. Owner teams get a draft recharge statement on business day 5 and may query it for 5 business days
   (business days 5 to 9).
4. Final recharges are posted on business day 10, together with the final monthly cloud cost report.

## Minimum recharge and rounding
- Recharges are rounded to the nearest USD 10.
- Any consumer whose recharge is below **USD 500** in a month is not recharged; the amount stays in CC-4150.
""",
    ),
    dict(
        doc_id="POL-022",
        title="Purchase Approval Thresholds",
        doc_type="policy",
        owner_team="tm_finance",
        sensitivity="restricted",
        version="3.0",
        updated_at="2026-04-01",
        hazards=["whole_table"],
        hazard_notes={"whole_table": {"section": "Approval matrix", "min_rows": 5}},
        body="""
**Prepared by:** Finance and FinOps

## Rule
Every purchase commitment needs a purchase order before the vendor starts work. The approver
depends on the total contract value over its full term, not the annual value.

## Approval matrix
| Total contract value (USD) | Approvers | Competitive quotes |
|---|---|---|
| Up to 10,000 | Budget owner | Not required |
| 10,001 to 50,000 | Budget owner and Finance business partner | 2 quotes |
| 50,001 to 250,000 | Director and Head of FinOps | 3 quotes |
| 250,001 to 1,000,000 | VP and CFO | 3 quotes and security review |
| Above 1,000,000 | CFO and CEO | Formal tender |

## Notes
- Splitting a purchase to stay under a threshold is a policy breach.
- Cloud reservations count at their full committed value.
""",
    ),
    # --------------------------------------------- restricted non-finance (visible to no role)
    dict(
        doc_id="POL-023",
        title="Security Incident Legal Hold and Regulator Notification Procedure",
        doc_type="policy",
        owner_team="tm_security",
        sensitivity="restricted",
        version="1.0",
        updated_at="2026-03-18",
        hazards=["split_fact"],
        hazard_notes={
            "split_fact": {
                "sections": ["Notification clock", "Who decides"],
                "fact": "The 72-hour regulator clock is in 'Notification clock'; only the General Counsel and CISO jointly decide to notify ('Who decides').",
            }
        },
        body="""
**Owner:** Security and Compliance · **Distribution:** Legal and CISO office only

## When this applies
Any confirmed or strongly suspected exposure of buyer card data or personal data of merchants.

## Legal hold
1. The CISO issues hold notice LH-<year>-<number> to the owners of every affected system.
2. Log retention jobs for those systems are paused within 4 hours.
3. Holds are recorded in the legal hold register and reviewed every 30 days.

## Notification clock
Regulators must be notified within **72 hours** of the company becoming aware of a reportable
personal data breach. Card network notification follows the acquirer's rules (currently 24 hours
via Corvane Acquiring).

## Who decides
The decision to notify is taken jointly by the General Counsel and the CISO. Engineers and
support staff must not confirm a breach to any merchant before that decision.
""",
    ),
    dict(
        doc_id="POL-024",
        title="Compensation Bands and On-call Allowance",
        doc_type="policy",
        owner_team="tm_people",
        sensitivity="restricted",
        version="2027.1",
        updated_at="2026-12-10",
        hazards=["whole_table"],
        hazard_notes={"whole_table": {"section": "Engineering salary bands", "min_rows": 5}},
        body="""
**Owner:** People Operations · **Distribution:** People Operations leads only

## Engineering salary bands
| Level | Title | Band minimum (USD) | Band midpoint (USD) | Band maximum (USD) |
|---|---|---|---|---|
| L1 | Software / Site Reliability Engineer I | 62,000 | 70,000 | 78,000 |
| L2 | Software / Site Reliability Engineer II | 75,000 | 88,000 | 101,000 |
| L3 | Senior Software / Site Reliability Engineer | 95,000 | 116,000 | 137,000 |
| L4 | Staff Engineer | 124,000 | 149,000 | 174,000 |
| L5 | Principal Engineer | 158,000 | 186,000 | 214,000 |
| M1 | Engineering Manager / SRE Manager | 134,000 | 152,000 | 171,000 |
| M2 | Head of Engineering | 186,000 | 212,000 | 238,000 |

Levels are the HR system codes (L1-L5 individual contributors, M1-M2 managers).

## On-call allowance
- Primary on-call: USD 450 per week, plus USD 120 per page answered outside business hours.
- Secondary on-call: USD 200 per week.
- Public holidays on call earn a day off in lieu.

## Bonus targets
Bonus targets are 5-10% of base salary for L1-L3, 10-15% for L4-L5 and 17-24% for M1-M2, set per person within
the range and paid annually in April.
""",
    ),
    dict(
        doc_id="POL-025",
        title="Encryption Key Custody Policy",
        doc_type="policy",
        owner_team="tm_security",
        sensitivity="restricted",
        version="1.2",
        updated_at="2026-07-07",
        hazards=["exact_code_or_id"],
        hazard_notes={"exact_code_or_id": {"codes": ["KMS-ROOT-01", "KMS-PAY-02", "KMS-IDN-03"]}},
        body="""
**Owner:** Security and Compliance · **Distribution:** Key custodians only

## Key hierarchy
| Key | Protects | Custodians required | Rotation |
|---|---|---|---|
| KMS-ROOT-01 | All key-encryption keys | 3 of 5 | Every 3 years |
| KMS-PAY-02 | Card vault data-encryption keys | 2 of 4 | Yearly |
| KMS-IDN-03 | Token signing keys for auth-service | 2 of 4 | Every 6 months |

## Custody ceremony
1. Custodians meet in person in the secure room; remote participation is not allowed.
2. Each custodian holds one smart card and one passphrase share; the two are never stored together.
3. The ceremony is filmed, and the recording is sealed with the legal hold register.

## Loss of a custodian card
Report it to the CISO within 1 hour. The affected key is re-split at the next ceremony, which must
happen within 10 business days.
""",
    ),
]
