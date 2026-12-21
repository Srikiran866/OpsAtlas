"""Runbooks (40): 16 public, 6 internal, 18 restricted.

RB-001..RB-022 (public + internal) live here; restricted runbooks are in content_runbooks_restricted.py.
Public runbooks are customer-facing troubleshooting guides published to the help center.
"""
from corpus_lib import derive
from content_runbooks_restricted import DOCS as _RESTRICTED

_RATE_V1 = dict(
    doc_id="RB-006",
    title="Handling API Rate Limit Errors (GW-0429)",
    doc_type="runbook",
    owner_team="tm_eng_platform",
    sensitivity="public",
    version="1.0",
    updated_at="2025-04-08",
    hazards=["near_duplicate_version", "exact_code_or_id", "whole_table"],
    hazard_notes={
        "near_duplicate_version": {
            "pair": "RB-007",
            "differs": "limits Starter 50/Growth 200/Enterprise 1000 rps (v1) vs 60/250/1200 (v2); v2 adds a 20 rps search limit and Retry-After cap of 30 s",
        },
        "exact_code_or_id": {"codes": ["GW-0429", "X-RateLimit-Remaining"]},
        "whole_table": {"section": "Limits per plan", "min_rows": 3},
    },
    body="""
**Owner:** Platform Engineering · **Applies to:** merchant API via api-gateway

## Symptom
Requests fail with HTTP 429 and the body `{"error": {"code": "GW-0429", "type": "rate_limited"}}`.

## Limits per plan
| Plan | Sustained limit (requests per second) | Burst allowance |
|---|---|---|
| Starter | 50 | 2x for up to 5 seconds |
| Growth | 200 | 2x for up to 5 seconds |
| Enterprise | 1000 | 2x for up to 10 seconds |

Limits apply per account, summed over all API keys of that account.

## Reading the headers
- `X-RateLimit-Limit`: the sustained limit for the account.
- `X-RateLimit-Remaining`: requests left in the current one-second window.
- `Retry-After`: seconds to wait before retrying.

## Steps for the integrator
1. Honour `Retry-After`. Never retry a 429 immediately.
2. Use exponential backoff with jitter for repeated 429s (start at 1 s, double, cap at 32 s).
3. Spread batch jobs: replace parallel bursts with a queue that sends at 80% of the plan limit.
4. Cache read responses such as product and customer lookups for at least 60 seconds.

## When to contact support
If 429s appear while `X-RateLimit-Remaining` is above zero, collect three request IDs
(`req_...`) and open a ticket; this points to a gateway problem rather than a limit.
""",
)

_RATE_V2 = derive(
    _RATE_V1,
    doc_id="RB-007",
    version="2.0",
    updated_at="2026-08-19",
    hazard_notes={
        "near_duplicate_version": {
            "pair": "RB-006",
            "differs": "limits 60/250/1200 rps (v2) vs 50/200/1000 (v1); v2 adds search endpoint limit 20 rps and Retry-After cap 30 s",
        },
        "exact_code_or_id": {"codes": ["GW-0429", "X-RateLimit-Remaining"]},
        "whole_table": {"section": "Limits per plan", "min_rows": 3},
    },
    replace=[
        ("**Owner:** Platform Engineering · **Applies to:**", "**Owner:** Platform Engineering · **Replaces:** version 1.0 of 2025-04-08 · **Applies to:**"),
        ("| Starter | 50 |", "| Starter | 60 |"),
        ("| Growth | 200 |", "| Growth | 250 |"),
        ("| Enterprise | 1000 |", "| Enterprise | 1200 |"),
        ("Limits apply per account, summed over all API keys of that account.",
         "Limits apply per account, summed over all API keys of that account.\n"
         "Search endpoints (`/v1/search/*`) have a separate limit of **20 requests per second** on every plan."),
        ("- `Retry-After`: seconds to wait before retrying.", "- `Retry-After`: seconds to wait before retrying (never more than 30)."),
    ],
)

_PUBLIC_INTERNAL = [
    dict(
        doc_id="RB-001",
        title="Troubleshooting Webhook Delivery Failures",
        doc_type="runbook",
        owner_team="tm_sup_enterprise",
        sensitivity="public",
        version="2.1",
        updated_at="2026-04-02",
        hazards=["exact_code_or_id", "split_fact"],
        hazard_notes={
            "exact_code_or_id": {"codes": ["NTF-1402", "Larkspur-Signature", "whsec_"]},
            "split_fact": {
                "sections": ["How retries work", "Automatic endpoint disabling"],
                "fact": "8 attempts over 24 hours ('How retries work'); the endpoint is disabled after 3 consecutive days of exhausted deliveries ('Automatic endpoint disabling').",
            },
        },
        body="""
**Owner:** Enterprise Support · **Service:** notification-service

## Symptoms
- Events are missing in your system, or arrive late.
- The dashboard shows deliveries with status `failed` and error `NTF-1402 webhook_retries_exhausted`.

## How retries work
A delivery succeeds when your endpoint returns any 2xx status within **10 seconds**. Otherwise we
retry with backoff: after 1 minute, 5 minutes, 15 minutes, 1 hour, 3 hours, 6 hours and 12 hours.
That is **8 attempts over about 24 hours** in total. After the last failure the delivery is marked `NTF-1402`.

## Checklist
1. Open Developers > Webhooks > the endpoint, and read the last response code we received.
2. `4xx` from your side: check that the route exists and that your firewall allows our egress range.
3. `5xx` or timeout: your handler is too slow. Acknowledge first, then process asynchronously.
4. Signature failures in your logs: verify the `Larkspur-Signature` header with the endpoint secret
   (it starts with `whsec_`). Each endpoint has its own secret; rotating it invalidates the old one after 24 hours.
5. After fixing, select the failed deliveries and choose **Resend**. Resends keep the original event ID.

## Automatic endpoint disabling
If every delivery to an endpoint ends in `NTF-1402` for **3 consecutive days**, the endpoint is disabled
and the account owner receives an email. Re-enable it from the dashboard after fixing the cause.

## Ordering and duplicates
Events can arrive out of order and, rarely, more than once. Use the event `id` to de-duplicate and the
`created` timestamp to order.
""",
    ),
    dict(
        doc_id="RB-002",
        title="Rotating Merchant API Keys",
        doc_type="runbook",
        owner_team="tm_sup_identity",
        sensitivity="public",
        version="1.3",
        updated_at="2026-01-22",
        hazards=["exact_code_or_id"],
        hazard_notes={"exact_code_or_id": {"codes": ["lk_live_", "lk_test_", "AUTH-1107"]}},
        body="""
**Owner:** Accounts and Identity Support · **Service:** auth-service

## When to rotate
- At least every 12 months.
- Immediately if a key may have been exposed (for example committed to a code repository).
- When a person with access to the key leaves your company.

## Key format
Live keys start with `lk_live_`, test keys with `lk_test_`. Only administrators can create or roll keys.

## Rolling rotation (no downtime)
1. Go to Developers > API keys and choose **Roll key** on the key you want to replace.
2. Choose how long the old key stays valid: immediately, 24 hours (default) or up to 7 days.
3. Copy the new key. It is shown **once**.
4. Deploy the new key to every system that uses the old one.
5. Watch the "last used" column of the old key. When it stops changing, choose **Expire now**.

## Emergency rotation (suspected exposure)
1. Choose **Roll key** with "expire immediately".
2. Review Developers > Logs for requests from unfamiliar IP addresses in the last 30 days.
3. Contact support if you see payment or payout changes you did not make.

## Errors after rotating
Requests signed with an expired key fail with `AUTH-1107 invalid_api_key`. Make sure no
scheduled job still uses the old key.
""",
    ),
    dict(
        doc_id="RB-003",
        title="Resolving Card Decline Codes at Checkout",
        doc_type="runbook",
        owner_team="tm_sup_payments",
        sensitivity="public",
        version="3.0",
        updated_at="2026-05-06",
        hazards=["exact_code_or_id", "whole_table"],
        hazard_notes={
            "exact_code_or_id": {"codes": ["PAY-4021", "PAY-4022", "PAY-4023", "PAY-4024", "PAY-4025", "PAY-4026", "PAY-5031"]},
            "whole_table": {"section": "Decline code reference", "min_rows": 7},
        },
        body="""
**Owner:** Payments Support · **Service:** payments-api

## How to find the code
Every declined payment shows a Larkspur decline code in the dashboard (Payments > the payment >
Timeline) and in the API field `last_error.code`.

## Decline code reference
| Code | Meaning | Retry? | What to tell the buyer |
|---|---|---|---|
| PAY-4021 | Insufficient funds | Not with the same card today | Use another card or payment method. |
| PAY-4022 | Do not honour (issuer refused, no reason given) | No | Contact your bank, or use another card. |
| PAY-4023 | Card expired | No | Check the expiry date or use another card. |
| PAY-4024 | Security code (CVC) incorrect | Yes, after correcting | Re-enter the 3 or 4 digit code. |
| PAY-4025 | Blocked by fraud screening | No | Do not suggest a retry; see below. |
| PAY-4026 | Too many attempts on this card | After 24 hours | Wait or use another card. |
| PAY-5031 | Acquirer did not respond in time | Yes, with the same idempotency key | Ask the buyer to try again in a minute. |

## Fraud screening declines (PAY-4025)
Do not share scoring details with the buyer. If a merchant believes legitimate buyers are blocked,
the merchant can request a review with three example payment IDs.

## Spikes of the same code
A sudden rise in one code across many merchants usually means an upstream problem. Check the
status page before troubleshooting an individual merchant's integration.
""",
    ),
    dict(
        doc_id="RB-004",
        title="Fixing SAML Single Sign-On Errors",
        doc_type="runbook",
        owner_team="tm_sup_identity",
        sensitivity="public",
        version="2.0",
        updated_at="2026-02-17",
        hazards=["exact_code_or_id", "split_fact"],
        hazard_notes={
            "exact_code_or_id": {"codes": ["SSO-2402", "SSO-2410", "SSO-2415"]},
            "split_fact": {
                "sections": ["SSO-2402: assertion outside the allowed time window", "Before you start"],
                "fact": "Clock skew tolerance is 180 seconds (SSO-2402 section); the fallback 'break-glass' password login is only available to the account owner (Before you start).",
            },
        },
        body="""
**Owner:** Accounts and Identity Support · **Service:** sso-gateway

## Before you start
- SSO settings can only be changed by an administrator.
- While SSO is enforced, only the **account owner** can still sign in with a password, as a fallback
  if the identity provider breaks. Keep that login working.

## SSO-2402: assertion outside the allowed time window
The SAML assertion's `NotBefore` or `NotOnOrAfter` time does not match our clock. We accept a skew
of at most **180 seconds**.
1. Check that the identity provider's servers synchronise time with a reliable time source.
2. Make sure the assertion lifetime is at least 5 minutes.
3. Try again; no change on the Larkspur side is needed.

## SSO-2410: identity provider certificate expired
The signing certificate in the metadata we hold has expired.
1. Download fresh metadata from your identity provider.
2. Upload it under Settings > Security > Single sign-on > Update metadata.
3. Upload the new certificate **before** the old one expires; both can be active for 14 days.

## SSO-2415: user not provisioned
The person authenticated but has no Larkspur user. Invite them, or enable just-in-time provisioning
and map the `role` attribute.
""",
    ),
    dict(
        doc_id="RB-005",
        title="Reconciling a Payout With the Payments Behind It",
        doc_type="runbook",
        owner_team="tm_sup_payments",
        sensitivity="public",
        version="1.5",
        updated_at="2026-03-12",
        hazards=["split_fact", "whole_table"],
        hazard_notes={
            "split_fact": {
                "sections": ["The payout formula", "Currency conversion"],
                "fact": "The payout formula is in one section; the conversion fee of 1.0% applied when payout and settlement currencies differ is only under 'Currency conversion'.",
            },
            "whole_table": {"section": "Payout report columns", "min_rows": 6},
        },
        body="""
**Owner:** Payments Support · **Services:** payout-scheduler, ledger-service

## When to use this
A merchant says a payout is smaller or larger than expected.

## The payout formula
Payout = captured payments − refunds − processing fees − disputed amounts and dispute fees
− reserve withheld + reserve released + adjustments.

## Payout report columns
| Column | Meaning |
|---|---|
| `gross` | Sum of payments captured in the payout window |
| `refunds` | Refunds issued in the window (negative) |
| `fees` | Processing fees (negative) |
| `disputes` | Disputed amounts and dispute fees (negative) |
| `reserve_held` | Amount moved into reserve (negative) |
| `reserve_released` | Reserve returned (positive), shown as `RESERVE_RELEASE` lines |
| `adjustments` | Manual credits or debits, each with a reason |
| `net` | Amount sent to the bank |

## Steps
1. Download the payout report (Balances > Payouts > the payout > Export).
2. Check that `gross + refunds + fees + disputes + reserve_held + reserve_released + adjustments = net`.
3. If the sum matches, explain the largest negative column to the merchant.
4. If it does not match, open an internal ticket to Payments Engineering with the payout ID (`po_...`).

## Currency conversion
If the payout currency differs from the settlement currency, a conversion fee of **1.0%** is taken
from `net` after all other lines, and the payout arrives one business day later.
""",
    ),
    _RATE_V1,
    _RATE_V2,
    dict(
        doc_id="RB-008",
        title="Orders Stuck in PENDING_ALLOCATION (ORD-5120)",
        doc_type="runbook",
        owner_team="tm_sup_fulfillment",
        sensitivity="public",
        version="1.2",
        updated_at="2026-06-23",
        hazards=["exact_code_or_id"],
        hazard_notes={"exact_code_or_id": {"codes": ["ORD-5120", "PENDING_ALLOCATION", "INVS-8810"]}},
        body="""
**Owner:** Orders and Fulfilment Support · **Services:** order-service, inventory-sync

## What the status means
An order in `PENDING_ALLOCATION` has been paid but not yet assigned to a warehouse. Normally this
takes under 2 minutes. After **30 minutes** the order shows warning `ORD-5120 allocation_timeout`.

## Common causes
1. Stock levels are out of date because inventory sync is behind (`INVS-8810 sync_lag`).
2. No warehouse has every item, and split shipments are disabled for the store.
3. The shipping address could not be validated.

## Steps
1. Open the order and read the allocation note under Timeline.
2. If the note mentions sync lag, wait for the next sync (every 15 minutes) and choose **Retry allocation**.
3. If no warehouse has all items, either enable split shipments (Settings > Fulfilment) or edit the order.
4. If the address failed validation, correct it; allocation retries automatically.
5. If an order is still stuck **2 hours** after a retry, contact support with the order number.

## What not to do
Do not cancel and recreate the order to unstick it. That captures the payment a second time.
""",
    ),
    dict(
        doc_id="RB-009",
        title="Reverse Logistics Authorisation for Merchants",
        doc_type="runbook",
        owner_team="tm_sup_fulfillment",
        sensitivity="public",
        version="2.0",
        updated_at="2026-04-28",
        hazards=["paraphrase_only", "exact_code_or_id"],
        hazard_notes={
            "paraphrase_only": {
                "query_terms": ["return", "refund", "send back", "RMA number"],
                "doc_terms": ["reverse logistics authorisation", "inbound consignment", "credit to the buyer"],
            },
            "exact_code_or_id": {"codes": ["RET-9101", "RLA-"]},
        },
        body="""
**Owner:** Orders and Fulfilment Support

## What a reverse logistics authorisation is
Before goods travel from a buyer to a merchant's warehouse, the merchant issues a reverse logistics
authorisation. It has an identifier starting with `RLA-` that must be printed on the inbound consignment.

## Eligibility window
- The default window is **30 days** from the delivery date recorded by the carrier.
- Enterprise merchants may configure up to **90 days** in Settings > Fulfilment > Reverse logistics.
- Outside the window, the request is rejected with `RET-9101 authorisation_window_expired`.

## Issuing an authorisation
1. Open the order and choose **Authorise reverse shipment**.
2. Select the lines and quantities in the reverse shipment, and a reason.
3. Choose who pays carriage: merchant-paid label, or buyer arranges carriage.
4. Give the buyer the label and the `RLA-` identifier.

## When the consignment arrives
1. Warehouse staff scan the `RLA-` identifier and grade each item: resaleable, damaged or missing.
2. The merchant decides the credit to the buyer per line. Credit to the buyer is issued from the
   original payment and follows the payment policy windows.
3. Resaleable items re-enter available stock at the next inventory sync.
""",
    ),
    dict(
        doc_id="RB-010",
        title="Recovering Two-Step Sign-In for Merchant Administrators",
        doc_type="runbook",
        owner_team="tm_sup_identity",
        sensitivity="public",
        version="1.4",
        updated_at="2026-05-19",
        hazards=["split_fact"],
        hazard_notes={
            "split_fact": {
                "sections": ["Option 1: recovery codes", "Option 3: assisted reset by support"],
                "fact": "Recovery codes (10 single-use codes) are in option 1; the 24-hour cooling period after an assisted reset is only in option 3.",
            }
        },
        body="""
**Owner:** Accounts and Identity Support · **Services:** auth-service, mfa-sender

## Who this is for
Administrators who lost the phone or authenticator app used for two-step sign-in.

## Option 1: recovery codes
At enrolment you received **10 single-use recovery codes**. Enter one instead of the six-digit code.
After signing in, generate a new set; the old unused codes stop working.

## Option 2: another administrator
Another administrator of the same account can reset your two-step settings under Settings > Team.
You will be asked to enrol again at your next sign-in.

## Option 3: assisted reset by support
If you are the only administrator and have no recovery codes:
1. Open a ticket from the sign-in page link "Can't access your authenticator?".
2. Support verifies your identity using details about the account.
3. After the reset there is a **24-hour cooling period** before payout settings or API keys can be changed.

## Codes arrive late or not at all
Text-message codes expire after 10 minutes. If they keep arriving late, switch to an authenticator app.
""",
    ),
    dict(
        doc_id="RB-011",
        title="Fixing Inventory Sync Mapping Errors (INVS-8802)",
        doc_type="runbook",
        owner_team="tm_sup_fulfillment",
        sensitivity="public",
        version="1.1",
        updated_at="2025-12-03",
        hazards=["exact_code_or_id"],
        hazard_notes={"exact_code_or_id": {"codes": ["INVS-8802", "INVS-8810", "sku_map.csv"]}},
        body="""
**Owner:** Orders and Fulfilment Support · **Service:** inventory-sync

## Symptom
Products show zero stock or "not mapped" in the catalogue, and the sync log shows
`INVS-8802 sku_mapping_missing` for one or more SKUs.

## Why it happens
Inventory sync matches warehouse SKUs to catalogue products through a mapping table. New products,
renamed SKUs and SKUs with leading zeros removed by a spreadsheet are the usual reasons for a missing mapping.

## Steps
1. Go to Catalogue > Inventory sync > Errors and export the list of unmapped SKUs.
2. Download the current mapping file `sku_map.csv`.
3. Add a row for each unmapped SKU: `warehouse_sku,product_id`. Keep SKUs as text so leading zeros survive.
4. Upload the file. Validation rejects the whole file if any row references an unknown product.
5. Run **Sync now**. Errors should clear within one sync cycle (15 minutes).

## Related warning
`INVS-8810 sync_lag` means the sync is running behind, not that mappings are wrong. It clears by itself
unless it lasts more than an hour.
""",
    ),
    dict(
        doc_id="RB-012",
        title="Shipment Tracking Not Updating",
        doc_type="runbook",
        owner_team="tm_sup_fulfillment",
        sensitivity="public",
        version="1.3",
        updated_at="2026-09-21",
        hazards=["exact_code_or_id"],
        hazard_notes={"exact_code_or_id": {"codes": ["SHP-6611", "SHP-6604"]}},
        body="""
**Owner:** Orders and Fulfilment Support · **Service:** shipping-tracker

## Symptom
A shipment's tracking status has not changed for more than **48 hours**. The shipment shows the
flag `SHP-6611 tracking_stale`. When a whole carrier feed is down, the flag is raised for that carrier's
open shipments as soon as the feed outage is detected, without waiting 48 hours.

## Steps
1. Check the carrier's own tracking page with the tracking number. If the carrier also shows no
   movement, the parcel is genuinely delayed; tell the buyer and wait 2 more business days.
2. If the carrier shows newer events than Larkspur does, choose **Refresh tracking** on the shipment.
3. If refresh fails, check whether the carrier account connection shows `SHP-6604 webhook_signature_mismatch`
   under Settings > Carriers. That means the carrier webhook secret changed; reconnect the carrier account.
4. If tracking is still stale after reconnecting, open a ticket with three affected tracking numbers.

## Buyer notifications
Buyers get no "in transit" emails while tracking is stale. Once tracking resumes, only the latest
status is emailed, not every missed event.
""",
    ),
    dict(
        doc_id="RB-013",
        title="Invoice PDF and Tax Region Errors",
        doc_type="runbook",
        owner_team="tm_sup_payments",
        sensitivity="public",
        version="1.0",
        updated_at="2026-07-30",
        hazards=["exact_code_or_id"],
        hazard_notes={"exact_code_or_id": {"codes": ["INV-3104", "INV-3110"]}},
        body="""
**Owner:** Payments Support · **Service:** invoice-worker

## INV-3104: invoice PDF could not be rendered
Usually caused by a logo file that is too large or in an unsupported format.
1. Check Settings > Branding: the logo must be PNG or SVG and under 512 KB.
2. Remove emoji from custom invoice footer text; the PDF font cannot render them.
3. Choose **Regenerate PDF** on the invoice.

## INV-3110: tax region missing
The invoice cannot be finalised because the buyer's address has no tax region.
1. Edit the buyer's billing address and make sure the postal code and country are filled.
2. For countries where we apply regional tax, the state or province is also required.
3. Finalise the invoice again. Draft invoices are kept for 30 days.

## If neither applies
Collect the invoice ID (`in_...`) and open a ticket. Do not send buyers a manually edited PDF,
because the invoice number must match our records.
""",
    ),
    dict(
        doc_id="RB-014",
        title="Safely Retrying Payment Requests With Idempotency Keys",
        doc_type="runbook",
        owner_team="tm_eng_payments",
        sensitivity="public",
        version="1.2",
        updated_at="2026-01-30",
        hazards=["exact_code_or_id", "paraphrase_only"],
        hazard_notes={
            "exact_code_or_id": {"codes": ["PAY-4090", "Idempotency-Key"]},
            "paraphrase_only": {
                "query_terms": ["charged twice", "double charge", "duplicate payment"],
                "doc_terms": ["applied more than once", "repeat execution"],
            },
        },
        body="""
**Owner:** Payments Engineering · **Service:** payments-api

## Why it matters
Networks fail. If a request times out you cannot know whether it reached us. Sending it again without
protection risks the same operation being applied more than once.

## How it works
Send an `Idempotency-Key` header (any unique string up to 255 characters, we suggest a UUID) with every
POST request. If we receive the same key again within **24 hours**, we return the stored result of
the first request instead of performing it again.

## PAY-4090: key reused with different parameters
If the same key arrives with a different body, the request fails with `PAY-4090 idempotency_key_conflict`.
1. Generate a new key per logical operation, not per HTTP attempt.
2. Retries of the same operation must reuse the key and send an identical body.
3. Never derive the key from a timestamp alone.

## Retrying after timeouts
Retry with the same key after 1, 2 and 4 seconds. Payment requests that ended in `PAY-5031` are safe to
retry this way, because repeat execution is prevented by the key.
""",
    ),
    dict(
        doc_id="RB-015",
        title="Unlocking Locked User Accounts (AUTH-1301)",
        doc_type="runbook",
        owner_team="tm_sup_identity",
        sensitivity="public",
        version="1.1",
        updated_at="2026-03-25",
        hazards=["exact_code_or_id"],
        hazard_notes={"exact_code_or_id": {"codes": ["AUTH-1301", "AUTH-1302"]}},
        body="""
**Owner:** Accounts and Identity Support · **Service:** auth-service

## Why accounts lock
After **5 failed sign-in attempts within 15 minutes**, the user is locked and sees
`AUTH-1301 account_locked`. The lock lifts by itself after **30 minutes**.

## Unlock options
1. Wait 30 minutes and use **Forgot password** if unsure of the password.
2. An administrator of the same account can unlock a user under Settings > Team > the user > Unlock.
3. If the locked user is the only administrator, contact support. Support confirms identity before unlocking.

## Repeated lockouts
If a user is locked again within 24 hours, the second lock shows `AUTH-1302 account_locked_repeat` and
does not lift automatically. This often means a script or old device is retrying a stale password.
Ask the user to sign out on all devices and review the sign-in history for unknown locations.
""",
    ),
    dict(
        doc_id="RB-016",
        title="Accepting Payments in a New Currency",
        doc_type="runbook",
        owner_team="tm_sup_payments",
        sensitivity="public",
        version="1.0",
        updated_at="2025-09-15",
        hazards=[],
        hazard_notes={},
        body="""
**Owner:** Payments Support · **Service:** payments-api

## Before enabling
- The merchant's plan must be Growth or Enterprise.
- A payout account in the new currency is optional; without one, funds are converted to the default payout currency.

## Steps
1. Settings > Payments > Currencies > **Add currency**.
2. Choose whether prices are converted automatically or set manually per product.
3. Test a payment in test mode with a `lk_test_` key in the new currency.
4. Turn the currency on for live checkout.

## After enabling
Reports show amounts in both the presentment currency and the settlement currency. Refunds are
always made in the presentment currency of the original payment.
""",
    ),
    # ------------------------------------------------------------------ internal
    dict(
        doc_id="RB-017",
        title="Support Escalation Matrix and Paging Engineering",
        doc_type="runbook",
        owner_team="tm_sup_enterprise",
        sensitivity="internal",
        version="4.2",
        updated_at="2026-10-14",
        hazards=["whole_table", "exact_code_or_id"],
        hazard_notes={
            "whole_table": {"section": "Escalation matrix", "min_rows": 8},
            "exact_code_or_id": {"codes": ["#inc-support-sync", "ESC-PAY", "ESC-IDN", "ESC-FUL", "ESC-PLT"]},
        },
        body="""
**Owner:** Enterprise Support (for all four support teams) · **Audience:** support agents and team leads

## When to escalate
Escalate when the issue needs a code, data or configuration change that support cannot make, or when
several merchants report the same symptom within 30 minutes.

## Escalation matrix
| Symptom area | Engineering queue | Pages on-call? | Agent may page directly for | Expected engineering response |
|---|---|---|---|---|
| Payments, refunds, disputes | ESC-PAY (Payments Engineering) | Yes | P1 only | 15 min (P1), 4 h (P2) |
| Payouts, ledger balances | ESC-PAY (Payments Engineering) | Yes | P1 only | 15 min (P1), 4 h (P2) |
| Sign-in, SSO, MFA, API keys | ESC-IDN (Identity Engineering) | Yes | P1 only | 15 min (P1), 4 h (P2) |
| Orders, inventory, shipping, returns | ESC-FUL (Fulfilment Engineering) | Yes | P1 only | 30 min (P1), 1 business day (P2) |
| API gateway, webhooks, search | ESC-PLT (Platform Engineering) | Yes | P1 only | 15 min (P1), 4 h (P2) |
| Reporting and exports | ESC-PLT (Platform Engineering) | No | Never | 2 business days |
| Suspected security issue | Security desk | Yes | Always | 15 min |
| Platform-wide outage | SRE incident bridge | Yes | Always, after checking the status page | 5 min |

## How to page
1. Create the escalation from the ticket with **Escalate > Engineering** and pick the queue.
2. For P1, tick **Page on-call**. Include the merchant ID, three example object IDs and the start time.
3. Post the escalation link in `#inc-support-sync` if an incident is already open.

## Team lead approval
P2 escalations to ESC-PAY and ESC-IDN need a team lead's approval in the ticket before submission.
Agents on the Enterprise team may escalate P2 directly for Enterprise-plan merchants.

## After escalation
Support stays the owner of the conversation with the merchant. Update the merchant at least every
2 hours for P1 and every business day for P2, even when there is no news.

## What a good escalation contains
Engineering sends back escalations that miss any of these, which costs on average half a day:
1. Merchant ID (`CUS-` plus five digits, as shown on tickets) and plan.
2. The exact error code and the time it was first seen, in UTC.
3. Three example object IDs (payment `py_...`, order, payout `po_...`, request `req_...`).
4. What the merchant already tried, and what you checked in Atlas Console.
5. How many merchants are affected, if more than one; link the other tickets.
6. The business impact in the merchant's words (for example "cannot take payments at 40 stores").

Never paste card numbers, full bank account numbers or passwords into an escalation, even if the
merchant sent them to us. Redact them in the ticket as well.

## Moving a ticket between support teams
Each ticket belongs to exactly one support team, and agents cannot see tickets of other teams.
If a merchant wrote to the wrong team:
1. Transfer the ticket with **Transfer > Team** and a short summary of what was already done.
2. Set the status to `Transferred`. Do not keep working on a transferred ticket.
3. If part of the question belongs to your team (for example the payment side of an order problem),
   keep your own ticket open for that part and mention the other team in a note.

## Out of hours
Outside business hours only Enterprise Support is staffed. Agents on other teams who are working
overtime may still page for P1, but P2 escalations wait for the next business day unless the merchant
is on the Enterprise plan.

## Linking tickets to incidents
When an incident is open, tag every related ticket `incident-linked`. The communications lead uses
the tag count to judge customer impact, so a missing tag can hide how many merchants are affected.
After the incident, send the merchant the public incident report once it is published; never forward
the internal postmortem.
""",
    ),
    dict(
        doc_id="RB-018",
        title="Goodwill Reimbursements Outside Policy",
        doc_type="runbook",
        owner_team="tm_sup_payments",
        sensitivity="internal",
        version="2.0",
        updated_at="2026-07-08",
        hazards=["split_fact", "paraphrase_only"],
        hazard_notes={
            "split_fact": {
                "sections": ["Approval limits", "Amounts in other currencies"],
                "fact": "Limits are USD 250 (agent), USD 2,000 (team lead), above that Finance via FIN-APPROVE ('Approval limits'); non-USD amounts are converted at the Atlas Console daily rate before applying the limit ('Amounts in other currencies').",
            },
            "paraphrase_only": {
                "query_terms": ["refund exception", "refund outside window", "late refund"],
                "doc_terms": ["goodwill reimbursement", "outside policy", "after the standard period"],
            },
        },
        body="""
**Owner:** Payments Support · **Audience:** support agents and team leads on all support teams

## What this covers
Sometimes a merchant asks us to return money to them or to their buyer after the standard period
in the payment policy has ended, or for a fee that was charged correctly. A goodwill reimbursement is
a one-off credit made as a commercial gesture. It is recorded as a ledger adjustment, never as a payment reversal.

## When goodwill is appropriate
- The merchant was affected by a Larkspur incident that has a postmortem or status page entry.
- A Larkspur error is confirmed (for example a fee applied twice).
- The merchant is on Enterprise and the account manager asks for it.

Goodwill is **not** appropriate for disputes the merchant lost, or for buyer-merchant disagreements.

## Approval limits
| Amount (USD equivalent) | Who approves | How |
|---|---|---|
| Up to 250 | The handling agent | Note the reason in the ticket |
| 250.01 to 2,000 | Team lead of the handling team | Approval checkbox in the ticket |
| Above 2,000 | Finance and FinOps | Submit to the FIN-APPROVE queue; response within 2 business days |

A merchant can receive at most **two** goodwill reimbursements in any 12-month period without Finance review.

## Steps
1. Confirm the reason with evidence (incident ID, duplicate fee line, or account manager request).
2. Get the approval required for the amount.
3. In Atlas Console, choose Merchant > Adjustments > **Goodwill credit**, enter the amount and link the ticket.
4. The credit appears on the merchant's next payout as an `adjustments` line.

## Amounts in other currencies
Convert the amount to USD at the **Atlas Console daily rate** shown on the adjustment form before
deciding which approval limit applies. Do not use the merchant's bank rate.
""",
    ),
    dict(
        doc_id="RB-019",
        title="Requester Authenticity Checks Before Account Changes",
        doc_type="runbook",
        owner_team="tm_sup_identity",
        sensitivity="internal",
        version="3.1",
        updated_at="2026-08-04",
        hazards=["paraphrase_only", "split_fact"],
        hazard_notes={
            "paraphrase_only": {
                "query_terms": ["verify identity", "KYC", "confirm who the caller is", "security questions"],
                "doc_terms": ["requester authenticity", "proof points", "callback to the number on file"],
            },
            "split_fact": {
                "sections": ["Proof points", "Changes that need a callback"],
                "fact": "Two of three proof points are needed ('Proof points'); payout bank account and owner email changes additionally need a callback ('Changes that need a callback').",
            },
        },
        body="""
**Owner:** Accounts support desk · **Audience:** all support agents

## Why
Attackers contact support pretending to be a merchant in order to take over accounts or redirect
payouts. Every sensitive change starts with establishing requester authenticity.

## Sensitive changes
Unlocking the only administrator, resetting two-step sign-in, changing the account owner email,
changing the payout bank account, and exporting or deleting account data.

## Proof points
The requester must give **two of the following three** correctly:
1. The last four digits of the payout bank account on file.
2. The amount of the most recent payout, within USD 1.
3. The merchant ID (`CUS-` followed by five digits) and the account owner's full name together.

Never read a proof point out to the requester, and never accept a proof point sent from an email
address that is not on file.

## Changes that need a callback
For a payout bank account change or an owner email change, after the proof points also make a
**callback to the number on file** (not a number given in the conversation). If no one answers,
leave no details and try again after 4 hours.

## Failed checks
After two failed attempts in 24 hours, tag the ticket `auth-check-failed` and hand it to the account takeover desk.
""",
    ),
    dict(
        doc_id="RB-020",
        title="Handling Bulk Order Cancellation Requests",
        doc_type="runbook",
        owner_team="tm_sup_fulfillment",
        sensitivity="internal",
        version="1.0",
        updated_at="2026-02-09",
        hazards=["split_fact"],
        hazard_notes={
            "split_fact": {
                "sections": ["Size thresholds", "Orders already allocated"],
                "fact": "Up to 50 orders support cancels in Atlas Console; above 50 needs an ESC-FUL bulk job ('Size thresholds'); allocated orders cannot be bulk cancelled and need warehouse confirmation ('Orders already allocated').",
            }
        },
        body="""
**Owner:** Orders and Fulfilment Support · **Audience:** support agents

## Typical requests
A merchant ran a mispriced promotion, double-imported orders from a marketplace, or a test was
accidentally run in live mode.

## Size thresholds
- **Up to 50 orders:** the agent cancels them in Atlas Console with Orders > Select > Cancel, reason `merchant_bulk_request`.
- **51 orders or more:** raise an ESC-FUL escalation asking for a bulk cancellation job. Fulfilment
  Engineering runs it as a standard change within 1 business day.

## Payments
Cancellation releases uncaptured authorisations automatically. Captured payments are refunded only
if the merchant ticks "refund buyers" in writing in the ticket.

## Orders already allocated
Orders past `PENDING_ALLOCATION` are already at a warehouse and cannot be bulk cancelled. List them
separately and ask the merchant to confirm with the warehouse whether they have shipped.
""",
    ),
    dict(
        doc_id="RB-021",
        title="Event Bus Consumer Lag Response",
        doc_type="runbook",
        owner_team="tm_sre",
        sensitivity="internal",
        version="2.2",
        updated_at="2026-10-20",
        hazards=["exact_code_or_id", "split_fact"],
        hazard_notes={
            "exact_code_or_id": {"codes": ["EVB-0001", "EVB-0004", "inventory.reservations.v2"]},
            "split_fact": {
                "sections": ["Alert", "Scaling consumers"],
                "fact": "Alert fires at lag above 50,000 messages for 10 minutes ('Alert'); consumers cannot scale beyond the partition count of 48 ('Scaling consumers').",
            },
        },
        body="""
**Owner:** Site Reliability · **Service:** event-bus

## Alert
`EVB-0001 consumer_lag_high` fires when a consumer group's lag is above **50,000 messages for 10 minutes**.
`EVB-0004 consumer_group_dead` fires when a group has had no active members for 5 minutes.

## Triage
1. Open the event-bus dashboard and find the consumer group and topic in the alert.
2. Check whether the lag grows on all partitions (consumer too slow) or one partition (hot key or stuck consumer).
3. Check the owning service's error rate. A consumer crash-looping on a poison message shows as one partition frozen.

## Poison message
1. Find the offset from the consumer's error log.
2. Copy the message to the dead-letter topic `<topic>.dlq` with the tooling command `evb dlq copy`.
3. Skip the offset with `evb offsets skip --group <group> --partition <n> --to <offset+1>`.
4. Tell the owning team; they decide whether to replay the message from the dead-letter topic.

## Scaling consumers
Consumers can be scaled up to the topic's partition count, which is **48** for all tier-1 topics including
`inventory.reservations.v2`. More consumers than partitions will sit idle.

## Escalate
If lag on `inventory.reservations.v2` exceeds 200,000, declare a SEV2: stock levels shown to buyers are
then more than about 5 minutes stale and overselling becomes likely (see INC-0736).
""",
    ),
    dict(
        doc_id="RB-022",
        title="Search Index Lag Recovery",
        doc_type="runbook",
        owner_team="tm_eng_platform",
        sensitivity="internal",
        version="1.4",
        updated_at="2026-07-29",
        hazards=["exact_code_or_id"],
        hazard_notes={"exact_code_or_id": {"codes": ["SRX-3008", "SRX-3012"]}},
        body="""
**Owner:** Platform Engineering · **Service:** search-indexer

## Alerts
- `SRX-3008 index_lag` when the newest indexed document is more than 15 minutes older than the newest source change.
- `SRX-3012 bulk_rejected` when the search cluster rejects bulk writes because its queue is full.

## Steps
1. Check the indexer's throughput panel. If it is zero, restart the indexer deployment (one pod at a time).
2. If throughput is normal but lag grows, the source change rate is above capacity. Scale the indexer
   from 4 to 8 replicas; the cluster tolerates up to 8 writers.
3. If `SRX-3012` is firing, do not add writers. Lower the bulk size from 5,000 to 1,000 documents.
4. When lag is under 2 minutes, scale back to 4 replicas.

## Full reindex
A full reindex takes about 6 hours and is run only with a change record. Buyers see stale results but
no errors while it runs, because reads stay on the old index until the alias is switched.
""",
    ),
]

DOCS = _PUBLIC_INTERNAL + _RESTRICTED
