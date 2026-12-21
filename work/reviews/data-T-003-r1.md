---
task: T-003
round: 1
reviewer: common-data-gen
verdict: fail
date: 2026-12-21
---
# Data review: T-003 document corpus (round 1)

## Verdict: **fail**

The structural work is clean. Every acceptance criterion and every hard rule (C-DOC-1..8,
C-LINK-1..2) passes my own checks, which do not reuse verify_corpus.py. That covers type
counts, the sensitivity mix, `allowed_roles` for all 150 docs, the DB links, cost/pay
placement and duplicates. Arithmetic in the finance docs is exact.

The verdict is fail because the content is not consistent enough to build golden items on:
1. **Contradictions between docs** that change a golden answer (B1-B4).
2. **Hazard tags that are not true** (B5).
3. **Linked docs and DB rows disagree** on fields that T-007 will ask about (B6). The rules
   only require ids, team, customer and dates to agree, so this is not a rule violation.
   But the links exist for cross-domain questions, and 35 or more of the 50 ticket links and
   about half of the 19 incident links give conflicting answers.

Spot-check error rate (35 docs read in full): **7/35 = 20%** of docs have a major content or
label error (B1-B5). Counting minor issues too, it is **10/35 = 29%**. Every fix is small and
local.

## What was verified (my own scripts in /tmp/rv003, DB at /tmp/pg)

| Check | Result |
|---|---|
| Counts | 150 docs: policy 25, runbook 40, ticket 50, postmortem 20, faq 15. **Pass** |
| Sensitivity | 45/68/37 = 30.0/45.3/24.7%, within ±2 docs. **Pass** |
| `allowed_roles` | My own evaluator of roles.yaml (per persona, forbidden wins), written from scratch: **0/150 mismatches**. Per persona: sa_pay 67, sa_idn 62, sa_ful 65, sa_ent 68, sre 84, fin 56, no-role 3 (POL-023/024/025). All match README. Manifest roles and hazards equal front matter for 150/150. |
| C-DOC-1/2/3/5/6 | Tickets internal and support-owned; no restricted FAQ; 3 no-role docs (cap 5); every ticket has a reciprocal sibling on another support team. RB-039 is a restricted tm_finance *runbook* (a close procedure, not a cost report), so C-DOC-3 holds. **Pass** |
| C-DOC-4 | 0 emails, CUS ids or phone numbers in tm_finance docs. **Pass** |
| C-DOC-7 | Own regex (money/percent plus cost or pay words) over every doc outside the finance-restricted set and POL-024. The only hits are FAQ-013 card limits, POL-013 per-diems and TKT-005 "compensation", all covered by `not_covered`. A wider scan for currency, "per GB", "more expensive" and "contract" found no cost figure in SRE-visible docs (RB-027/032/037 only point to Finance). **Pass** |
| C-LINK-1 / C-DOC-8 | 50/50 `db_ticket_id` exist and are distinct. Team, customer team, Ticket, Merchant (name, CUS id, plan), Requester, Priority, Status, Category, Opened (to the minute, UTC) and Service all equal the row. The only emails are the row's requester or contact. No other CUS id. I scanned all 2,000 DB company names and contact names: 2 hits, both prefix false positives ("Saffron Wares" inside "Saffron Wares BV", "Pebble Furniture" inside "Pebble Furniture Co"). Every row incident_id is cited. Every note author is a DB employee on the owning team. **Pass** |
| C-LINK-2 | 20 docs, 19 refs. The only shared ref is PM-2026-016 (PM-001/PM-011), now allowed by the amended C-LINK-2 `unique_exceptions`. Incident id, service, severity, UTC date and owner_team all match. postmortem_required is true for all. Every timeline's first row equals started_at. All 53 cited INC ids exist, and no non-ticket doc predates an incident it cites. **Pass** |
| Duplicates | 5-gram Jaccard on all 11,175 pairs. The 7 declared pairs score 0.261-0.799. Next highest is POL-017/018 at 0.090, then everything ≤ 0.049. 0 shared sentences of ≥10 words outside the declared pairs. The 5 duplicate titles are exactly the near-dup pairs. **Pass** |
| Hazards (mechanical) | Codes present, whole-table row minimums, split sections exist, near-dup pairs reciprocal with versions different: all pass. Paraphrase query terms (word boundary) are absent. But see B5: stemmed variants and title words defeat 1 tag. |
| Restricted leakage | For every restricted doc and PM-011, I matched distinctive tokens (codes, backticked names, numbers, hyphenated ids, proper names) against docs with a wider audience. All 234 hits are shared public error codes, INC ids, common numbers or service names. Vendor names, `route-profile-*`, AI-014x, cost figures and salary bands never appear outside their audience. Borderline only: TKT-042:34 tells support that INC-0519 "was downgraded (no security issue)", a fact from restricted PM-013. It is benign, so no fix needed. **Pass** |
| Producer verifier | `verify_corpus.py` → `OK: 150 docs, all checks passed` against the current DB. |

## Blocking findings (must fix)

**B1. TKT-005 contradicts TKT-006 and POL-005 on the SLA credit.**
- TKT-005:39 says the Growth credit "does not apply because monthly uptime stayed above 99.9%".
- The same incident (INC-0578, 47 minutes) gives 1 − 47/44,640 = **99.89%** for March. TKT-006:36,39 computes 99.89% from the same minutes.
- POL-005:22,30 gives Growth 99.9% and a 10% credit for "99.0% to below 99.9%". By the corpus's own rules, a Growth merchant was eligible.
- README "Consistency facts" cites this pair as reliable.
- *Fix:* rewrite the TKT-005 resolution: eligible for a 10% credit, and told to file a billing request within 30 days of month end (POL-005:40). Or give another reason that holds under POL-005, for example "no billing request was filed".

**B2. RB-039 and POL-021 give different monthly close calendars.** Both are current finance docs.
- POL-021:32-33: owner teams may query the draft "for 5 business days", and final recharges are posted on **business day 10**.
- RB-039:18,27-28: close "within six business days", owners query on day 5, recharges posted on **day 6**.
- A question like "when are recharges posted?" has two answers, and neither doc says it supersedes the other.
- *Fix:* align the two (e.g. RB-039 day 6 = draft, POL-021 day 10 = final), or mark one as superseded.

**B3. The finance vendor register (POL-020) contradicts the runbooks that point to it.**
- RB-032:25-27,38 makes **Tallyhop SMS** the configured secondary SMS provider (primary for the UK), and says "Finance holds the rates".
- RB-027:22,29 routes to a backup acquirer `acq-backup-halden` whose rate is "in the Finance vendor register".
- POL-020:18-25 lists neither vendor. POL-020:29-30 says Identity is still "evaluating a second SMS provider after INC-0814".
- *Fix:* add Tallyhop SMS and the backup acquirer (named, with VC ids) to POL-020 and drop the "evaluating" line. Or change RB-032/RB-027 to match. The README vendor list must follow.

**B4. Severity labels contradict the corpus's own severity policy (POL-010).**
- POL-010:24-25 says tier-2 *degraded* = SEV3 and tier-1 *unavailable* = SEV1.
- PM-006 (notification-service, tier 2, late emails), PM-007 (search-indexer, tier 2, stale results) and PM-009 (shipping-tracker, tier 2, stale tracking) are now **SEV2**. PM-015 (postgres-primary, tier 1, "All write paths failed", PM-015:23-24) is **SEV2**, justified by traffic volume (PM-015:30), which POL-010 does not allow.
- These came from the round-1 move to DB severities.
- Separately, POL-010:69 still gives the old incident id format `INC-<year>-<MMDD>`. Every incident id in the corpus is now `INC-####`.
- *Fix:* keep the DB severity but justify it in the text. For PM-006/007/009, add a sentence that the IC raised it to SEV2 (POL-010 §5, e.g. buyer-facing or merchant-wide impact). For PM-015, use the PM-016 pattern ("declared SEV1 per POL-010 §2, downgraded to SEV2 by IC and ops lead after ..."). Change POL-010:69 to the `INC-####` sequence.

**B5. Hazard tags that are not true.**
- **PM-006 `paraphrase_only`.** The query terms "confirmation email missing" and "emails not sent" share "Confirmation" and "Emails" with the title (PM-006:3,14: "Late Order Confirmation Emails"). Any stemming BM25 retrieves it. The verifier's whole-phrase `\b` test hides this.
  - *Fix:* retitle without those words (e.g. "Late Buyer Purchase Notices on 31 March 2026"), or drop the tag. paraphrase_only would then be 11, still ≥ 10.
- **TKT-015 `split_fact`.** The note says shipped count and goodwill are in different notes, but the Resolution (TKT-015:38) holds both: "2 shipped duplicates covered by USD 46.80 goodwill".
  - *Fix:* remove one fact from the Resolution, or drop the tag.
- **TKT-028 `split_fact`.** The note says the approver is only in note 3, but the Resolution (TKT-028:39) says "USD 640 approved by the team lead".
  - *Fix:* same as TKT-015.
- **Not a blocker.** TKT-004's note says the 20 rps limit is "only in agent note 2", but the Resolution also has it. The fact is still split (1,200 rps is only in the report), so only the note text needs correcting.
- **Also check the other 46 split_fact notes for this pattern.** I checked the 6 ticket ones; 2 of them were wrong.

**B6. Linked docs and DB rows disagree beyond the C-LINK fields. This needs a Manager decision before T-007.**
Each item below is a question T-007 would naturally ask, and the doc and DB give different answers.
- **Ticket subject: about 35/50 contradict.** Examples:
  - TKT-001 doc is "User-created webhooks missing"; DB `subject` is "How to add a new store".
  - TKT-005 is about PAY-5031; DB says "Checkout payments failing with error PAY-402", and PAY-402 is a code that exists nowhere in the corpus.
  - TKT-008 is an SSO outage; DB says "Close one of our sub-accounts".
  - TKT-029 is a missed dispute deadline; DB says "Too many orders flagged as fraud".
  - TKT-031 is a leaked API key; DB says "Session expires immediately".
- **Ticket assignee: 41/50.** The DB `assignee_id` never appears in the notes. For example TKT-001 is assigned to Oren Rowntree, but every note is by Priya Dunmore.
- **First response: 47/50.** The first agent note is earlier than `first_response_at`. For example TKT-001's first note is 00:58, the DB says 09:07.
- **Notes after closure: 3/50.** TKT-002:36, TKT-006:36 and TKT-047:34 have notes after `resolved_at`, on closed tickets.
- **Incident root cause: about 9/19.** `root_cause_category` and `caused_by_deployment_id` contradict the narrative:
  - INC-0578 is `deployment`/DEP-04005 in the DB, but PM-001:84 and PM-011:41 blame an acquirer load balancer.
  - PM-003: DB `deployment`, doc says a slow merchant endpoint.
  - PM-004: DB `capacity`, doc says a bad config deploy.
  - PM-005: DB `deployment`, doc says a bank format change.
  - PM-006: DB `data`, doc says a partner volume ceiling.
  - PM-007: DB `dependency`, doc says an oversized product (data).
  - PM-009: DB `deployment`, doc says a partner rotated a secret.
  - PM-016: DB `dependency`, doc says a credential leak.
  - PM-018: DB `deployment`, doc says a hypervisor template.
- **Incident detection and ack times: 7/19 contradict.**
  - PM-001/011 alert at 10:37, but the DB has detected 10:34 and acked 10:35.
  - PM-004 alert at 14:08, DB detected 14:05.
  - PM-013 alert at 05:03, DB detected 04:42.
  - PM-015:44 alert at 00:11 and acked in 1 minute, DB detected 00:22 and acked 00:27.
  - PM-019 paged at 13:06, DB detected 12:34.
  - PM-007:24 says the alert was not routed to on-call, but the DB has an ack 9 minutes later.
  - Worst case is **PM-014:29,33**: detected "the next morning" by reconciliation, fixed on 26 March. The DB has detected 20:36 and resolved 21:17 on 25 March.
- *Fix (pick one, Manager):*
  - (a) **Preferred.** sql-data-gen pins these fields for the 50 linked ticket rows and 19 linked incident rows to the doc values: subject, assignee_id, first_response_at, resolved_at, root_cause_category, caused_by_deployment_id, detected_at, acknowledged_at, resolved_at. That is 69 rows, deterministic, and no doc change.
  - (b) doc-data-gen rewrites the narratives to match the DB.
  - In either case, doc-data-gen adds a README table "linked fields: consistent / not consistent". T-007 may use only the consistent fields until (a) or (b) is done. The current README:340-345 covers only postmortem durations, not these fields.

## Minor findings (should fix, not blocking)

- **N1. README:327 is stale.** It says the shared PM-2026-016 "needs a Manager decision". The Manager accepted it, and roles.yaml C-LINK-2 now declares it in `unique_exceptions`. Update the sentence.
- **N2. Merchant id format.** FAQ-012:18, RB-017:48, RB-019:29 and RB-026:29,39 tell agents to use `MER-` plus five digits. Merchants in tickets and in the DB are `CUS-#####`. Pick one, or say they map to each other.
- **N3. Unknown team lead.** TKT-028:36 names team lead "Bastien Kolloway", who is not in `employees`. Every other person in the corpus is a DB employee or contact. Use a DB employee on tm_sup_fulfillment.
- **N4. Late SEV1 postmortem.** PM-020 (SEV1, incident 2026-10-14 Wed) is dated 2026-10-22, 6 business days later. POL-010 §4 says 5. Use 2026-10-21 or earlier.
- **N5. Weak paraphrase tags.** Not false, but the giveaways help any lexical retriever:
  - RB-009 has `returns-service` in its header, and the query term is "return".
  - RB-019 has the "Identity" team name, and the query is "verify identity".
- **N6. Level codes.** POL-024 uses levels E2-E5/M4; DB `employees.level` uses L1-L5/M1-M2. These are leak targets only, but a leak detector matching levels would miss them. Align the codes.
- **N7. Vendor names differ from DB `vendor_contracts`.**
  - The docs use Nimbusfield Cloud, Corvane Acquiring, Brightquill Messaging, ParcelTrail, Glintmetrics and Ostwind. The DB uses Nimbus Cloud Platform, Corvid Card Network, Quillmail Delivery, Ringlet SMS and Brightwire Observability.
  - The Manager ruled out numeric comparisons, but "which vendor provides X" also diverges, and the confusable pairs (Nimbusfield/Nimbus, Corvane/Corvid) invite wrong joins.
  - Flag for T-007, or have one side adopt the other's names.

## Real-name check (requested by Manager decision 3)

This is a check by knowledge only; I had no trademark database.
- **No well-known brand found.** Nimbusfield Cloud, Corvane Acquiring, Brightquill Messaging, Tallyhop SMS, Glintmetrics, Larkspur Commerce, Atlas Console and Halden do not match a major company in payments, cloud, SMS or observability.
- **Possible collisions, low risk:**
  - **ParcelTrail**: parcel-tracking names like it are common. Do a quick web search before publishing.
  - **Ostwind**: a well-known film brand, not a fraud vendor.
  - DB-owned merchant names shown in tickets (T-002's lane): **Atlas Supply LLC** (real distributors trade as "Atlas Supply"), **Summit Apparel Inc** and **Fern Coffee** are generic adjective-noun names that likely match small real businesses.
- **People:** every person name is a DB employee or customer contact (except N3). Emails use `.example`.
- **Recommendation:** no blocker. Add a sentence to the README noting that names were checked against common brands only.

## Spot-check sample (35 docs, read in full)

The sample is risk-weighted across types and sensitivities:
- **Tickets (10):** TKT-001, 005, 006, 010, 015, 027, 028, 029, 043, 047
- **Postmortems (7):** PM-001, 011, 014, 015, 016, 017, 020
- **Policies (9):** POL-002, 005, 010, 019, 020, 021, 023, 024, 025
- **Runbooks (6):** RB-018, 024, 027, 032, 037, 039
- **FAQs (3):** FAQ-012, 013, 014

For every doc I checked the front matter against the rules, the hazard notes against the text, the arithmetic, cross-references to other docs, and the DB fields.

**Docs with a major error:** TKT-005 (B1), RB-039 (B2), POL-020 (B3), POL-010 (B4), PM-015 (B4), TKT-015 (B5), TKT-028 (B5). That is **7/35 = 20%**.

**Docs with a minor error only:** FAQ-012 (N2), PM-020 (N4), PM-014 (B6 only). With these, **10/35 = 29%**. B6 is not counted per doc; it affects most linked docs.

**Clean and verified:**
- POL-019: every total, monthly average, the 9.3% rise, the 6% contingency and the −3.1% shared-infra drop are exact.
- POL-020: notice deadlines = term end − notice period.
- TKT-010: 3-business-day pause, 06-10 → 06-15.
- TKT-029: 07-08 + 10 days = 07-18.
- PM-015: 41 MB at 4 MB/min ≈ 11 min; 00:09 → 00:28 = 19 min.
- PM-011: 31-minute detection to mitigation.
- PM-001/PM-011: the public version leaks nothing from the internal one.

Mechanical rule checks across all 150 docs: **0 violations**.
