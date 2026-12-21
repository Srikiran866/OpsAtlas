"""FAQs (15): 11 public, 4 internal. No restricted FAQ (C-DOC-2)."""
from corpus_lib import derive

_FEES_2025 = dict(
    doc_id="FAQ-007",
    title="Fees and Pricing FAQ",
    doc_type="faq",
    owner_team="tm_finance",
    sensitivity="public",
    version="2025.1",
    updated_at="2025-02-03",
    hazards=["near_duplicate_version", "whole_table"],
    hazard_notes={
        "near_duplicate_version": {
            "pair": "FAQ-008",
            "differs": "2025: Growth 2.9% + 0.30, Starter 3.1% + 0.30, international +1.0%, dispute fee USD 15; 2026: Growth 2.7% + 0.30, Starter 2.9% + 0.30, international +1.2%, dispute fee USD 20",
        },
        "whole_table": {"section": "What does a card payment cost?", "min_rows": 3},
    },
    body="""
**Owner:** Finance and FinOps · **Prices valid from:** 1 February 2025

## What does a card payment cost?
| Plan | Domestic card payment | Monthly platform fee |
|---|---|---|
| Starter | 3.1% + USD 0.30 | USD 0 |
| Growth | 2.9% + USD 0.30 | USD 99 |
| Enterprise | Custom, agreed in the order form | Custom |

## Are international cards more expensive?
Yes. Cards issued outside the merchant's country add **1.0%** to the domestic rate.

## Is there a fee for currency conversion?
Yes, 1.0% when the payout currency differs from the settlement currency.

## What does a dispute cost?
USD 15 per dispute, returned if the merchant wins the dispute.

## Are refunds free?
We do not charge for issuing a refund, but the processing fee of the original payment is not returned.

## Do payouts cost anything?
Standard payouts are free. There is no fee for the T+1 daily settlement add-on on Enterprise.

## When do new prices apply?
We announce price changes at least 60 days in advance by email to account owners.
""",
)

_FEES_2026 = derive(
    _FEES_2025,
    doc_id="FAQ-008",
    version="2026.1",
    updated_at="2026-07-01",
    hazard_notes={
        "near_duplicate_version": {
            "pair": "FAQ-007",
            "differs": "2026: Growth 2.7% + 0.30, Starter 2.9% + 0.30, international +1.2%, dispute fee USD 20 (from 1 July 2026)",
        },
        "whole_table": {"section": "What does a card payment cost?", "min_rows": 3},
    },
    replace=[
        ("**Prices valid from:** 1 February 2025", "**Prices valid from:** 1 July 2026 (replaces the February 2025 price list)"),
        ("| Starter | 3.1% + USD 0.30 | USD 0 |", "| Starter | 2.9% + USD 0.30 | USD 0 |"),
        ("| Growth | 2.9% + USD 0.30 | USD 99 |", "| Growth | 2.7% + USD 0.30 | USD 99 |"),
        ("add **1.0%** to the domestic rate.", "add **1.2%** to the domestic rate."),
        ("USD 15 per dispute, returned if the merchant wins the dispute.",
         "USD 20 per dispute, returned if the merchant wins the dispute. The fee rose from USD 15 on 1 July 2026."),
    ],
)

DOCS = [
    dict(
        doc_id="FAQ-001",
        title="Payments and Payouts FAQ",
        doc_type="faq",
        owner_team="tm_sup_payments",
        sensitivity="public",
        version="3.4",
        updated_at="2026-07-03",
        hazards=["split_fact"],
        hazard_notes={
            "split_fact": {
                "sections": ["When will I receive my first payout?", "Why is my payout on hold?"],
                "fact": "First payouts take T+7 for 30 days; changing bank account pauses payouts for 3 business days (separate answer).",
            }
        },
        body="""
**Owner:** Payments Support

## When will I receive my first payout?
For the first 30 days after activation, payouts arrive 7 business days after the payment is captured.
After that, the standard timing of 2 business days applies.

## What time is the daily cut-off?
16:00 UTC. Payments captured later count towards the next business day.

## Why is my payout on hold?
The dashboard shows the reason code. The most common reasons are:
- You changed your payout bank account. Payouts pause for **3 business days** as a fraud control.
- The bank returned a previous payout; check the account details.
- A verification check is open; reply to the email from our risk team.

## How long do I have to refund a payment?
60 days for card payments and 30 days for bank debit payments, under the current refund and chargeback policy.

## A buyer was charged but I see no order. What happened?
Check Payments for an uncaptured authorisation. Uncaptured authorisations expire after 7 days and the buyer's
bank releases the hold.

## Can I get paid in more than one currency?
Yes, on Growth and Enterprise. Add a payout account for each currency you want to receive.
""",
    ),
    dict(
        doc_id="FAQ-002",
        title="Sign-In, SSO and Two-Step Verification FAQ",
        doc_type="faq",
        owner_team="tm_sup_identity",
        sensitivity="public",
        version="2.1",
        updated_at="2026-09-08",
        hazards=["exact_code_or_id"],
        hazard_notes={"exact_code_or_id": {"codes": ["AUTH-1301", "SSO-2402", "SSO-2410"]}},
        body="""
**Owner:** Accounts and Identity Support

## I see AUTH-1301. What do I do?
Your user is locked after 5 failed sign-in attempts. Wait 30 minutes or ask another administrator to unlock you.

## Our whole team gets SSO-2402 when signing in with SSO.
Your identity provider's clock and ours differ by more than 3 minutes. Check the time settings of your identity
provider. If the status page shows an incident, the problem may be on our side.

## What does SSO-2410 mean?
The signing certificate in your SSO configuration expired. Upload new metadata from your identity provider.

## Can we require two-step verification for everyone?
Yes. Settings > Security > Require two-step verification. Users without it are asked to enrol at their next sign-in.

## Which two-step methods are supported?
Authenticator apps, security keys and text message codes. We recommend authenticator apps or security keys.

## How do I add a new team member?
Settings > Team > Invite. Invitations expire after 7 days.
""",
    ),
    dict(
        doc_id="FAQ-003",
        title="Orders, Shipping and Returns FAQ",
        doc_type="faq",
        owner_team="tm_sup_fulfillment",
        sensitivity="public",
        version="2.0",
        updated_at="2026-05-12",
        hazards=[],
        hazard_notes={},
        body="""
**Owner:** Orders and Fulfilment Support

## How quickly are orders sent to the warehouse?
Usually within 2 minutes of payment. If an order waits longer than 30 minutes, it shows a warning and you can retry allocation.

## Can one order ship from two warehouses?
Yes, if split shipments are enabled in Settings > Fulfilment. Otherwise an order waits until one warehouse has every item.

## How often is stock synchronised?
Every 15 minutes, or immediately when you choose Sync now.

## How long do buyers have to send goods back?
30 days from delivery by default. Enterprise merchants can extend this to 90 days.

## Which carriers do you support?
Tracking works for the carriers listed in Settings > Carriers. New carriers are added every quarter.

## A buyer says the parcel has not moved for days.
If tracking has not changed for 48 hours, the shipment is flagged as stale (sooner if a carrier's whole feed is down). Compare with the carrier's own site,
and use Refresh tracking.
""",
    ),
    dict(
        doc_id="FAQ-004",
        title="API and Webhooks FAQ",
        doc_type="faq",
        owner_team="tm_sup_enterprise",
        sensitivity="public",
        version="4.0",
        updated_at="2026-08-20",
        hazards=["exact_code_or_id"],
        hazard_notes={"exact_code_or_id": {"codes": ["GW-0429", "NTF-1402", "PAY-4090", "GW-0410", "Larkspur-Version"]}},
        body="""
**Owner:** Enterprise Support

## What are the API rate limits?
Starter 60, Growth 250 and Enterprise 1,200 requests per second per account, plus 20 per second for search
endpoints. Above the limit you receive `GW-0429`.

## How many times do you retry a webhook?
8 attempts over about 24 hours. After that the delivery shows `NTF-1402` and you can resend it from the dashboard.

## How do I verify a webhook really came from Larkspur?
Check the `Larkspur-Signature` header with the endpoint's signing secret.

## I got PAY-4090. What does it mean?
You reused an idempotency key with a different request body. Use a new key for each new operation.

## How do I pin an API version?
Send the `Larkspur-Version` header, or set the version on the API key. Retired versions return `GW-0410`.

## Is there a sandbox?
Yes. Test-mode keys start with `lk_test_` and never move real money.
""",
    ),
    dict(
        doc_id="FAQ-005",
        title="Invoices and Billing FAQ",
        doc_type="faq",
        owner_team="tm_finance",
        sensitivity="public",
        version="1.6",
        updated_at="2026-03-30",
        hazards=["split_fact"],
        hazard_notes={
            "split_fact": {
                "sections": ["When am I billed?", "What happens if a platform fee payment fails?"],
                "fact": "Platform fee billed on the 1st ('When am I billed?'); after a failed charge there are 3 retries over 10 days, then the account moves to Starter ('What happens...').",
            }
        },
        body="""
**Owner:** Finance and FinOps

## When am I billed?
The monthly platform fee is billed on the 1st of each month for the month ahead. Processing fees are deducted
from payouts, not invoiced.

## Where do I find my invoices?
Settings > Billing > Invoices. Each invoice is available as PDF and CSV.

## Can I change the billing email?
Yes, an administrator can change it under Settings > Billing.

## Do you charge sales tax or VAT on platform fees?
Yes, where required, based on the billing address of the account.

## What happens if a platform fee payment fails?
We retry the charge **3 times over 10 days** and email the billing contact each time. After the third failure
the account moves to the Starter plan until the balance is paid.

## How do I claim a service credit?
Open a billing request within 30 days after the end of the month in which the outage happened.
""",
    ),
    dict(
        doc_id="FAQ-006",
        title="Trust, Privacy and Compliance FAQ",
        doc_type="faq",
        owner_team="tm_security",
        sensitivity="public",
        version="2.2",
        updated_at="2026-04-24",
        hazards=["paraphrase_only"],
        hazard_notes={
            "paraphrase_only": {
                "query_terms": ["GDPR", "delete my data", "right to be forgotten", "PCI"],
                "doc_terms": ["erasure request", "personal information", "card industry security standard"],
            }
        },
        body="""
**Owner:** Security and Compliance

## How do you protect card numbers?
Card numbers are stored only in our card vault, encrypted, and never shown in full to anyone. We are assessed
every year against the card industry security standard at the highest merchant level.

## Can I ask you to erase the personal information you hold about my company's staff?
Yes. An administrator files an erasure request from Settings > Privacy. Staff profiles are erased within 30 days.
Payment records are kept for 7 years because the law requires it, but they are anonymised.

## Where is our information hosted?
In data centres of our infrastructure partner in the region chosen at sign-up: North America or the European Union.

## Do you use sub-processors?
Yes. The current list is on the trust page, and we announce additions 30 days in advance.

## How do I report a security weakness?
Follow the coordinated vulnerability intake process on the trust page.
""",
    ),
    _FEES_2025,
    _FEES_2026,
    dict(
        doc_id="FAQ-009",
        title="Status Page and Incident Communication FAQ",
        doc_type="faq",
        owner_team="tm_sre",
        sensitivity="public",
        version="1.2",
        updated_at="2026-08-31",
        hazards=[],
        hazard_notes={},
        body="""
**Owner:** Site Reliability

## Where can I see if Larkspur is having problems?
On the status page. You can subscribe to updates by email or webhook.

## How quickly do you post about an incident?
For major incidents, within 30 minutes of declaring them. Updates follow at least every hour until resolution.

## Do you publish incident reports?
Yes. For major incidents we publish a report within 5 business days, with the cause and what we are changing.

## How do I know about planned maintenance?
Planned maintenance is announced on the status page at least 72 hours ahead.

## The status page is green but I see errors.
Open a ticket with three example request IDs. Problems affecting only some accounts may not show on the status page.
""",
    ),
    dict(
        doc_id="FAQ-010",
        title="Data Export and Account Closure FAQ",
        doc_type="faq",
        owner_team="tm_sup_identity",
        sensitivity="public",
        version="1.0",
        updated_at="2026-01-14",
        hazards=["split_fact"],
        hazard_notes={
            "split_fact": {
                "sections": ["How do I export my data?", "What happens after I close my account?"],
                "fact": "Exports are emailed as a link valid for 7 days; after closure, data can no longer be exported and staff profiles are deleted after 30 days.",
            }
        },
        body="""
**Owner:** Accounts and Identity Support

## How do I export my data?
Settings > Privacy > Export. Choose payments, orders, customers or everything. When the export is ready we
email the administrator a download link that is valid for **7 days**.

## How big can an export be?
Exports over 2 GB are split into several files.

## How do I close my account?
The account owner chooses Settings > Account > Close account. Open disputes, a negative balance or pending
payouts must be settled first.

## What happens after I close my account?
- You can no longer sign in or export data, so export first.
- Staff user profiles are deleted after **30 days**.
- Payment and payout records are kept for 7 years, anonymised, as legally required.
""",
    ),
    dict(
        doc_id="FAQ-011",
        title="Enterprise Onboarding FAQ",
        doc_type="faq",
        owner_team="tm_sup_enterprise",
        sensitivity="public",
        version="1.3",
        updated_at="2026-06-17",
        hazards=[],
        hazard_notes={},
        body="""
**Owner:** Enterprise Support

## How long does onboarding take?
Typically 4 to 6 weeks: one week for contract and verification, then integration and a go-live review.

## Do we get a named contact?
Yes. Every Enterprise account has a technical account manager and 24x7 support for P1 and P2 issues.

## Can we have a higher rate limit?
Enterprise accounts start at 1,200 requests per second. Higher limits are agreed in the order form.

## Can we settle daily?
Yes, with the daily settlement add-on (T+1, cut-off 14:00 UTC).

## Can we extend the window for buyers to send goods back?
Yes, up to 90 days.

## What does go-live review cover?
Webhook handling, idempotency keys, error handling for decline codes, and a test payout to your bank account.
""",
    ),
    # ------------------------------------------------------------------ internal
    dict(
        doc_id="FAQ-012",
        title="Support Agent Tooling FAQ",
        doc_type="faq",
        owner_team="tm_sup_enterprise",
        sensitivity="internal",
        version="2.5",
        updated_at="2026-10-27",
        hazards=["exact_code_or_id"],
        hazard_notes={"exact_code_or_id": {"codes": ["auth-check-failed", "FIN-APPROVE", "#inc-support-sync"]}},
        body="""
**Owner:** Enterprise Support · **Audience:** support agents

## What can I do in Atlas Console?
Look up merchants by merchant ID (`CUS-` plus five digits, as shown on tickets), view payments, orders and payouts, unlock users,
retry order allocation, cancel up to 50 orders and post goodwill credits within your approval limit.

## What can I not do in Atlas Console?
Change payout bank accounts, edit ledger entries, issue refunds on a merchant's behalf, or see full card numbers.

## Why can I not see a ticket from another team?
Tickets are visible only to the support team that owns them. Ask the other team's lead to transfer the ticket
if the merchant contacted the wrong team.

## Which tags trigger automation?
- `auth-check-failed`: routes the ticket to the account takeover desk (part of the Security desk).
- `incident-linked`: adds the ticket to the open incident's customer list.
- `goodwill`: adds the ticket to the monthly goodwill report for Finance.

## Where do I follow an incident?
In `#inc-support-sync`. The communications lead posts customer-facing wording there.

## Where do large goodwill requests go?
To the FIN-APPROVE queue, for amounts above USD 2,000.
""",
    ),
    dict(
        doc_id="FAQ-013",
        title="Corporate Card and Spending FAQ",
        doc_type="faq",
        owner_team="tm_finance",
        sensitivity="internal",
        version="1.4",
        updated_at="2026-05-05",
        hazards=["split_fact"],
        hazard_notes={
            "split_fact": {
                "sections": ["What is my card limit?", "What if I lose my receipt?"],
                "fact": "Monthly limits are USD 3,000 (staff) and USD 10,000 (managers); a missing receipt needs a signed declaration, at most twice per year.",
            }
        },
        body="""
**Owner:** Finance and FinOps · **Audience:** all employees

## Who gets a corporate card?
Employees who travel or buy software for their team at least monthly, with their manager's approval.

## What is my card limit?
USD 3,000 per month for staff and USD 10,000 per month for people managers. Limits can be raised for a
specific trip through the finance portal.

## What can I not buy with it?
Personal purchases, cash withdrawals, gift cards and any software subscription without an approved purchase request.

## How fast must I submit receipts?
Within 10 days of the card transaction, in the finance portal.

## What if I lose my receipt?
Submit a signed missing-receipt declaration. It may be used at most **twice per year**; after that the
amount is deducted from salary.

## Do cloud subscriptions go on the card?
No. Cloud and SaaS spending always needs a purchase order.
""",
    ),
    dict(
        doc_id="FAQ-014",
        title="Error Code Quick Reference for Support",
        doc_type="faq",
        owner_team="tm_sup_payments",
        sensitivity="internal",
        version="5.1",
        updated_at="2026-12-04",
        hazards=["exact_code_or_id", "whole_table"],
        hazard_notes={
            "exact_code_or_id": {"codes": ["PAY-4107", "PYO-6012", "LDG-2207", "ORD-5133", "RET-9101", "MFA-3301", "UPR-0904", "SRX-3008"]},
            "whole_table": {"section": "Codes merchants ask about", "min_rows": 18},
        },
        body="""
**Owner:** Payments Support (maintained for all support teams) · **Audience:** support agents

## How do I use this page?
Search the code from the merchant's screenshot. The table gives the owning support team and engineering
queue, and whether the merchant can fix the problem alone.

## Codes merchants ask about
| Code | Meaning | Merchant can fix alone? | Support team | Escalation queue |
|---|---|---|---|---|
| PAY-4021 | Insufficient funds | Buyer issue | Payments Support | none |
| PAY-4025 | Blocked by fraud screening | No | Payments Support | ESC-PAY |
| PAY-4090 | Idempotency key conflict | Yes | Enterprise Support | none |
| PAY-4107 | Refund window closed | No | Payments Support | none (goodwill only) |
| PAY-5031 | Acquirer timeout | Retry | Payments Support | ESC-PAY if above 2% |
| PYO-6012 | Payout on hold | Sometimes | Payments Support | ESC-PAY |
| LDG-2207 | Ledger balance mismatch (internal) | No | Payments Support | ESC-PAY |
| INV-3104 | Invoice PDF render failed | Yes | Payments Support | none |
| INV-3110 | Tax region missing | Yes | Payments Support | none |
| AUTH-1107 | Invalid or expired API key | Yes | Accounts and Identity Support | none |
| AUTH-1301 | User locked | Yes, after 30 min | Accounts and Identity Support | none |
| AUTH-1302 | Repeated lock | No | Accounts and Identity Support | none |
| SSO-2402 | SAML clock skew | Usually | Accounts and Identity Support | ESC-IDN if many accounts |
| MFA-3301 | Text message provider throttled | No | Accounts and Identity Support | ESC-IDN |
| UPR-0904 | Email already used by another user | Yes | Accounts and Identity Support | none |
| ORD-5120 | Allocation timeout | Usually | Orders and Fulfilment Support | ESC-FUL after 2 h |
| ORD-5133 | Duplicate order suspected | No | Orders and Fulfilment Support | ESC-FUL |
| INVS-8802 | SKU mapping missing | Yes | Orders and Fulfilment Support | none |
| SHP-6611 | Tracking stale | Sometimes | Orders and Fulfilment Support | ESC-FUL |
| RET-9101 | Return window expired | No | Orders and Fulfilment Support | none |
| GW-0429 | Rate limited | Yes | Enterprise Support | none |
| NTF-1402 | Webhook retries exhausted | Yes | Enterprise Support | ESC-PLT if our side |
| SRX-3008 | Search index lag (internal) | No | Enterprise Support | ESC-PLT |

## Which codes should I never quote to a merchant?
Internal codes such as `LDG-2207` and `SRX-3008`. Describe the effect instead ("balances are being checked").

## A code is not in this table.
Ask in the support leads channel and add the code here once confirmed.
""",
    ),
    dict(
        doc_id="FAQ-015",
        title="De-escalating Tense Conversations: Questions From Agents",
        doc_type="faq",
        owner_team="tm_sup_enterprise",
        sensitivity="internal",
        version="1.1",
        updated_at="2026-09-29",
        hazards=["paraphrase_only"],
        hazard_notes={
            "paraphrase_only": {
                "query_terms": ["angry customer", "abusive caller", "threatens to leave", "complaint"],
                "doc_terms": ["tense conversation", "hostile language", "signals intent to move to a competitor", "formal grievance"],
            }
        },
        body="""
**Owner:** Enterprise Support · **Audience:** support agents

## A merchant uses hostile language. May I end the conversation?
Yes, after one warning. Say that you want to help and will continue when the conversation stays respectful.
If it continues, end it, tag the ticket `conduct`, and tell your team lead the same day.

## The merchant signals intent to move to a competitor.
Do not offer discounts or credits to retain them. Acknowledge the frustration, fix what you can, and add the
technical account manager (Enterprise) or the team lead (other plans) to the ticket.

## The merchant wants to lodge a formal grievance.
Explain that a team lead will reply within 2 business days, and route the ticket to the lead queue with
the tag `grievance`. Never argue about whether a grievance is justified.

## The merchant asks to speak to someone more senior.
Offer a call with your team lead within 1 business day. Do not transfer live calls without the lead's agreement.

## The merchant blames an outage that is still open.
Confirm the incident if it is on the status page, share only the wording from the communications lead, and
promise the next update time rather than a resolution time.
""",
    ),
]
