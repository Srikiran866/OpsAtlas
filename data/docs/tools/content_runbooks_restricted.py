"""Restricted runbooks RB-023..RB-040 (18).

Non-finance restricted runbooks are visible to sre_engineer only (G-SRE-1).
RB-039 is finance-owned and restricted, so it is visible to finance_analyst only (G-FIN-1, F-SRE-2).
"""
from corpus_lib import derive

_FAILOVER_V3 = dict(
    doc_id="RB-023",
    title="Postgres Primary Failover",
    doc_type="runbook",
    owner_team="tm_sre",
    sensitivity="restricted",
    version="3.0",
    updated_at="2025-11-12",
    hazards=["near_duplicate_version", "split_fact"],
    hazard_notes={
        "near_duplicate_version": {
            "pair": "RB-024",
            "differs": "RTO target 15 min (v3) vs 10 min (v4); lag precondition 64 MB (v3) vs 16 MB (v4); v4 adds connection-pool drain step and the DBA lead escalation",
        },
        "split_fact": {
            "sections": ["Preconditions", "Escalation"],
            "fact": "Maximum replica lag before promotion is in 'Preconditions'; what to do when lag is above it is only in 'Escalation'.",
        },
    },
    body="""
**Owner:** Site Reliability · **Service:** postgres-primary (tier 1) · **RTO target:** 15 minutes

## When to use
The primary is unreachable for more than 2 minutes, or it is reachable but cannot accept writes
(disk full, corrupted WAL, host failure), and automatic failover did not complete.

## Preconditions
- The candidate replica `pg-replica-a` is healthy and its replay lag is below **64 MB**.
- An incident is open and an incident commander is assigned.
- You hold the `db-failover` break-glass role (see the break-glass runbook).

## Steps
1. Announce on the incident bridge: "Starting manual failover of postgres-primary".
2. Fence the old primary: `pgctl fence --node pg-primary-1` so it cannot accept writes if it comes back.
3. Check the candidate's lag: `pgctl lag --node pg-replica-a`.
4. Promote it: `pgctl promote --node pg-replica-a`.
5. Update the service endpoint: `pgctl endpoint set primary pg-replica-a`. Clients reconnect within 30 seconds.
6. Verify writes: the synthetic write probe on the database dashboard turns green.
7. Rebuild the old primary as a replica later, with a change record.

## Rollback
There is no rollback after promotion. If the promoted node fails, repeat with `pg-replica-b`.

## Escalation
If the candidate's lag is above the precondition, stop and page the database lead. Promoting a lagging
replica loses the unreplicated writes, which for ledger-service means unrecorded money movements.

## Post-failover checks
| Check | Command or signal | Expected result |
|---|---|---|
| New primary accepts writes | Synthetic write probe on the database dashboard | Green for 5 consecutive minutes |
| Old primary is fenced | `pgctl status --node pg-primary-1` | `fenced: true` |
| Remaining replica follows the new primary | `pgctl lag --node pg-replica-b` | Lag shrinking, below 32 MB within 10 minutes |
| ledger-service posting rate | Ledger postings panel | Back to the rate of the same hour last week, within 20% |
| payments-api error rate | Payments overview panel | Below 0.5% |
| Replication slots | `pgctl slots list` | No inactive slots |

## Communication
- Post every step on the incident bridge as you do it, with the time in UTC.
- Ask the communications lead to update the status page as soon as writes fail; do not wait for the failover.
- Tell Payments Engineering when writes are back, so they can start the ledger reconciliation run early.

## Known failure modes
- **Automatic failover did not start because the host still answered pings.** Do not wait for it once
  writes have failed for 2 minutes; fence and promote manually.
- **Clients hang after promotion.** Some services cache the old endpoint address. Restart them in the
  order ledger-service, payments-api, order-service.
- **Both replicas are lagging.** Promote neither. Page the database lead and the incident commander together.

## After the incident
1. Rebuild the failed node as a replica with a change record within 2 business days, so that two
   replicas exist again.
2. Attach the timings of each step to the postmortem; they are used to check the RTO target.
""",
)

_FAILOVER_V4 = derive(
    _FAILOVER_V3,
    doc_id="RB-024",
    version="4.0",
    updated_at="2026-07-02",
    hazard_notes={
        "near_duplicate_version": {
            "pair": "RB-023",
            "differs": "RTO target 10 min (v4) vs 15 min (v3); lag precondition 16 MB vs 64 MB; adds pool drain step and DBA lead 10-minute rule",
        },
        "split_fact": {
            "sections": ["Preconditions", "Escalation"],
            "fact": "Maximum replica lag before promotion (16 MB) is in 'Preconditions'; what to do when lag is above it is only in 'Escalation'.",
        },
    },
    replace=[
        ("**RTO target:** 15 minutes", "**RTO target:** 10 minutes · **Changed after:** INC-0525"),
        ("its replay lag is below **64 MB**.", "its replay lag is below **16 MB**."),
        ("4. Promote it: `pgctl promote --node pg-replica-a`.",
         "4. Drain the connection pools so clients fail fast instead of hanging: `pgctl pool drain --all`.\n"
         "5. Promote it: `pgctl promote --node pg-replica-a`."),
        ("5. Update the service endpoint:", "6. Update the service endpoint:"),
        ("6. Verify writes:", "7. Verify writes:"),
        ("7. Rebuild the old primary", "8. Rebuild the old primary"),
        ("stop and page the database lead.", "stop and page the database lead. If the lead has not answered within 10 minutes, the incident commander may approve promotion and accept the data loss in writing on the bridge."),
    ],
)

DOCS = [
    _FAILOVER_V3,
    _FAILOVER_V4,
    dict(
        doc_id="RB-025",
        title="Postgres Replication Lag (PGP-0217)",
        doc_type="runbook",
        owner_team="tm_sre",
        sensitivity="restricted",
        version="1.6",
        updated_at="2026-08-26",
        hazards=["exact_code_or_id"],
        hazard_notes={"exact_code_or_id": {"codes": ["PGP-0217", "PGP-0220", "pg-replica-a", "pg-replica-b"]}},
        body="""
**Owner:** Site Reliability · **Service:** postgres-primary

## Alerts
- `PGP-0217 replication_lag_high`: replay lag on any replica above 32 MB for 5 minutes.
- `PGP-0220 replication_slot_inactive`: a replication slot has had no consumer for 15 minutes; WAL is piling up on the primary.

## Diagnosis
1. `pgctl lag --all` shows send, write, flush and replay lag per replica.
2. If **send** lag is high, the network or the primary is the bottleneck.
3. If **replay** lag is high but send lag is low, the replica is busy: look for long-running analytics queries on `pg-replica-b`.
4. Check disk throughput on the replica host; replay is single-threaded and disk-bound.

## Remediation
- Long query on a replica: cancel it with `pgctl query cancel --node <node> --pid <pid>`. reporting-etl
  queries may be cancelled without asking Platform Engineering.
- Inactive slot (`PGP-0220`): if the consumer is gone for good, drop the slot after checking with its owner.
  WAL above 80% of the primary's disk is a SEV2.
- Persistent lag on `pg-replica-a` makes failover unsafe. Tell the incident channel even when there is no incident.
""",
    ),
    dict(
        doc_id="RB-026",
        title="Ledger Balance Mismatch Investigation (LDG-2207)",
        doc_type="runbook",
        owner_team="tm_eng_payments",
        sensitivity="restricted",
        version="2.0",
        updated_at="2026-05-11",
        hazards=["exact_code_or_id", "split_fact"],
        hazard_notes={
            "exact_code_or_id": {"codes": ["LDG-2207", "LDG-5002", "ledger_recon_daily"]},
            "split_fact": {
                "sections": ["Alert", "Freezing payouts"],
                "fact": "The alert threshold (USD 100 per merchant or USD 5,000 in total) is in 'Alert'; payouts for affected merchants are frozen only above USD 1,000 ('Freezing payouts').",
            },
        },
        body="""
**Owner:** Payments Engineering · **Service:** ledger-service

## Alert
The nightly job `ledger_recon_daily` compares each merchant's ledger balance with the sum of its
payment, refund, fee and payout events. It raises `LDG-2207 balance_mismatch` when the difference is above
**USD 100 for one merchant or USD 5,000 in total**.

## Common causes
1. A posting failed with `LDG-5002 posting_lock_timeout` and was not retried.
2. An event was posted twice (see INC-0610).
3. A manual adjustment was made in Atlas Console without a matching ledger entry.

## Investigation
1. Export the mismatch report from the recon job output.
2. For each merchant, list postings in the window with `ledgerctl postings --merchant <CUS-id> --since <date>`.
3. Match postings to source events by `event_id`. Postings with no event, or events with two postings, are the cause.
4. Record findings in the investigation ticket in the ESC-PAY queue.

## Correction
Corrections are posted as compensating entries with `ledgerctl adjust`, never by editing or deleting rows.
Every correction needs a second engineer to review the command before it runs.

## Freezing payouts
If the mismatch for one merchant is above **USD 1,000**, place that merchant's payouts on hold
(`payoutctl hold --merchant <CUS-id> --reason LDG-2207`) until the correction is posted.
""",
    ),
    dict(
        doc_id="RB-027",
        title="Card Acquirer Timeout Failover (PAY-5031)",
        doc_type="runbook",
        owner_team="tm_eng_payments",
        sensitivity="restricted",
        version="2.3",
        updated_at="2026-03-23",
        hazards=["whole_table", "exact_code_or_id"],
        hazard_notes={
            "whole_table": {"section": "Routing profiles", "min_rows": 4},
            "exact_code_or_id": {"codes": ["PAY-5031", "route-profile-b", "acq-corvane-eu"]},
        },
        body="""
**Owner:** Payments Engineering · **Service:** payments-api · **Changed after:** INC-0578

## Trigger
More than 2% of authorisations end in `PAY-5031 acquirer_timeout` over 5 minutes, or the acquirer status
page reports an incident.

## Routing profiles
| Profile | acq-corvane-us | acq-corvane-eu | acq-backup-halden | When to use |
|---|---|---|---|---|
| route-profile-a (default) | 70% | 30% | 0% | Normal operation |
| route-profile-b | 0% | 85% | 15% | Corvane US endpoint degraded |
| route-profile-c | 85% | 0% | 15% | Corvane EU endpoint degraded |
| route-profile-d | 0% | 0% | 100% | Both Corvane endpoints down (higher fees, see note) |

Note: acq-backup-halden (Halden Acquiring) charges a higher per-transaction rate (the rate is in the Finance vendor register,
not in this runbook) and does not support stored-credential renewals, so subscription renewals will fail while profile d is active.

## Steps
1. Identify which endpoint times out from the `acquirer` label on the timeout metric.
2. Switch profile: `payctl routing set <profile>`. The change applies within 60 seconds.
3. Watch the timeout rate. It should drop below 0.5% within 5 minutes.
4. Tell the Payments Support channel which profile is active; renewals behave differently on profile d.
5. Return to route-profile-a once the acquirer confirms recovery and 30 minutes of clean probes pass.

## Do not
Do not raise the client timeout above 8 seconds; checkout pages time out at 10 seconds.
""",
    ),
    dict(
        doc_id="RB-028",
        title="Fraud Scorer Fail-Open Mode (FRD-7001)",
        doc_type="runbook",
        owner_team="tm_eng_payments",
        sensitivity="restricted",
        version="1.7",
        updated_at="2026-10-01",
        hazards=["split_fact", "exact_code_or_id"],
        hazard_notes={
            "split_fact": {
                "sections": ["How fail-open works", "Limits on fail-open"],
                "fact": "Scoring times out after 300 ms and payments pass unscored ('How fail-open works'); fail-open may last at most 30 minutes and caps single payments at USD 1,500 ('Limits on fail-open').",
            },
            "exact_code_or_id": {"codes": ["FRD-7001", "FRD-7003"]},
        },
        body="""
**Owner:** Payments Engineering · **Service:** fraud-scorer · **Changed after:** INC-0796

## How fail-open works
payments-api asks fraud-scorer for a risk score on every authorisation. If no score arrives within
**300 ms**, the call ends with `FRD-7001 scoring_timeout` and the payment proceeds unscored. This keeps
checkout working when the scorer is slow.

## Alerts
- `FRD-7001` rate above 1% for 5 minutes.
- `FRD-7003 feature_store_stale`: the newest feature snapshot is more than 20 minutes old. Scores still
  return but are computed on stale velocity counts.

## Steps
1. Check the scorer's latency panel. CPU saturation usually means a model rollout; roll it back.
2. If the feature store is stale, restart the feature loader job; do not restart the scorer.
3. If the rate stays above 1% after 10 minutes, declare a SEV2 and inform the risk analysts.

## Limits on fail-open
- Fail-open may stay active for at most **30 minutes** in total per incident. After that, switch to
  safe mode: `fraudctl mode safe`.
- In safe mode, unscored payments above **USD 1,500** are declined with `PAY-4025`, and smaller ones pass.
- Record the start and end of fail-open in the incident timeline; risk analysts use it for the loss review.
""",
    ),
    dict(
        doc_id="RB-029",
        title="Payout Bank File Rejected (PYO-6020)",
        doc_type="runbook",
        owner_team="tm_eng_payments",
        sensitivity="restricted",
        version="1.2",
        updated_at="2026-05-27",
        hazards=["exact_code_or_id"],
        hazard_notes={"exact_code_or_id": {"codes": ["PYO-6020", "PYO-6012", "BF-"]}},
        body="""
**Owner:** Payments Engineering · **Service:** payout-scheduler · **Changed after:** INC-0481

## Trigger
The bank returns the daily payout file with status `REJECTED`. payout-scheduler raises
`PYO-6020 bank_file_rejected` with the file ID (`BF-<date>-<seq>`).

## Steps
1. Download the bank's rejection report from the bank portal. The first line gives the reason code.
2. Header or checksum error: regenerate the file with `payoutctl file rebuild BF-<id>` and resubmit.
3. One bad record (for example an invalid account number): remove it with
   `payoutctl file exclude BF-<id> --payout <po_id>`; that payout gets status `on_hold` with `PYO-6012`.
4. Resubmit before the bank's 18:00 UTC cut-off to pay merchants the same day.
5. If the cut-off is missed, tell Payments Support: payouts arrive one business day late.

## Never
Never edit the file by hand. The file signature covers every byte.
""",
    ),
    dict(
        doc_id="RB-030",
        title="Rotating Token Signing Keys for auth-service",
        doc_type="runbook",
        owner_team="tm_eng_identity",
        sensitivity="restricted",
        version="2.1",
        updated_at="2026-06-15",
        hazards=["exact_code_or_id", "split_fact"],
        hazard_notes={
            "exact_code_or_id": {"codes": ["AUTH-1107", "KMS-IDN-03", "kid"]},
            "split_fact": {
                "sections": ["Schedule", "Emergency rotation"],
                "fact": "Planned rotation every 6 months with 48-hour overlap ('Schedule'); emergency rotation skips the overlap and logs out all sessions ('Emergency rotation').",
            },
        },
        body="""
**Owner:** Identity Engineering · **Service:** auth-service

## Schedule
Signing keys are wrapped by `KMS-IDN-03` and rotate every **6 months**. A new key is published in the
JWKS document **48 hours** before it starts signing, so that every verifier has cached it.

## Planned rotation
1. Generate the key: `authctl keys create --wrap KMS-IDN-03`. Note the new `kid`.
2. Publish it: `authctl keys publish <kid>`. Check that the JWKS endpoint lists both keys.
3. After 48 hours, make it active: `authctl keys activate <kid>`.
4. After the maximum token lifetime (24 hours) has passed, retire the old key: `authctl keys retire <old kid>`.

## Verifying
Tokens signed by an unknown or retired key fail with `AUTH-1107 token_signature_invalid`. A rise in
AUTH-1107 after step 3 means a verifier did not refresh its JWKS cache; restart it.

## Emergency rotation
If a signing key may be compromised, activate a new key immediately with no overlap and retire the old
one at once. Every session is logged out. Declare a SEV1 and involve the Security desk before starting.
""",
    ),
    dict(
        doc_id="RB-031",
        title="Responding to Refresh Token Reuse Alerts (AUTH-1203)",
        doc_type="runbook",
        owner_team="tm_eng_identity",
        sensitivity="restricted",
        version="1.3",
        updated_at="2026-03-09",
        hazards=["exact_code_or_id"],
        hazard_notes={"exact_code_or_id": {"codes": ["AUTH-1203", "INC-0519"]}},
        body="""
**Owner:** Identity Engineering · **Service:** auth-service · **Changed after:** INC-0519

## Background
Refresh tokens are single-use. When a used refresh token is presented again, auth-service revokes the
whole token family and logs `AUTH-1203 refresh_token_reuse`. One event is usually a client bug;
many events for different users are a possible token theft.

## Thresholds
| Pattern | Likely cause | Action |
|---|---|---|
| Fewer than 20 events per hour, many users, one client version | Client retry bug | Ticket to the client owner |
| More than 20 events per hour from one IP range | Token replay | Page Identity on-call and the Security desk |
| Any event for an administrator of an Enterprise account | Unknown | Security desk reviews within 1 hour |

## Steps for suspected replay
1. Block the source range at the gateway: `gwctl block --cidr <range> --ttl 24h`.
2. Export affected user IDs: `authctl audit reuse --since 24h`.
3. Force a password reset for those users. Support will receive questions; post a note in `#inc-support-sync`.
""",
    ),
    dict(
        doc_id="RB-032",
        title="SMS Provider Failover for Sign-In Codes (MFA-3301)",
        doc_type="runbook",
        owner_team="tm_eng_identity",
        sensitivity="restricted",
        version="2.0",
        updated_at="2026-09-10",
        hazards=["whole_table", "exact_code_or_id"],
        hazard_notes={
            "whole_table": {"section": "Provider routing by country", "min_rows": 5},
            "exact_code_or_id": {"codes": ["MFA-3301", "MFA-3307"]},
        },
        body="""
**Owner:** Identity Engineering · **Service:** mfa-sender · **Changed after:** INC-0814

## Alerts
- `MFA-3301 sms_provider_throttled`: the provider returns throttling errors for more than 5% of messages over 5 minutes.
- `MFA-3307 totp_drift_detected`: not a provider issue; many users' authenticator codes are off by one
  step. Usually a server clock problem on auth-service hosts.

## Provider routing by country
| Country group | Primary provider | Secondary provider | Failover allowed automatically |
|---|---|---|---|
| North America | Brightquill Messaging | Tallyhop SMS | Yes |
| European Union | Brightquill Messaging | Tallyhop SMS | Yes |
| United Kingdom | Tallyhop SMS | Brightquill Messaging | Yes |
| India | Brightquill Messaging | none | No; offer voice call instead |
| Rest of world | Brightquill Messaging | Tallyhop SMS | No; manual only |

## Manual failover
1. `mfactl route set --group <group> --provider <secondary>`.
2. Send a test code to the on-call test phone for that group.
3. Watch the delivery-receipt rate return above 97%.
4. Switch back once the primary has been healthy for 1 hour.

## Notes
Tallyhop SMS is the more expensive provider per message (Finance holds the rates). Failover for more than
24 hours must be reported to Finance and FinOps for the budget forecast.
""",
    ),
    dict(
        doc_id="RB-033",
        title="Mitigating API Gateway 502 Storms (GW-0502)",
        doc_type="runbook",
        owner_team="tm_eng_platform",
        sensitivity="restricted",
        version="1.5",
        updated_at="2026-05-02",
        hazards=["exact_code_or_id", "split_fact"],
        hazard_notes={
            "exact_code_or_id": {"codes": ["GW-0502", "GW-0504", "gw-config"]},
            "split_fact": {
                "sections": ["Triage", "Config rollback"],
                "fact": "Triage says to check the last gw-config deploy; the rollback command and the 3-minute propagation time are only in 'Config rollback'.",
            },
        },
        body="""
**Owner:** Platform Engineering · **Service:** api-gateway · **Changed after:** INC-0638

## Alerts
- `GW-0502 upstream_bad_gateway` above 1% of requests for 3 minutes.
- `GW-0504 upstream_timeout` above 1% for 3 minutes.

## Triage
1. Is the error spread across all upstream services or one? Use the `upstream` label.
2. All upstreams: the gateway itself is the problem. Check whether `gw-config` was deployed in the last hour.
3. One upstream: page the owning team and check that service's deployments.

## Config rollback
`gwctl config rollback --to previous` restores the last known-good routing config. It takes about
**3 minutes** to reach every gateway node. Do not roll back twice in a row; the second rollback goes two versions back.

## Shedding load
If upstream capacity is the problem, enable priority shedding: `gwctl shed enable --keep checkout,payments`.
Non-critical routes (search, reporting) then return 503 instead of queuing.
""",
    ),
    dict(
        doc_id="RB-034",
        title="Break-Glass Production Access",
        doc_type="runbook",
        owner_team="tm_security",
        sensitivity="restricted",
        version="3.0",
        updated_at="2026-04-14",
        hazards=["split_fact"],
        hazard_notes={
            "split_fact": {
                "sections": ["Requesting a break-glass session", "After the session"],
                "fact": "Sessions last at most 8 hours and need an IC as approver ('Requesting'); the written justification is due within 1 business day ('After the session').",
            }
        },
        body="""
**Owner:** Security and Compliance · **Audience:** on-call engineers

## What it is
Break-glass roles give temporary write access to production systems that engineers normally only read:
`db-failover`, `db-write`, `ledger-adjust`, `vault-operator`.

## Requesting a break-glass session
1. There must be an open incident (any severity) or an approved emergency change.
2. Run `bgctl request --role <role> --incident <INC id>`.
3. The incident commander approves in the tool. You cannot approve your own request.
4. The session lasts at most **8 hours**. It ends earlier when you run `bgctl end`.

## During the session
All commands are recorded. Do not share the session terminal; a second engineer needs their own session.

## After the session
Write a short justification in the incident record within **1 business day**: what you changed and why.
Security reviews every session monthly; sessions without a justification are escalated to the engineer's director.
""",
    ),
    dict(
        doc_id="RB-035",
        title="Unsealing the Secrets Vault After a Restart",
        doc_type="runbook",
        owner_team="tm_security",
        sensitivity="restricted",
        version="1.1",
        updated_at="2025-12-19",
        hazards=[],
        hazard_notes={},
        body="""
**Owner:** Security and Compliance · **Audience:** vault operators

## When
The vault cluster restarted (planned maintenance or node failure) and reports `sealed: true`. While sealed,
services cannot fetch new secrets; services with cached secrets keep running for up to 1 hour.

## Steps
1. Confirm the seal state on all three nodes with `vault status`.
2. Gather three of the five unseal key holders on the vault operators call.
3. Each holder runs `vault operator unseal` on the first node and enters their share. Shares are never typed into chat.
4. Repeat on the other two nodes.
5. Check that the cluster leader is elected and that the audit device is enabled.

## Afterwards
Post the start and end time of the sealed period in the security channel. If the vault was sealed for more
than 45 minutes, check services with short-lived database credentials; they may need a restart.
""",
    ),
    dict(
        doc_id="RB-036",
        title="Replacing a Failed Event Bus Broker",
        doc_type="runbook",
        owner_team="tm_sre",
        sensitivity="restricted",
        version="1.8",
        updated_at="2026-11-25",
        hazards=["split_fact", "exact_code_or_id"],
        hazard_notes={
            "split_fact": {
                "sections": ["Preconditions", "Disk usage alarms"],
                "fact": "Under-replicated partitions must be 0 on other brokers before replacing ('Preconditions'); broker disks above 85% block reassignment ('Disk usage alarms').",
            },
            "exact_code_or_id": {"codes": ["EVB-0007", "evb-broker-4"]},
        },
        body="""
**Owner:** Site Reliability · **Service:** event-bus · **Changed after:** INC-0763

## When
A broker host has failed permanently, or `EVB-0007 broker_disk_failed` has fired.

## Preconditions
- Apart from partitions led by the failed broker, there are **0 under-replicated partitions** on the cluster.
- A change record exists, or the work is part of an incident.

## Steps
1. Mark the broker as decommissioned: `evb broker decommission --id <n>`.
2. Provision the replacement with the same broker ID from the broker template (for example `evb-broker-4`).
3. Start it and wait until it has joined the cluster.
4. Reassign partitions back to it: `evb reassign --to <n> --throttle 100MB`.
5. Watch under-replicated partitions fall to 0. Expect about 40 minutes per terabyte.

## Disk usage alarms
If any other broker's disk is above **85%**, do not start the reassignment: the extra replication traffic can
fill it. First shorten retention on the largest non-critical topic to 24 hours, as done in INC-0763.
""",
    ),
    dict(
        doc_id="RB-037",
        title="Observability Ingestion Drops (OBS-0310)",
        doc_type="runbook",
        owner_team="tm_sre",
        sensitivity="restricted",
        version="1.0",
        updated_at="2026-09-03",
        hazards=["exact_code_or_id"],
        hazard_notes={"exact_code_or_id": {"codes": ["OBS-0310", "OBS-0315"]}},
        body="""
**Owner:** Site Reliability · **Service:** observability-stack

## Alerts
- `OBS-0310 ingestion_dropped`: the collectors dropped more than 0.5% of log or metric batches in 10 minutes.
- `OBS-0315 cardinality_limit`: one service is producing more than 200,000 active metric series.

## Why it matters
Dropped telemetry hides incidents. Alerts based on missing data may stay silent.

## Steps
1. Find the top sender on the ingestion panel. A sudden 10x rise usually means debug logging was left on.
2. Ask the owning team to lower the log level, or apply the per-service cap: `obsctl cap set --service <name> --mbps 20`.
3. For `OBS-0315`, find the label with the most values (often a request ID used as a label) and drop it with a relabel rule.
4. Note the time window of lost telemetry in any incident open at that time.

## Cost note
Ingestion is billed per GB by Glintmetrics, so a service left at debug level for a full day shows up on the
monthly bill. FinOps reviews the cap list monthly; the cost figures are in the Finance cost reports, not here.
""",
    ),
    dict(
        doc_id="RB-038",
        title="Cleaning Up Duplicate Orders (ORD-5133)",
        doc_type="runbook",
        owner_team="tm_eng_fulfillment",
        sensitivity="restricted",
        version="1.1",
        updated_at="2026-12-14",
        hazards=["exact_code_or_id", "split_fact"],
        hazard_notes={
            "exact_code_or_id": {"codes": ["ORD-5133", "INC-0906", "dup_candidates"]},
            "split_fact": {
                "sections": ["Detecting duplicates", "Refunding the buyer"],
                "fact": "Duplicates are orders with the same cart hash within 120 seconds ('Detecting duplicates'); refunds go through payments-api automatically and never directly in the ledger ('Refunding the buyer').",
            },
        },
        body="""
**Owner:** Fulfilment Engineering · **Service:** order-service · **Changed after:** INC-0906

## Detecting duplicates
order-service flags `ORD-5133 duplicate_order_suspected` when two orders from the same buyer session
have the same cart hash within **120 seconds**. The query `dup_candidates` in the fulfilment notebook
lists all flagged pairs for a time range.

## Steps
1. Run `dup_candidates` for the incident window and export the pairs.
2. For each pair, confirm that neither order has shipped. Shipped duplicates are handled by support with the merchant.
3. Cancel the **later** order of each pair with `orderctl cancel --order <id> --reason duplicate`.
4. Post the list of cancelled orders in the incident channel for Orders and Fulfilment Support.

## Refunding the buyer
Cancelling a captured order triggers a refund through payments-api automatically. Never post a refund
directly in ledger-service; it would not reach the card network.

## Prevention
Since INC-0906, the checkout client sends an idempotency key per cart. Old app versions do not,
which is why the 120-second check remains.
""",
    ),
    dict(
        doc_id="RB-039",
        title="Month-End Cloud Cost Close",
        doc_type="runbook",
        owner_team="tm_finance",
        sensitivity="restricted",
        version="2.1",
        updated_at="2026-12-15",
        hazards=["whole_table", "split_fact"],
        hazard_notes={
            "whole_table": {"section": "Close calendar", "min_rows": 7},
            "split_fact": {
                "sections": ["Close calendar", "Accruals for late invoices"],
                "fact": "The final report and recharges are posted on business day 10 ('Close calendar'); late invoices are accrued at the trailing 3-month average ('Accruals for late invoices').",
            },
        },
        body="""
**Owner:** Finance and FinOps · **Audience:** FinOps analysts

## Purpose
Produce the monthly cloud cost report and the recharges to cost centers. The draft report and draft
recharge statements go out on business day 5; the final report and final recharges follow on business day 10,
as set in the apportionment method (POL-021).

## Close calendar
| Business day | Task | Output |
|---|---|---|
| 1 | Export the provider bill (Nimbusfield Cloud) and SaaS invoices (Glintmetrics, Brightquill Messaging) | Raw cost files |
| 2 | Tag-coverage check: untagged spend must be below 3% | Tag report |
| 3 | Export apportionment drivers (see the apportionment method) | Driver file |
| 4 | Compute recharges and draft the report | Draft report |
| 5 | Send the draft report and draft recharge statements to owner teams | Draft statements |
| 5-9 | Owner teams query the draft (5 business days) | Query log |
| 10 | Publish the final report and post the final recharges | Final report |

## Accruals for late invoices
If an invoice has not arrived by business day 4, accrue it at the **trailing 3-month average** for that
vendor line, and mark the report "preliminary". Replace the accrual with the real amount in the next close
and publish a final version of the earlier report if the difference is above USD 10,000.

## Untagged spend
Untagged spend above 3% blocks the close. Ask SRE to tag the resources; do not guess the owner.
""",
    ),
    dict(
        doc_id="RB-040",
        title="Backfilling Late Reporting Partitions (ETL-7705)",
        doc_type="runbook",
        owner_team="tm_eng_platform",
        sensitivity="restricted",
        version="1.2",
        updated_at="2026-11-12",
        hazards=["exact_code_or_id"],
        hazard_notes={"exact_code_or_id": {"codes": ["ETL-7705", "ETL-7712", "INC-0780"]}},
        body="""
**Owner:** Platform Engineering · **Service:** reporting-etl · **Changed after:** INC-0780

## Alerts
- `ETL-7705 partition_late`: a daily partition has not landed by 04:00 UTC.
- `ETL-7712 row_count_anomaly`: a partition landed with less than 70% of the trailing 7-day median row count.

## Steps
1. Find the failed task in the scheduler and read its last log lines.
2. Source replica unavailable: wait for `pg-replica-b` to recover; do not point the job at the primary.
3. Re-run the day: `etlctl backfill --date <YYYY-MM-DD> --table <table>`.
4. For `ETL-7712`, compare counts per source table before re-running; a short partition is often a source
   outage, not an ETL bug.

## Month-end
On the last 2 days of the month, Finance depends on these partitions for the cost close. A late partition
then counts as SEV3 and the on-call engineer must tell FinOps the expected landing time.
""",
    ),
]
