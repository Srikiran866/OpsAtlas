"""Postmortems (20): 9 public, 3 internal, 8 restricted.

Public postmortems are the customer-facing incident reports published on the status page.
PM-011 (internal, full) and PM-001 (public summary) describe the same incident: near-duplicate hazard.
"""
from corpus_lib import derive

_ACQ_INTERNAL = dict(
    doc_id="PM-011",
    title="Postmortem INC-0578: Checkout Payment Failures From Acquirer Timeouts",
    doc_type="postmortem",
    owner_team="tm_eng_payments",
    sensitivity="internal",
    version="1.1",
    updated_at="2026-03-10",
    postmortem_ref="PM-2026-016",
    hazards=["near_duplicate_version", "exact_code_or_id", "split_fact"],
    hazard_notes={
        "near_duplicate_version": {
            "pair": "PM-001",
            "differs": "internal version names route-profile-b, the 31-minute detection-to-mitigation gap and action items AI-0141..0144; public version omits them",
        },
        "exact_code_or_id": {"codes": ["INC-0578", "PAY-5031", "AI-0141", "AI-0142", "AI-0143", "AI-0144"]},
        "split_fact": {
            "sections": ["Impact", "Timeline (UTC)"],
            "fact": "Failure share and counts are in 'Impact'; duration (47 minutes, 10:33-11:20) is derivable only from 'Timeline (UTC)'.",
        },
    },
    body="""
**Incident:** INC-0578 · **Postmortem:** PM-2026-016 · **Severity:** SEV1 · **Service:** payments-api · **Date:** 2026-03-03

## Summary
Card authorisations routed to our US acquirer endpoint timed out, and buyers at many merchants could not pay.
Payments were restored by moving traffic to the EU endpoint and the backup acquirer.

## Impact
- At peak, **18.6%** of authorisations failed with `PAY-5031 acquirer_timeout`.
- About **41,300** payment attempts failed; about **1,240** merchants were affected.
- No payment was captured twice, and no card data was exposed.

## Timeline (UTC)
| Time | Event |
|---|---|
| 10:33 | Corvane US endpoint latency rises; first PAY-5031 errors. |
| 10:37 | Alert on authorisation error rate pages Payments on-call. |
| 10:42 | SEV1 declared, incident commander assigned. |
| 10:50 | Status page updated: "Some card payments are failing". |
| 10:53 | Decision to reroute traffic; routing weights at that time could only change through a deploy. |
| 11:08 | Deploy with route-profile-b weights (EU 85%, backup 15%) completes. |
| 11:12 | Error rate below 1%. |
| 11:20 | Error rate back to baseline; incident mitigated. |
| 13:01 | Corvane confirms a failed load balancer on its side. |

## Root cause
A load balancer in front of Corvane Acquiring's US endpoint failed and held connections open instead of
refusing them, so our requests waited for the full 8-second client timeout.

## What made it worse
Routing weights were part of the payments-api deploy. Moving traffic needed a build and a deploy, which took
15 minutes. Detection to mitigation took 43 minutes in total (10:37 to 11:20), against the SEV1 aim of 15.

## Action items
| ID | Action | Owner team | Due | Status |
|---|---|---|---|---|
| AI-0141 | Make routing profiles switchable at runtime (`payctl routing set`) | tm_eng_payments | 2026-03-21 | Done |
| AI-0142 | Write the acquirer timeout failover runbook | tm_eng_payments | 2026-03-21 | Done |
| AI-0143 | Alert on PAY-5031 share per acquirer endpoint, not only overall | tm_eng_payments | 2026-04-04 | Done |
| AI-0144 | Ask Corvane for connection refusal instead of hang on LB failure | tm_finance (vendor owner) | 2026-05-18 | Open |
""",
)

_ACQ_PUBLIC = derive(
    _ACQ_INTERNAL,
    doc_id="PM-001",
    title="Incident Report: Card Payment Failures on 3 March 2026",
    sensitivity="public",
    version="1.0",
    updated_at="2026-03-08",
    hazard_notes={
        "near_duplicate_version": {
            "pair": "PM-011",
            "differs": "public summary: no routing profile names, no action item IDs, no vendor names",
        },
        "exact_code_or_id": {"codes": ["INC-0578", "PAY-5031"]},
        "split_fact": {
            "sections": ["Impact", "Timeline (UTC)"],
            "fact": "Failure share and counts are in 'Impact'; duration (47 minutes, 10:33-11:20) is derivable only from 'Timeline (UTC)'.",
        },
    },
    replace=[
        ("Card authorisations routed to our US acquirer endpoint timed out", "Card authorisations sent to one of our card processing partners timed out"),
        ("by moving traffic to the EU endpoint and the backup acquirer.", "by moving traffic to other processing routes. We apologise to every affected merchant."),
        ("| 10:33 | Corvane US endpoint latency rises; first PAY-5031 errors. |", "| 10:33 | A processing partner's latency rises; first PAY-5031 errors. |"),
        ("| 10:53 | Decision to reroute traffic; routing weights at that time could only change through a deploy. |", "| 10:53 | Decision to reroute traffic to other processing routes. |"),
        ("| 11:08 | Deploy with route-profile-b weights (EU 85%, backup 15%) completes. |", "| 11:08 | Rerouting completes. |"),
        ("| 13:01 | Corvane confirms a failed load balancer on its side. |", "| 13:01 | The partner confirms a failed component on its side. |"),
        ("A load balancer in front of Corvane Acquiring's US endpoint failed and held connections open instead of\nrefusing them, so our requests waited for the full 8-second client timeout.",
         "A network component at a processing partner failed and held connections open instead of refusing them,\nso our requests waited until they timed out."),
        ("## What made it worse\nRouting weights were part of the payments-api deploy. Moving traffic needed a build and a deploy, which took\n15 minutes. Detection to mitigation took 43 minutes in total (10:37 to 11:20), against the SEV1 aim of 15.",
         "## What made it worse\nMoving traffic to other routes took longer than it should have."),
        ("## Action items\n| ID | Action | Owner team | Due | Status |\n|---|---|---|---|---|\n"
         "| AI-0141 | Make routing profiles switchable at runtime (`payctl routing set`) | tm_eng_payments | 2026-03-21 | Done |\n"
         "| AI-0142 | Write the acquirer timeout failover runbook | tm_eng_payments | 2026-03-21 | Done |\n"
         "| AI-0143 | Alert on PAY-5031 share per acquirer endpoint, not only overall | tm_eng_payments | 2026-04-04 | Done |\n"
         "| AI-0144 | Ask Corvane for connection refusal instead of hang on LB failure | tm_finance (vendor owner) | 2026-05-18 | Open |",
         "## What we are changing\n- Traffic can now be moved between processing routes in about one minute, without a deploy.\n"
         "- Our alerts now watch each processing route separately.\n- We are working with the partner on faster failure signals.\n\n"
         "## Advice for merchants\nPayments that failed with PAY-5031 were not charged. Buyers can safely retry with the same idempotency key."),
    ],
)

DOCS = [
    _ACQ_PUBLIC,
    dict(
        doc_id="PM-002",
        title="Incident Report: Single Sign-On Failures on 1 January 2026",
        doc_type="postmortem",
        owner_team="tm_eng_identity",
        sensitivity="public",
        version="1.0",
        updated_at="2026-01-07",
        postmortem_ref="PM-2026-001",
        hazards=["exact_code_or_id", "split_fact"],
        hazard_notes={
            "exact_code_or_id": {"codes": ["INC-0497", "SSO-2402"]},
            "split_fact": {
                "sections": ["What happened", "Why it happened"],
                "fact": "312 accounts affected for 82 minutes ('What happened'); the clocks were off by about 4 minutes against a 180-second tolerance ('Why it happened').",
            },
        },
        body="""
**Incident:** INC-0497 · **Postmortem:** PM-2026-001 · **Severity:** SEV2 · **Service:** sso-gateway · **Date:** 2026-01-01

## What happened
Between **22:21 and 23:43 UTC** (82 minutes), users of **312 merchant accounts** that sign in through SAML
single sign-on saw error `SSO-2402` and could not sign in. Password sign-in and the API were not affected.

## Why it happened
A configuration change to the time synchronisation settings of our single sign-on servers removed their
time source. Their clocks drifted by about **4 minutes**. We accept SAML assertions only within
**180 seconds** of our clock, so valid assertions from identity providers were rejected as being in the future.

## How we fixed it
We restored the time source and the clocks corrected within 6 minutes. Sign-in recovered at 23:43 UTC.

## What we are changing
- Clock offset on every server is now alerted at 30 seconds.
- Time configuration changes now need a second reviewer from Site Reliability.
- The `SSO-2402` error page now explains that the problem may be on our side during an incident.
""",
    ),
    dict(
        doc_id="PM-003",
        title="Incident Report: Delayed Webhook Deliveries on 13 March 2026",
        doc_type="postmortem",
        owner_team="tm_eng_platform",
        sensitivity="public",
        version="1.0",
        updated_at="2026-03-19",
        postmortem_ref="PM-2026-018",
        hazards=["exact_code_or_id"],
        hazard_notes={"exact_code_or_id": {"codes": ["INC-0593", "NTF-1402"]}},
        body="""
**Incident:** INC-0593 · **Postmortem:** PM-2026-018 · **Severity:** SEV2 · **Service:** notification-service · **Date:** 2026-03-13

## Summary
From 15:14 to 16:58 UTC, webhook deliveries for many merchants were delayed by up to **1 hour 40 minutes**.
No events were lost. Some deliveries that would normally have succeeded on a retry ended as `NTF-1402`
because their retry schedule ran out while queued; these were resent by us on 14 March.

## Severity
Handled as SEV2. Slow webhook delivery would normally rate SEV3, but the incident commander raised it one level: deliveries were late for many merchants, not one, for well over 30 minutes.

## Cause
All webhook deliveries shared one queue per region. One large merchant's endpoint started responding in
9.8 seconds instead of under 1 second, close to our 10-second timeout. Its deliveries occupied most delivery
workers, and other merchants' events waited behind them.

## Resolution
We moved the slow endpoint to its own queue at 16:20 UTC and added workers. The backlog was cleared at 16:58 UTC.

## Changes
- Every endpoint now has its own fair-share queue, so one slow endpoint cannot delay others.
- Retry attempts no longer count while an event is waiting in our queue.
- We resent all deliveries that ended as NTF-1402 during the incident window.
""",
    ),
    dict(
        doc_id="PM-004",
        title="Incident Report: API Errors After a Routing Change on 16 April 2026",
        doc_type="postmortem",
        owner_team="tm_eng_platform",
        sensitivity="public",
        version="1.1",
        updated_at="2026-04-23",
        postmortem_ref="PM-2026-031",
        hazards=["exact_code_or_id", "whole_table"],
        hazard_notes={
            "exact_code_or_id": {"codes": ["INC-0638", "GW-0502"]},
            "whole_table": {"section": "Timeline (UTC)", "min_rows": 6},
        },
        body="""
**Incident:** INC-0638 · **Postmortem:** PM-2026-031 · **Severity:** SEV1 · **Service:** api-gateway · **Date:** 2026-04-16

## Summary
A routing configuration change sent order API traffic to the wrong backend pool. For 23 minutes, about
**9.4%** of all API requests failed with HTTP 502 and error code `GW-0502`.

## Timeline (UTC)
| Time | Event |
|---|---|
| 14:05 | Routing configuration deployed. 502 errors begin on order endpoints. |
| 14:08 | Alert fires; Platform on-call starts investigating. |
| 14:11 | SEV1 declared. |
| 14:14 | First rollback issued. |
| 14:17 | Rollback reaches all nodes, but it restored a configuration two versions old, which also had a fault. |
| 14:23 | Correct configuration re-applied manually. |
| 14:26 | 502 rate back under 0.1%. |
| 14:28 | Incident mitigated. |

## Severity
SEV1 under POL-010 section 2: api-gateway is tier 1 and order endpoints were unavailable. It was not downgraded
under POL-010 section 5: although it was mitigated within 30 minutes, more than 1,000 checkout payment attempts failed.

## Cause
The new configuration referenced the order backend pool by an old name that still existed but was empty.
Automated checks confirmed the configuration was valid but did not check that pools had healthy members.

## Changes
- Configuration validation now fails if any referenced pool has no healthy members.
- Rollback now always targets the last configuration that ran successfully for at least an hour.
- Routing changes are released to 5% of gateway nodes first.
""",
    ),
    dict(
        doc_id="PM-005",
        title="Incident Report: Payouts Delayed by One Business Day on 17 December 2025",
        doc_type="postmortem",
        owner_team="tm_eng_payments",
        sensitivity="public",
        version="1.0",
        updated_at="2025-12-23",
        postmortem_ref="PM-2025-095",
        hazards=["exact_code_or_id", "split_fact"],
        hazard_notes={
            "exact_code_or_id": {"codes": ["INC-0481", "PYO-6020"]},
            "split_fact": {
                "sections": ["Impact", "What merchants need to do"],
                "fact": "1,612 merchants' payouts arrived on 18 December ('Impact'); no fee was charged and bank charges caused by the delay can be claimed through a support ticket until 28 January 2026 ('What merchants need to do').",
            },
        },
        body="""
**Incident:** INC-0481 · **Postmortem:** PM-2025-095 · **Severity:** SEV2 · **Service:** payout-scheduler · **Date:** 2025-12-17

## Impact
Payouts scheduled for Wednesday 17 December 2025 for **1,612 merchants** arrived on Thursday 18 December instead.
Amounts were correct. Payouts to merchants on daily settlement were affected in the same way.

## Severity
Handled as SEV2. Our severity scale puts payout-scheduler problems at SEV3 by default; a late payout means merchants' money is late, and that always moves the incident up one level.

## What happened
Our bank upgraded its file intake system earlier that week and began rejecting the date format in the
header of our daily payout file. The file was rejected with reason code H07, but the bank's rejection notice
only reached us at 20:48 UTC, after its 18:00 UTC cut-off, and payout-scheduler then raised `PYO-6020`. We
corrected and resubmitted the file within 20 minutes, too late for same-day payment.

## What we are changing
- We now submit the daily file by 15:00 UTC and poll the bank's intake status every 15 minutes, leaving
  three hours to correct a rejection.
- We test against the bank's pre-production intake before its announced upgrades.

## What merchants need to do
Nothing. No fee was charged. If a merchant incurred bank charges because of the delay, they may claim
them through a support ticket until **28 January 2026**.
""",
    ),
    dict(
        doc_id="PM-006",
        title="Incident Report: Late Buyer Purchase Notices on 31 March 2026",
        doc_type="postmortem",
        owner_team="tm_eng_platform",
        sensitivity="public",
        version="1.0",
        updated_at="2026-04-05",
        postmortem_ref="PM-2026-027",
        hazards=["paraphrase_only"],
        hazard_notes={
            "paraphrase_only": {
                "query_terms": ["email outage", "emails not sent", "confirmation email missing"],
                "doc_terms": ["buyer notices", "transactional messages", "held back", "sending partner"],
            }
        },
        body="""
**Incident:** INC-0621 · **Postmortem:** PM-2026-027 · **Severity:** SEV2 · **Service:** notification-service · **Date:** 2026-03-31

## Summary
On Tuesday 31 March, buyer notices for completed purchases reached inboxes up to **2 hours** late between
15:42 and 18:07 UTC. Every message was eventually delivered.

## Severity
Handled as SEV2. The incident commander moved it up from SEV3 since buyers of many shops, platform-wide, waited up to two hours for their notices.

## Cause
Our sending partner applies an hourly volume ceiling to our account. An end-of-quarter promotion run by several
large merchants at the same time pushed transactional messages above that ceiling, and the partner held
back the excess for later delivery.

## Resolution
The sending partner raised the ceiling at 17:37 UTC. The held messages were released by 18:07 UTC.

## Follow-up
- Our hourly ceiling has been raised by 3x, with an alert at 70% of it.
- Merchants can now see "queued" and "delivered" states for each buyer notice in the order timeline.
""",
    ),
    dict(
        doc_id="PM-007",
        title="Incident Report: Out-of-Date Storefront Search Results on 8 May 2026",
        doc_type="postmortem",
        owner_team="tm_eng_platform",
        sensitivity="public",
        version="1.0",
        updated_at="2026-05-14",
        postmortem_ref="PM-2026-036",
        hazards=["exact_code_or_id"],
        hazard_notes={"exact_code_or_id": {"codes": ["INC-0672", "SRX-3008"]}},
        body="""
**Incident:** INC-0672 · **Postmortem:** PM-2026-036 · **Severity:** SEV2 · **Service:** search-indexer · **Date:** 2026-05-08

## Summary
Storefront and dashboard search showed results up to **5 hours** old between 16:17 and 21:32 UTC. New
products did not appear in search and price changes were not reflected. Checkout used current prices throughout.

## Severity
Handled as SEV2. Stale search results are a SEV3 problem when they affect a few shops. Here every storefront showed old results for hours, so the incident commander raised the level.

## Cause
A product with an unusually large description (over 2 MB) caused the indexer to fail on the same batch
repeatedly. The lag alert `SRX-3008` fired, but it was routed to a business-hours queue rather than to on-call.

## Resolution
The batch was skipped at 20:57 UTC, the product was indexed separately, and the lag cleared by 21:32 UTC.

## Changes
- Documents above 1 MB are truncated for indexing and the full text is kept in storage.
- `SRX-3008` now pages on-call when lag exceeds 30 minutes.
""",
    ),
    dict(
        doc_id="PM-008",
        title="Incident Report: Sign-In Passcodes Not Arriving by Text Message on 11 August 2026",
        doc_type="postmortem",
        owner_team="tm_eng_identity",
        sensitivity="public",
        version="1.0",
        updated_at="2026-08-17",
        postmortem_ref="PM-2026-064",
        hazards=["paraphrase_only", "split_fact"],
        hazard_notes={
            "paraphrase_only": {
                "query_terms": ["2FA", "SMS outage", "OTP", "two-factor"],
                "doc_terms": ["one-time passcodes", "text message", "second sign-in step"],
            },
            "split_fact": {
                "sections": ["What happened", "What we are changing"],
                "fact": "About 27% of passcodes were not delivered for 126 minutes ('What happened'); automatic switching to a second delivery partner now exists for North America, the EU and the UK only ('What we are changing').",
            },
        },
        body="""
**Incident:** INC-0814 · **Postmortem:** PM-2026-064 · **Severity:** SEV2 · **Service:** mfa-sender (sign-in passcode delivery) · **Date:** 2026-08-11

## What happened
From **14:29 to 16:35 UTC** (126 minutes), about **27%** of one-time passcodes sent by text message for the
second sign-in step did not arrive, or arrived after they had expired. Users with an authenticator app or
recovery codes could still sign in.

## Severity
Handled as SEV2. A partial delivery problem with passcodes is normally SEV3. It was raised because users without an authenticator app or recovery codes had no way to sign in by themselves.

## Why
Our text message delivery partner limited the volume it accepted from us in North America and the European
Union, after a configuration error on its side. We could move traffic to another partner, but only by hand,
and the decision took too long.

## What we are changing
- Automatic switching to a second delivery partner is now enabled for **North America, the European Union and
  the United Kingdom**. Other regions still switch manually.
- When text delivery is degraded, the sign-in page now offers a voice call.
- We recommend authenticator apps for all administrators.
""",
    ),
    dict(
        doc_id="PM-009",
        title="Incident Report: Shipment Tracking Delays on 1 September 2026",
        doc_type="postmortem",
        owner_team="tm_eng_fulfillment",
        sensitivity="public",
        version="1.0",
        updated_at="2026-09-07",
        postmortem_ref="PM-2026-068",
        hazards=["exact_code_or_id"],
        hazard_notes={"exact_code_or_id": {"codes": ["INC-0843", "SHP-6604", "SHP-6611"]}},
        body="""
**Incident:** INC-0843 · **Postmortem:** PM-2026-068 · **Severity:** SEV2 · **Service:** shipping-tracker · **Date:** 2026-09-01

## Summary
Tracking updates for shipments from two carriers stopped for up to **11 hours**, from 16:05 UTC on 1 September
to 02:40 UTC on 2 September.
Shipments showed `SHP-6611 tracking_stale`. Parcels were not delayed; only our view of them was.

## Severity
Handled as SEV2. Late tracking for a single merchant rates SEV3; this affected shipments of merchants everywhere on two carriers for 11 hours, which led the incident commander to raise it.

## Cause
Our tracking aggregation partner rotated the secret it uses to sign carrier updates without notice. Every
update failed signature checks with `SHP-6604` and was discarded.

## Resolution
We installed the new secret at 02:40 UTC on 2 September and requested a replay of the missed updates. The
incident was closed at 03:01 UTC once new updates passed signature checks; the replay completed within 2 hours.

## Changes
- A spike in `SHP-6604` now pages on-call instead of only being logged.
- The partner has agreed to announce secret rotations 14 days ahead.
""",
    ),
    # --------------------------------------------------------------- internal
    dict(
        doc_id="PM-010",
        title="Postmortem INC-0736: Overselling Caused by Inventory Reservation Lag",
        doc_type="postmortem",
        owner_team="tm_eng_fulfillment",
        sensitivity="internal",
        version="1.0",
        updated_at="2026-07-05",
        postmortem_ref="PM-2026-050",
        hazards=["exact_code_or_id", "split_fact"],
        hazard_notes={
            "exact_code_or_id": {"codes": ["INC-0736", "EVB-0001", "inventory.reservations.v2", "AI-0388"]},
            "split_fact": {
                "sections": ["Impact", "Root cause"],
                "fact": "418 oversold orders across 63 merchants ('Impact'); peak lag 1.9 million messages caused by a consumer stuck on one partition ('Root cause').",
            },
        },
        body="""
**Incident:** INC-0736 · **Postmortem:** PM-2026-050 · **Severity:** SEV2 · **Service:** inventory-sync · **Also affected:** event-bus, order-service · **Date:** 2026-06-26

## Summary
Stock reservations were processed up to 47 minutes late. During that time buyers could purchase items
that were already sold out.

## Impact
- **418 orders** across **63 merchants** were accepted without stock and later cancelled by the merchants.
- Orders and Fulfilment Support handled 8 linked tickets; several merchants reported many cancelled orders in one ticket.

## Severity
Declared SEV2. inventory-sync is tier 2, and a tier-2 degradation is SEV3 under POL-010 section 2; the incident
commander raised it one level under POL-010 section 5 because stock commitments were wrong: buyers could buy
items that were already sold out.

## Timeline (UTC)
| Time | Event |
|---|---|
| 04:11 | inventory-sync consumer on partition 17 starts failing on a malformed message. |
| 04:21 | `EVB-0001` fires for the reservations consumer group (lag 50,000). |
| 04:21-04:55 | Alert acknowledged but treated as a slow consumer; replicas scaled from 24 to 48 with no effect. |
| 04:58 | Lag passes 1.9 million; SEV2 declared after the first merchant reports (raised from SEV3, see Severity). |
| 05:06 | Malformed message moved to the dead-letter topic; offset skipped. |
| 05:43 | Lag cleared. |

## Root cause
A producer sent a reservation message with a null warehouse ID. The consumer on partition 17 crashed on it
and restarted in a loop, so that partition did not move. Scaling consumers did not help because the problem
was one stuck partition, not throughput. Peak lag was **1.9 million** messages on `inventory.reservations.v2`.

## Action items
| ID | Action | Owner team | Due |
|---|---|---|---|
| AI-0386 | Consumer skips and dead-letters messages that fail schema validation | tm_eng_fulfillment | 2026-07-24 |
| AI-0387 | Add a per-partition frozen-offset alert | tm_sre | 2026-07-17 |
| AI-0388 | Runbook: declare SEV2 when reservations lag passes 200,000 | tm_sre | 2026-07-13 |
""",
    ),
    _ACQ_INTERNAL,
    dict(
        doc_id="PM-012",
        title="Postmortem INC-0780: Reporting Partitions Landed Late During a Replica Rebuild",
        doc_type="postmortem",
        owner_team="tm_eng_platform",
        sensitivity="internal",
        version="1.0",
        updated_at="2026-07-27",
        postmortem_ref="PM-2026-060",
        hazards=["exact_code_or_id"],
        hazard_notes={"exact_code_or_id": {"codes": ["INC-0780", "ETL-7705", "pg-replica-b"]}},
        body="""
**Incident:** INC-0780 · **Postmortem:** PM-2026-060 · **Severity:** SEV3 · **Service:** reporting-etl · **Date:** 2026-07-20 (for data of 2026-07-20)

## Summary
The reporting partitions for 20 July landed at 05:37 UTC on 21 July instead of 04:00 UTC, about 1.5 hours late.
No Finance deadline was missed this time. The same failure on the last two days of a month would have
delayed the Finance cloud cost close by one business day.

## What happened
`pg-replica-b`, the source for reporting-etl, was rebuilt from 20:00 UTC on 20 July as a planned change.
From 22:15 UTC the extract nodes in zone b lost their connections to the replica, and the extract job failed
three times. Platform on-call was paged at 22:23 UTC and acknowledged at 22:59 UTC, but knew the replica was
being rebuilt and chose to wait. `ETL-7705` fired at 04:00 UTC because the partition had not landed.
The rebuild finished at 04:50 UTC, and the re-run completed at 05:37 UTC.

## Contributing factors
- The change calendar did not show that the last two days of the month are critical for Finance.
- There was no option to extract from `pg-replica-a` because it is reserved for failover.

## Action items
- Month-end blackout for changes to `pg-replica-b` (last 2 and first 2 days of each month). Owner tm_sre.
- reporting-etl runbook updated: late partitions at month-end count as SEV3 and FinOps is informed. Owner tm_eng_platform.
""",
    ),
    # ------------------------------------------------------------- restricted
    dict(
        doc_id="PM-013",
        title="Postmortem INC-0519: Mass Refresh Token Reuse Events",
        doc_type="postmortem",
        owner_team="tm_eng_identity",
        sensitivity="restricted",
        version="1.2",
        updated_at="2026-01-24",
        postmortem_ref="PM-2026-004",
        hazards=["exact_code_or_id", "split_fact"],
        hazard_notes={
            "exact_code_or_id": {"codes": ["INC-0519", "AUTH-1203", "5.2.0"]},
            "split_fact": {
                "sections": ["Impact", "Investigation"],
                "fact": "9,800 AUTH-1203 events logged users out ('Impact'); the cause was merchant mobile app 5.2.0 retrying refresh calls, and no token theft was found ('Investigation').",
            },
        },
        body="""
**Incident:** INC-0519 · **Postmortem:** PM-2026-004 · **Severity:** SEV2 (opened as SEV1, downgraded at 08:12) · **Service:** auth-service · **Date:** 2026-01-17

## Impact
- **9,800** `AUTH-1203 refresh_token_reuse` events in 3 hours, against a normal rate of about 40 per day.
- Each event revoked a token family, so about 6,100 users of the merchant mobile app were signed out, many repeatedly.

## Investigation
Because reuse can indicate token theft, the incident was opened as a possible security incident and the
Security desk joined. Source IPs were spread across mobile carrier ranges, not concentrated. All events came
from merchant mobile app version **5.2.0**, released that morning, which retried the refresh call when the
first response was slow and so presented the same token twice. **No evidence of token theft was found.**

## Timeline (UTC)
| Time | Event |
|---|---|
| 04:37 | App 5.2.0 reaches 20% of users through staged rollout. |
| 05:03 | AUTH-1203 rate alert; SEV1 declared as a possible security incident. |
| 06:22 | Correlation with app version established. |
| 06:42 | Rollout halted; 5.2.1 with the fix submitted to app stores. |
| 08:12 | Security desk concludes no theft; downgraded to SEV2. |

## Action items
- Server-side grace window: the same refresh token presented twice within 2 seconds from the same device returns the same result instead of revoking. Owner tm_eng_identity.
- AUTH-1203 runbook with thresholds separating client bugs from replay. Owner tm_eng_identity.
""",
    ),
    dict(
        doc_id="PM-014",
        title="Postmortem INC-0610: Refunds Posted Twice in the Ledger",
        doc_type="postmortem",
        owner_team="tm_eng_payments",
        sensitivity="restricted",
        version="1.0",
        updated_at="2026-04-02",
        postmortem_ref="PM-2026-024",
        hazards=["exact_code_or_id", "split_fact"],
        hazard_notes={
            "exact_code_or_id": {"codes": ["INC-0610", "LDG-5002", "LDG-2207"]},
            "split_fact": {
                "sections": ["Impact", "Recovery"],
                "fact": "2,214 refund events double-posted, USD 186,420 overstated ('Impact'); 37 merchants had payouts held for up to 2 days ('Recovery').",
            },
        },
        body="""
**Incident:** INC-0610 · **Postmortem:** PM-2026-024 · **Severity:** SEV2 · **Service:** ledger-service · **Date:** 2026-03-25

## Impact
- **2,214** refund events were posted twice in the ledger, overstating refunds by **USD 186,420** across 288 merchants.
- Merchant balances shown in the dashboard were too low by the duplicated amounts for up to 31 hours.
- Buyers were not refunded twice: card network refunds are issued by payments-api, which was not affected.

## Root cause
During a database maintenance window, postings hit `LDG-5002 posting_lock_timeout`. The refund consumer
retried, but the first attempt had actually committed after the timeout was reported. The posting path had no
idempotency check on `event_id`, so the retry created a second posting.

## Detection
The nightly reconciliation raised `LDG-2207` the next morning with a total mismatch of USD 186,420, well
above the USD 5,000 threshold.

## Recovery
- Compensating entries were posted for all 2,214 duplicates on 26 March after two-engineer review.
- **37 merchants** whose next payout would have been wrong by more than USD 1,000 had payouts held for up to 2 days.
- Payments Support contacted the 37 merchants directly.

## Action items
| ID | Action | Owner team | Status |
|---|---|---|---|
| AI-0201 | Unique constraint on (event_id, posting_type) | tm_eng_payments | Done |
| AI-0202 | Retry only after confirming the first attempt rolled back | tm_eng_payments | Done |
| AI-0203 | Run reconciliation every 4 hours, not nightly | tm_eng_payments | Open |
""",
    ),
    dict(
        doc_id="PM-015",
        title="Postmortem INC-0525: Database Failover Took 19 Minutes",
        doc_type="postmortem",
        owner_team="tm_sre",
        sensitivity="restricted",
        version="1.1",
        updated_at="2026-02-05",
        postmortem_ref="PM-2026-006",
        hazards=["exact_code_or_id", "split_fact"],
        hazard_notes={
            "exact_code_or_id": {"codes": ["INC-0525", "pg-replica-a", "pg-primary-1"]},
            "split_fact": {
                "sections": ["Summary", "Why promotion was slow"],
                "fact": "The 15-minute RTO target the 19 minutes are measured against is only in 'Summary'; the replay rate (about 4 MB per minute, slowed by reporting queries) is only in 'Why promotion was slow'. The 41 MB lag also appears in the timeline; the replay rate does not.",
            },
        },
        body="""
**Incident:** INC-0525 · **Postmortem:** PM-2026-006 · **Severity:** SEV2 (declared SEV1, downgraded at 00:40) · **Service:** postgres-primary · **Date:** 2026-01-22

## Summary
The host of `pg-primary-1` failed at 00:09 UTC. Automatic failover did not trigger because the health check
still saw the host's network interface. Manual failover restored writes at 00:28 UTC: **19 minutes** without
writes, against the runbook's RTO target of 15 minutes.

## Customer impact
All write paths failed: payments, orders, sign-ups and payouts. Reads from replicas continued.

## Severity
Declared SEV1 per POL-010 section 2, because a tier-1 service was unavailable for writes. The incident commander and
the operations lead downgraded it to SEV2 at 00:40 UTC under POL-010 section 5: the outage was mitigated in
19 minutes, under the 30-minute limit, and fewer than 400 payment attempts were affected, under the 1,000 limit.
The postmortem therefore followed the SEV2 deadline of 10 business days.

## Timeline (UTC)
| Time | Event |
|---|---|
| 00:09 | Host failure; writes start failing. |
| 00:12 | SEV1 declared: postgres-primary (tier 1) unavailable for writes. |
| 00:14 | Manual failover started (runbook v3). |
| 00:15 | `pg-replica-a` lag measured at 41 MB, inside the 64 MB precondition. |
| 00:16 | Promotion started. |
| 00:27 | Promotion completed after WAL replay. |
| 00:28 | Writes succeed; clients reconnected. |
| 00:40 | IC and operations lead downgrade to SEV2 (see Severity). |

## Why promotion was slow
The replica had **41 MB** of WAL to replay, inside the 64 MB precondition of runbook v3, but replay ran at
about 4 MB per minute because the replica was also serving reporting queries, so promotion took 11 minutes.
Meanwhile application connection pools hung instead of failing fast.

## Detection
Write failures were visible on the payments-api error panel within 30 seconds, and the database
write-probe alert fired at 00:11 UTC. The on-call engineer acknowledged in 1 minute. Detection was
not the problem; the 19 minutes were spent on promotion.

## Contributing factors
1. The automatic failover health check tested reachability of the host, not a write. The failed host's
   network interface still answered, so automation did not act.
2. `pg-replica-a` was serving reporting queries, which slowed WAL replay to about a third of its normal rate.
3. Application connection pools had a 5-minute idle timeout and no connect timeout, so many services
   hung instead of failing fast, which made the impact look larger and confused the investigation.
4. Runbook v3 had no step to drain pools, and its 64 MB lag limit was set when the database was half its size.

## What went well
- The runbook was followed exactly, and the old primary was fenced before promotion, so no split-brain occurred.
- No committed write was lost: the replica had received all WAL, it only needed to replay it.
- Payments Support had status page wording within 9 minutes.

## Customer communications
The status page was updated at 00:23 UTC (14 minutes after impact began), within the SEV1 target of 30
minutes, which applied until the downgrade at 00:40. A public incident report was not published, because the outage happened at night in all main
regions and affected fewer than 400 payment attempts; 5 linked tickets were received the next morning.

## Lessons
- An RTO target is only as good as the slowest step. We had measured fencing and endpoint switching in
  drills, but never replay time under load.
- A failover replica must not do other work. Any read load on it directly lengthens recovery.

## Action items
| ID | Action | Owner team | Status |
|---|---|---|---|
| AI-0262 | Runbook v4: lag precondition lowered to 16 MB, pool drain step added, RTO target 10 minutes | tm_sre | Done |
| AI-0263 | Health check must test a write, not only reachability | tm_sre | Open |
| AI-0264 | Move reporting queries off `pg-replica-a`; it is reserved for failover | tm_eng_platform | Done |
| AI-0265 | Connect timeout of 3 seconds on every database client library | tm_eng_platform | Open |
| AI-0266 | Quarterly failover drill under production-like load, timings recorded | tm_sre | Open |
""",
    ),
    dict(
        doc_id="PM-016",
        title="Postmortem INC-0824: Service Credential Exposed in a Public Repository",
        doc_type="postmortem",
        owner_team="tm_eng_platform",
        sensitivity="restricted",
        version="1.0",
        updated_at="2026-08-30",
        postmortem_ref="PM-2026-065",
        hazards=["exact_code_or_id", "split_fact"],
        hazard_notes={
            "exact_code_or_id": {"codes": ["INC-0824", "svc-reporting-ro"]},
            "split_fact": {
                "sections": ["Exposure window", "Access review"],
                "fact": "The credential was public for 6 hours 12 minutes ('Exposure window'); logs showed no use of it from outside our network ('Access review').",
            },
        },
        body="""
**Incident:** INC-0824 · **Postmortem:** PM-2026-065 · **Severity:** SEV2 (opened as SEV1 for possible data exposure, downgraded after the access review) · **Service:** reporting-etl · **Date:** 2026-08-19

## Summary
A contractor pushed a configuration file containing the database credential of the service account
`svc-reporting-ro` to a public code repository. The account has read access to the reporting replica.

## Exposure window
- Pushed at 11:48 UTC; detected by our secret-scanning partner at 17:37 UTC; credential revoked at 18:00 UTC.
- Total exposure: **6 hours 12 minutes**.

## Access review
All connection logs for `svc-reporting-ro` in the window were reviewed. Every connection came from the
reporting-etl hosts inside our network. **No use from outside our network was found.** Legal and the CISO
decided that no notification was required.

## Root causes
- The credential was stored in a file instead of being fetched from the secrets vault at runtime.
- The contractor's repository was created under a personal account, outside the company organisation.

## Action items
- reporting-etl fetches credentials from the vault; static credential removed. Owner tm_eng_platform. Done.
- Pre-commit secret scanning mandatory on all company laptops. Owner tm_security.
- Contractor onboarding includes the repository policy. Owner tm_people.
""",
    ),
    dict(
        doc_id="PM-017",
        title="Postmortem INC-0796: Fraud Screening Bypassed for 74 Minutes",
        doc_type="postmortem",
        owner_team="tm_eng_payments",
        sensitivity="restricted",
        version="1.0",
        updated_at="2026-08-06",
        postmortem_ref="PM-2026-063",
        hazards=["exact_code_or_id", "split_fact"],
        hazard_notes={
            "exact_code_or_id": {"codes": ["INC-0796", "FRD-7001"]},
            "split_fact": {
                "sections": ["Impact", "Why fail-open lasted so long"],
                "fact": "About 3,400 card-testing payments through 9 merchants are only in 'Impact'; the reason fail-open lasted so long (no time limit, and nobody owned the question) is only in 'Why fail-open lasted so long'. The 74-minute duration is in 'Summary'.",
            },
        },
        body="""
**Incident:** INC-0796 · **Postmortem:** PM-2026-063 · **Severity:** SEV2 · **Service:** fraud-scorer · **Date:** 2026-07-30

## Summary
A fraud model rollout doubled CPU use per request. Scores timed out with `FRD-7001` and payments passed
unscored (fail-open) for **74 minutes**, from 02:26 to 03:40 UTC.

## Impact
- About 212,000 payments were authorised without a fraud score.
- A card-testing group noticed and ran about 3,400 small payments through 9 merchants.
- Confirmed fraud losses were covered by Larkspur under the merchant agreement; the amount is reported
  to Finance and FinOps, not in this postmortem.

## Why fail-open lasted so long
Fail-open had no time limit. The on-call engineer saw that checkout was healthy and prioritised a careful
rollback of the model over a quick one. Nobody owned the question of how long it was acceptable to run unscored.

## Action items
- Fail-open limited to 30 minutes per incident, then safe mode that declines unscored payments above USD 1,500. Owner tm_eng_payments. Done.
- Model rollouts canaried at 5% with a CPU-per-request gate. Owner tm_eng_payments. Done.
- Risk analysts are paged automatically when fail-open starts. Owner tm_eng_payments.
""",
    ),
    dict(
        doc_id="PM-018",
        title="Postmortem INC-0825: Authenticator Codes Rejected After Host Migration",
        doc_type="postmortem",
        owner_team="tm_eng_identity",
        sensitivity="restricted",
        version="1.0",
        updated_at="2026-08-28",
        postmortem_ref="PM-2026-066",
        hazards=["exact_code_or_id"],
        hazard_notes={"exact_code_or_id": {"codes": ["INC-0825", "MFA-3307"]}},
        body="""
**Incident:** INC-0825 · **Postmortem:** PM-2026-066 · **Severity:** SEV3 (opened as SEV2, downgraded by the IC and operations lead) · **Service:** auth-service · **Date:** 2026-08-20

## Summary
After auth-service hosts were moved to new hypervisors, three of twelve hosts ran 41 seconds behind.
Authenticator app codes checked on those hosts were often rejected, and `MFA-3307 totp_drift_detected` fired.

## Impact
About 6% of authenticator sign-ins failed on the first attempt for 2 hours 5 minutes. Most users succeeded
on retry because the next request reached another host.

## Severity
Opened as SEV2 per POL-010 section 2: auth-service is tier 1 and about 6% of authenticator sign-ins failed on the
first attempt, above the 1% error-rate line. The incident commander and the operations lead downgraded it to SEV3
under POL-010 section 5 because only 3 of 12 hosts (under a quarter) were affected and most users succeeded on retry.

## Root cause
The new hypervisor template did not include the time synchronisation agent. This is the same class of failure
as INC-0497, on a different service.

## Action items
- Time sync agent added to the base template; hosts without it fail the readiness check. Owner tm_sre.
- Clock offset alert at 30 seconds extended to all tier-1 hosts. Owner tm_sre.
""",
    ),
    dict(
        doc_id="PM-019",
        title="Postmortem INC-0763: Event Bus Broker Disk Full",
        doc_type="postmortem",
        owner_team="tm_sre",
        sensitivity="restricted",
        version="1.0",
        updated_at="2026-07-16",
        postmortem_ref="PM-2026-055",
        hazards=["exact_code_or_id", "whole_table"],
        hazard_notes={
            "exact_code_or_id": {"codes": ["INC-0763", "evb-broker-4", "debug.fraud.features"]},
            "whole_table": {"section": "Timeline (UTC)", "min_rows": 6},
        },
        body="""
**Incident:** INC-0763 · **Postmortem:** PM-2026-055 · **Severity:** SEV2 · **Service:** event-bus · **Date:** 2026-07-08

## Summary
`evb-broker-4` filled its disk and stopped accepting writes. 212 partitions became under-replicated, and
producers with strict acknowledgement settings slowed down for 38 minutes.

## Timeline (UTC)
| Time | Event |
|---|---|
| 12:25 | `evb-broker-4` disk at 85%; no alert existed at that level. |
| 13:04 | Disk at 100%; the broker stops accepting writes. |
| 13:06 | Under-replicated partition alert; SRE on-call paged. |
| 13:18 | Largest topic identified: `debug.fraud.features`, retention 14 days. |
| 13:27 | Retention on `debug.fraud.features` cut to 24 hours; disk frees to 61%. |
| 13:42 | Broker back in sync; under-replicated partitions at 0. |

## Root cause
The debug topic `debug.fraud.features` was created in May with 14-day retention and grew to 3.1 TB,
mostly on `evb-broker-4` because of unlucky partition placement.

## Action items
- Disk alarms at 75% and 85% on every broker. Owner tm_sre. Done.
- Topics with the `debug.` prefix get 24-hour retention by default. Owner tm_sre. Done.
- Broker replacement runbook: no reassignment while any broker disk is above 85%. Owner tm_sre. Done.
""",
    ),
    dict(
        doc_id="PM-020",
        title="Postmortem INC-0906: Duplicate Orders During a Retry Storm",
        doc_type="postmortem",
        owner_team="tm_eng_fulfillment",
        sensitivity="restricted",
        version="1.0",
        updated_at="2026-10-21",
        postmortem_ref="PM-2026-076",
        hazards=["exact_code_or_id", "split_fact"],
        hazard_notes={
            "exact_code_or_id": {"codes": ["INC-0906", "ORD-5133"]},
            "split_fact": {
                "sections": ["Impact", "Cleanup"],
                "fact": "1,083 duplicate orders at 211 merchants ('Impact'); 1,029 not yet shipped were cancelled with the duplicate cleanup procedure and refunded, 54 had already shipped ('Cleanup').",
            },
        },
        body="""
**Incident:** INC-0906 · **Postmortem:** PM-2026-076 · **Severity:** SEV1 · **Service:** order-service · **Also affected:** api-gateway · **Date:** 2026-10-14

## Summary
During 26 minutes of slow responses from order-service, the merchant mobile checkout retried order
creation without an idempotency key. Many buyers ended up with two identical orders.

## Severity
SEV1 under POL-010 section 2: order-service is tier 1, and with responses of up to 14 seconds against the
10-second mobile checkout timeout, more than 5% of checkout attempts failed for longer than 5 minutes.
The postmortem followed the SEV1 deadline of 5 business days.

## Impact
- **1,083** duplicate orders at **211 merchants**, each with its own captured payment.
- Orders and Fulfilment Support received 27 linked tickets; Payments Support answered the related double-charge questions.

## Root cause
order-service slowed down because of lock contention after a schema change. Responses took up to 14 seconds;
the mobile checkout times out after 10 seconds and retries once. Without an idempotency key, the retry created
a new order even though the first one had succeeded.

## Cleanup
- **1,029** duplicates had not shipped. They were cancelled using the duplicate cleanup procedure and refunded through payments-api.
- **54** duplicates had already shipped. Support worked with each merchant on recovery or a goodwill reimbursement.

## Action items
- Checkout clients send an idempotency key per cart. Owner tm_eng_fulfillment. Done for app 6.1 and later.
- `ORD-5133` duplicate detection kept for older app versions. Owner tm_eng_fulfillment.
- Lock-contention check in schema change review. Owner tm_sre.
""",
    ),
]
