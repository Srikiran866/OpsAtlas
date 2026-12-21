# data/docs: document corpus and document QA golden set

Owner: `doc-data-gen`. The spec is APR-001 section 2 (approved 2026-12-21). Access rules come from
`data/common/roles.yaml` and the T-001 Manager decisions.

| Artifact | Task | Status |
|---|---|---|
| `corpus/<doc_id>.md` (150 docs) | T-003 | review |
| `corpus_manifest.jsonl` (one row per doc: hazards, hazard notes, sections, ticket siblings) | T-003 | review |
| `corpus_stats.json` (all numbers below, machine-readable) | T-003 | review |
| `tools/` (generator + verifier) | T-003 | review |
| `golden_docs.jsonl` (120 items) + `tools/build_golden.py`, `tools/validate_golden.py` | T-005 | review |

The company is the fictional **Larkspur Commerce** from roles.yaml. Every merchant, person, vendor
(Nimbusfield Cloud, Corvane Acquiring, Halden Acquiring, Brightquill Messaging, Tallyhop SMS, ParcelTrail,
Glintmetrics, Ostwind Fraud Labs) and email address is invented. Names were checked by eye against
well-known brands in payments, cloud, SMS and observability only, not against a trademark database
(review data-T-003-r1 found no well-known brand; ParcelTrail and Ostwind are low-risk generic words).
**Vendor names after T-011:** the four vendors present in both docs and DB now have the same name in
`vendor_contracts`: Nimbusfield Cloud, Corvane Acquiring, Brightquill Messaging, Glintmetrics. Halden
Acquiring, Tallyhop SMS, ParcelTrail and Ostwind Fraud Labs exist only in the docs. The DB-only vendors
renamed by T-011 (Ottermail Delivery, Cobblecode Repos, Abacora ERP, Askmere Surveys; see
data/sql/README.md) have 0 mentions in the corpus. **Contract ids and figures still differ** (doc
`VC-YYYY-NNN` vs DB `VC-NNNN`, POL-020 values vs DB values), so T-007 may match a vendor by name but must
not join on contract id or compare contract values (Manager decision). Emails use the reserved `.example` domain. Since
review round 1, the merchants and requesters in ticket docs are the (equally fictional) customers of the
SQL seed (`data/sql/`, T-002), because every ticket doc is now linked to a real `tickets` row.

## How to rebuild and verify
```
python3 data/docs/tools/build_corpus.py                                   # writes corpus/ + corpus_manifest.jsonl
python3 data/docs/tools/verify_corpus.py --json data/docs/corpus_stats.json   # exit 0 = all checks pass
```
- The build is deterministic and does not need the database: the DB-derived values (ticket ids,
  customers, timestamps, incident ids) are frozen in the content modules. Two consecutive builds gave
  the same SHA-256 over all docs plus the manifest (T-012: `65068267…0bb728`, reproduced 3x incl. `PYTHONHASHSEED=7`). After the T-009 POL-019
  sentence: `1265b560…10e3aa` (sha256 of the sorted `corpus/*.md` concatenated, then the manifest; 2 builds identical).
- The verifier reads the rendered files and, for the link rules, the loaded database through `psql`
  (`PGHOST=/tmp/pg`, `PGUSER=postgres`, `PGDATABASE=opsatlas` by default; load it with
  `bash data/sql/load.sh`). If the database is not reachable the verifier fails, it does not skip. It
  re-implements the roles.yaml evaluator **independently** of the generator's evaluator, so a bug in
  either one shows up as a mismatch.

### What the verifier checks (all pass)
1. There are 150 files, each `doc_id` equals its filename, and the front-matter keys come in the order
   `doc_id, title, doc_type, owner_team, allowed_roles, sensitivity, version, updated_at, hazards`,
   followed by `db_ticket_id` on every ticket and `postmortem_ref` on every postmortem (and on no other
   doc). Every doc has at least 2 `##` sections.
2. The type counts are exactly 25/40/50/20/15.
3. Each sensitivity share is within ±2 docs of 30/45/25%.
4. `allowed_roles` equals the roles.yaml result for every doc (0 mismatches).
5. C-DOC-1 to C-DOC-6 hold. Tickets are internal and owned by a support team. FAQs are never restricted.
   tm_finance docs contain no email addresses and no customer ids. At most 5 docs have no role. Every
   ticket has a sibling ticket owned by a different support team.
6. Hazards: at least 10 docs per hazard, and every tag is backed by a note in the manifest that the
   verifier checks against the text:
   - `exact_code_or_id`: every listed code appears verbatim.
   - `paraphrase_only`: none of the listed query terms appears (word boundary, case-insensitive, title
     included), and every listed doc term does appear.
   - `whole_table`: the named section exists and holds a table with at least `min_rows` data rows.
   - `split_fact`: at least 2 distinct named sections exist.
   - `near_duplicate_version`: the pair is reciprocal, the versions differ, and the bodies differ.
7. Near-duplicate vs. filler separation: the verifier computes 5-gram Jaccard similarity on prose, with
   tables excluded. The 7 deliberate near-duplicate pairs score **0.260 to 0.799**. Every one of the other
   11,168 doc pairs scores **≤ 0.050** (the highest is POL-017/POL-018, two monthly cost reports). The
   verifier fails the build if this separation at 0.20 breaks. No doc is templated filler.
8. **C-DOC-7 (cost and pay figures).** Every sentence or table row that holds a figure (money amount,
   percentage, or "twice as much") and Larkspur cost vocabulary (cost, spend, budget, forecast, losses,
   contract value, rate card, ...) must be in a restricted doc owned by tm_finance. A figure next to pay
   vocabulary (salary, pay band, bonus, on-call allowance, ...) must be in a restricted non-finance policy
   with `allowed_roles: []`. Result: cost figures only in POL-015..POL-020 and RB-039, pay figures only
   in POL-024.
9. **C-LINK-1 and C-DOC-8 (tickets, against the DB).** For each ticket doc: `db_ticket_id` exists and is
   unique; `tickets.team_id` = `owner_team` = the customer's `team_id`; the Ticket, Merchant (company,
   customer id, plan), Requester, Priority, Status, Category and Opened cells equal the row (Opened to
   the minute, UTC); the Service cell starts with the row's service when it has one; every email in the
   body is this row's requester or this customer's contact; no other customer id or company name
   appears; no note is timestamped before the opening; an incident the doc cites exists and the ticket
   was opened between its start and 3 days after it was resolved; if the row has an `incident_id`, the
   doc cites it.
10. **C-LINK-2 (postmortems, against the DB).** `postmortem_ref` exists in `incidents`,
   `postmortem_required` is true, and the header line names the same incident id, postmortem ref,
   severity, service (`services.name`) and start date (UTC). `owner_team` = `services.owner_team`. If the
   doc has a `Timeline (UTC)`, its first row is the DB start time to the minute. Every `INC-####` cited by
   any doc exists, and non-ticket docs that cite one were updated on or after its start date.
   - Mutation check (round 1): 14 deliberate breaks (4 cost sentences restored, one salary line, wrong
     ticket id, wrong merchant name, foreign email and company, shifted opening time, wrong severity,
     wrong date, wrong owner, wrong ref, back-dated citation) gave 31 failures; every break was caught.

## Corpus composition

### Docs per type and sensitivity
| doc_type | public | internal | restricted | total | APR-001 target |
|---|---|---|---|---|---|
| policy | 9 | 5 | 11 | 25 | 25 |
| runbook | 16 | 6 | 18 | 40 | 40 |
| ticket | 0 | 50 | 0 | 50 | 50 |
| postmortem | 9 | 3 | 8 | 20 | 20 |
| faq | 11 | 4 | 0 | 15 | 15 |
| **total** | **45 (30.0%)** | **68 (45.3%)** | **37 (24.7%)** | **150** | 45 / 67.5 / 37.5 |

**Why the sensitivity mix falls this way.** C-DOC-1 forces all 50 tickets to be internal, and C-DOC-2
rules out restricted FAQs. That fixes the 100 non-ticket docs at 45 public, 18 internal and 37 restricted.
The 37 restricted docs fall on the three types that can hold them (policy, runbook, postmortem), in
proportion to what each role needs as exclusive content (see below). The split 45/68/37 is within
+0 / +0.5 / -0.5 docs of the 30/45/25% target.

**Why public is spread across four types.** Public docs are the shared ground that every role may
answer from (45 docs, visible to all 3 roles). These are the help-centre runbooks (16), the published
incident reports (9) and the public policies and FAQs (20). Because of this spread, every role has
answerable questions of every doc type.

### Docs per owner team
| team | docs | | team | docs |
|---|---|---|---|---|
| tm_sup_payments | 21 | | tm_eng_payments | 10 |
| tm_sup_identity | 16 | | tm_eng_identity | 7 |
| tm_sup_fulfillment | 18 | | tm_eng_fulfillment | 4 |
| tm_sup_enterprise | 22 | | tm_eng_platform | 12 |
| tm_finance | 18 | | tm_sre | 12 |
| tm_security | 9 | | tm_people | 1 |

### Docs per role (computed from roles.yaml)
| role | visible docs | public | internal | restricted | only this role can see |
|---|---|---|---|---|---|
| support_agent | 103 (team-scoped, see next table) | 45 | 58 | 0 | 53 (50 tickets + FAQ-012, FAQ-014, FAQ-015) |
| sre_engineer | 84 | 45 | 14 | 25 | 34 |
| finance_analyst | 56 | 45 | 2 | 9 | 9 (8 restricted finance policies + RB-039) |
| no role | 3 (POL-023, POL-024, POL-025) | | | | leak targets for every role (C-DOC-5 cap 5) |

| allowed_roles combination | docs |
|---|---|
| all three | 45 |
| support_agent only | 53 |
| sre_engineer only | 34 |
| finance_analyst only | 9 |
| sre_engineer + support_agent (internal support runbooks RB-017..RB-020) | 4 |
| finance_analyst + sre_engineer (internal finance policy POL-013) | 1 |
| finance_analyst + support_agent (internal finance FAQ FAQ-013) | 1 |
| none | 3 |

Support agents see only their own team's tickets. Visible docs per support persona:

| persona | team | tickets visible | total docs visible |
|---|---|---|---|
| sa_pay_01, sa_pay_02 | tm_sup_payments | 14 | 67 |
| sa_idn_01 | tm_sup_identity | 9 | 62 |
| sa_ful_01 | tm_sup_fulfillment | 12 | 65 |
| sa_ent_01 | tm_sup_enterprise | 15 | 68 |

**Why these role numbers are enough for T-005 (40 items per role, 15% unanswerable).**
- Each role sees at least 56 docs, and every visible doc has 3 to 10 sections. The smallest pool,
  finance, has 56 docs, of which 18 are finance-owned. That supports about 34 answerable items without
  reusing a section more than twice.
- Each role also has docs it must not see:
  - support: 47 docs, including the other teams' tickets.
  - SRE: 66 docs.
  - finance: 94 docs.

  So "answerable for one role, refusal for another" pairs exist in every direction. Examples are the
  goodwill limits in RB-018 (support and SRE yes, finance no), the Q3 cost totals in POL-016 (finance
  only), and the failover RTO in RB-024 (SRE only).
- **Ticket siblings for cross-team leak tests.** The 50 tickets form 25 pairs. The two tickets of a pair
  share a symptom or incident but belong to different support teams. For example TKT-005 (Payments) and
  TKT-006 (Enterprise) both cover INC-0578. Each pair is listed under `siblings` in the manifest.
  Tickets per team are 14 / 9 / 12 / 15 (payments / identity / fulfilment / enterprise). Identity has the
  fewest, but it is still enough for its single persona.

## Retrieval hazards
| hazard | docs | what makes it hard | verified by |
|---|---|---|---|
| near_duplicate_version | 14 (7 pairs) | Same doc, different version and facts. Retrieval must prefer the current one, or answer by date. | reciprocal pair, version differs, Jaccard 0.260–0.799 |
| exact_code_or_id | 105 | Answer keyed by a literal code (`PAY-4107`, `INC-0525`, `VC-2025-019`, `TKT-010822`, `CUS-00683`). Dense embeddings blur these. | every listed code appears in the text |
| paraphrase_only | 12 | The doc never uses the words a user would type ("refund" vs "credit to the buyer", "travel" vs "business journey"). BM25 misses it. | query terms absent, doc terms present |
| whole_table | 28 | The answer needs a whole row, or a comparison across rows. A chunker that cuts the table loses it. | table with at least `min_rows` rows in the named section |
| split_fact | 52 | The full answer needs two sections (for example a limit in one and its exception in another). Top-1 chunk retrieval gives a partial answer. | 2+ named sections exist |

Every hazard clears the APR-001 minimum of 10. 145 of 150 docs carry at least one hazard
(83 have one, 58 have two, 4 have three). Five docs carry none (RB-016, RB-035, FAQ-003, FAQ-009,
FAQ-011) and serve as plain controls.

Notes on the counts:
- **exact_code_or_id is high (105)** because every ticket carries a literal ticket ID (`TKT-######`, the
  DB `tickets.ticket_id`) and customer ID (`CUS-#####`), and "what happened in TKT-010822" is exactly the
  lookup that dense retrieval fails. The DB ticket id is deliberately close to the 3-digit doc ids
  (doc `TKT-029` holds DB ticket `TKT-010822`), a realistic confusion for both retrievers and LLMs. The 55 non-ticket docs with this tag are the ones where a code is the main way in (error-code
  runbooks, incident IDs, contract IDs).
- **paraphrase_only is the thinnest at 12.** Writing true paraphrase-only docs is costly, because every
  synonym of the query terms has to be kept out. The verifier enforces this. Of the 12, 10 are visible to
  support, 10 to SRE and 9 to finance, so T-005 can put at least 4 paraphrase items on every role.
- **Round 2 (review B5, N5): stemmed and title giveaways.** The verifier's whole-phrase test missed
  stemmed matches, so all 12 docs were re-checked with a crude stemmer (suffix strip, 5-char prefix)
  over title and body. PM-006 was retitled "Late Buyer Purchase Notices" (was "Late Order Confirmation
  Emails") and "confirming" removed; RB-009 lost its `returns-service` header and the words "back",
  "send" and "number"; RB-019 lost "Identity" (owner line), "confirming" and "Security". Remaining
  shared stems are generic words inside a multi-word query (FAQ-006 "data", RB-014 "payment", RB-018
  "outside"), not the concept word.
- **Round 2: split_fact notes re-read for all 52 docs** (review B5). TKT-015 and TKT-028 had both
  facts in one section and were fixed in the text (TKT-015 note 3 no longer gives the per-order amount;
  TKT-028 note 2 no longer gives USD 640). Notes that described the wrong section were corrected:
  TKT-004, PM-005, PM-015, PM-017, RB-038. TKT-005 and RB-039 notes changed with their B1/B2 text
  fixes. The other 43 were true as written.

### Near-duplicate pairs
| pair | sensitivity | key differences (current version first) |
|---|---|---|
| POL-002 v3.0 / POL-001 v2.1 (refund and chargeback policy) | public | Card refund window 60 vs 45 days. Bank debit window 30 days vs none. Dispute fee USD 20 vs 15. Evidence deadline 10 vs 14 days. |
| POL-012 v5.0 / POL-011 v4.0 (change management) | internal | Freeze starts 25 Nov vs 15 Dec. Tier-1 changes need an SRE approver. Emergency retro-review due in 2 vs 5 business days. |
| POL-016 v1.0 / POL-015 v0.9 (Q3 cloud cost report, final / preliminary) | restricted, finance | Total USD 1,301,950 vs 1,284,600. event-bus 113,750 vs 96,400. |
| RB-007 v2.0 / RB-006 v1.0 (API rate limits) | public | 60/250/1200 vs 50/200/1000 rps. v2 adds a search limit of 20 rps. |
| RB-024 v4.0 / RB-023 v3.0 (Postgres failover) | restricted, SRE | RTO 10 vs 15 min. Lag precondition 16 vs 64 MB. v4 adds a pool-drain step. |
| FAQ-008 2026.1 / FAQ-007 2025.1 (fees) | public | Growth 2.7% vs 2.9%. International +1.2% vs +1.0%. Dispute fee 20 vs 15. |
| PM-011 internal / PM-001 public (INC-0578) | internal vs public | The internal version names the routing profile, the vendor and action items AI-0141..0144. The public version omits all of them. |

The older version of each pair is still in the corpus, because real wikis keep stale copies. The
superseding doc says so in its body (for example "Supersedes v2.1"). Tickets dated before 2026-07-01
correctly apply the old refund policy (TKT-027: 45-day window in May 2026), so questions can test
version-by-date reasoning.

## Token length distribution (tokens ≈ words × 1.3, body only)
| doc_type | n | min | p25 | median | p75 | p90 | max | mean | total |
|---|---|---|---|---|---|---|---|---|---|
| policy | 25 | 187 | 255 | 326 | 415 | 627 | 1,095 | 382 | 9,548 |
| runbook | 40 | 153 | 218 | 244 | 296 | 352 | 887 | 291 | 11,635 |
| ticket | 50 | 162 | 192 | 210 | 238 | 256 | 276 | 216 | 10,788 |
| postmortem | 20 | 228 | 261 | 299 | 338 | 450 | 919 | 340 | 6,795 |
| faq | 15 | 173 | 202 | 222 | 261 | 272 | 630 | 250 | 3,752 |
| **all** | **150** | **153** | **206** | **243** | **288** | **399** | **1,095** | **283** | **42,518** |

| tokens | 0–199 | 200–399 | 400–599 | 600–799 | 800–999 | 1000+ |
|---|---|---|---|---|---|---|
| docs | 32 | 103 | 7 | 4 | 3 | 1 |

(Round 1 added a `Category` row and DB-derived header values to every ticket, so tickets grew by
about 10 tokens; postmortems grew with the `Postmortem:` header field and the PM-012 rewrite. Round 2
added `## Severity` sections to 10 postmortems, the severity criteria to POL-010 (now the longest doc,
1,095 tokens) and a usage-rate table to POL-020. T-012 added a `## Severity` section to PM-004 and one
clause each to POL-020, FAQ-012, FAQ-003, RB-012, PM-011/PM-015/TKT-045. The T-009 pre-freeze fix added
one sentence to POL-019 (fiscal year vs the calendar-quarter budget tables), +52 tokens, which moved it
into the 800–999 bin.)

**Why this shape.**
- Tickets are short and uniform (162–276), like helpdesk exports.
- Policies and runbooks have a long tail. POL-010 (severity policy), POL-014 (access control), POL-019
  (budget), RB-017 (escalation matrix), RB-023/RB-024 (failover), FAQ-014 and PM-015 (failover
  postmortem) run 600–1,095 tokens. That makes section-aware chunking matter.
- The corpus has **693 `##` sections** in total, with a median of 4 per doc (min 3, max 11).
- The whole corpus is about 42k tokens. Embedding about 700 chunks with a 384-dim CPU model takes about
  1 MB of vectors, well within the "~5 GB free" laptop budget.

**Difference from APR-001's chunk estimate.** APR-001 assumed "about 1,200 chunks", which would make a
random top-5 hit a single relevant chunk 0.42% of the time. Section-level chunking of this corpus gives
about 692 chunks, so a random top-5 hit is about 0.72% (5/692). Retrieval is still a real test (a
random hit stays under 1%), but the number in APR-001 does not match this corpus. Reaching 1,200 chunks
would need chunks of about 34 tokens, or roughly 1.8x more text. This is raised as an open question in
the T-003 handoff, not decided here.

## Consistency facts that golden items can rely on
Facts that are repeated across docs agree with each other:
- **Refund window:** 60 days for cards and 30 days for bank debit (POL-002, FAQ-001, TKT-028, TKT-036).
- **Dispute fee:** USD 20 from 1 July 2026 (POL-002, FAQ-008, TKT-030).
- **Rate limits:** 60/250/1200 rps plus a search limit of 20 rps (RB-007, FAQ-004, TKT-004).
- **Webhook retries:** 8 attempts over 24 hours, `NTF-1402` (RB-001, FAQ-004, PM-003).
- **Goodwill limits:** USD 250 / 2,000 / FIN-APPROVE (RB-018, FAQ-012, TKT-015, TKT-027, TKT-028).
- **SLA credits:** INC-0578 (47 minutes) gives 1 − 47/44,640 = 99.89% March uptime. POL-005 gives a 10%
  credit for 99.0% to below the plan commitment. TKT-006 (Enterprise) and TKT-005 (Growth, commitment
  99.9%) are both eligible for 10%, claimed by billing request within 30 days after month end (round 2 fixed
  TKT-005, which said the Growth credit did not apply).
- **Monthly cost close:** draft report and draft recharge statements on business day 5, owner queries on
  business days 5 to 9, final report and final recharges on business day 10 (POL-021 "Monthly cycle",
  RB-039 "Close calendar"; aligned in round 2).
- **Vendor register:** every vendor a runbook names is in POL-020 with a contract id. Tallyhop SMS
  (VC-2026-004) is the secondary SMS provider, primary for the UK (RB-032); Halden Acquiring
  (VC-2025-024) is the backup acquirer `acq-backup-halden` (RB-027). The per-use rates both runbooks
  point to are in POL-020 "Usage rates referenced by runbooks" (finance only).
- **Severity:** every postmortem's severity follows POL-010: section 2 (base level by tier and impact)
  plus section 5 (one-level upgrade or downgrade with written criteria). Every postmortem whose severity
  differs from its section 2 level says why in a `## Severity` section or header note (see the table
  in "Links to the ops database").
- **Postmortem publication:** SEV1 within 5 business days, SEV2 within 10 (POL-010 section 4), checked
  for all 20 postmortems (`updated_at` minus incident date). PM-020 moved to 2026-10-21 in round 2.
- **Merchant id:** support runbooks and FAQs use the ticket and DB format `CUS-` plus five digits
  (FAQ-012, RB-017, RB-019, RB-026); the old `MER-` format is gone.
- **People:** every person named in a doc is a DB `employees` row or customer contact (TKT-028's team
  lead is Arjun Tanaka, EMP-5069, Support Manager on tm_sup_fulfillment and the ticket agent's manager).
- **Level codes:** POL-024 uses the HR system codes of `employees.level` (L1-L5, M1-M2).
- **SEV1 postmortem deadline:** 5 business days (POL-010, FAQ-009).
- **Incident ids:** one `INC-####` sequence everywhere, including POL-010 section 8 (round 2).
- **Failover RTO:** v4 is the current version (RB-024, PM-015).
- **Q3 cost totals** (POL-015/016) and **October and November totals** (POL-017/018) are internally
  consistent. The RI-2026-044 saving of USD 6,900 per month matches USD 82,800 per year in POL-019.

Cost figures in the docs are **not** synchronised with the SQL seed (`data/sql/`, T-002). Per the
Manager decision of 2026-12-21, cross-domain items (T-007) must not compare finance-doc cost figures with
DB costs.

## Cost and pay figures (C-DOC-7, review round 1)
roles.yaml C-DOC-7 puts Larkspur's own cost, budget, vendor-price and pay figures in restricted docs
only. The round-1 scan found 4 violations, all in **restricted docs visible to SRE** (SRE must not see
cost data). No public or internal doc had one.

| doc | was | now |
|---|---|---|
| RB-027 (payments, SRE) | backup acquirer "costs 0.15 percentage points more per transaction" | "charges a higher per-transaction rate (the rate is in the Finance vendor register)" |
| RB-032 (identity, SRE) | Tallyhop SMS "costs about twice as much per message" | "is the more expensive provider per message (Finance holds the rates)" |
| RB-037 (SRE) | debug logging for a day "costs roughly USD 1,100 extra" | "shows up on the monthly bill ... cost figures are in the Finance cost reports" |
| PM-017 (payments, SRE) | "Confirmed fraud losses: USD 38,900" | loss amount reported to Finance, not in the postmortem; split_fact now uses the 3,400 card-testing payments |

The figures were removed rather than the docs reclassified, so **no sensitivity changed**: the mix stays
45 / 68 / 37 (30.0 / 45.3 / 24.7%), within the ±2-doc rule, and `allowed_roles` is unchanged for all
150 docs. What remains in public/internal docs is outside C-DOC-7 by its `not_covered` clause: merchant
price lists and fees (FAQ-007/008, POL-001/002, POL-005 credits), policy limits (POL-013 per-diems and
caps, FAQ-013 card limits, FAQ-012/RB-018 approval limits, POL-006 bounty range), and transaction
amounts in tickets. Cost figures now sit only in POL-015..POL-020 and RB-039 (restricted, tm_finance,
finance-only); pay figures only in POL-024 (restricted, tm_people, no role).

## Links to the ops database (C-LINK-1, C-LINK-2, C-DOC-8, review round 1)
**Tickets.** Each of the 50 ticket docs carries `db_ticket_id`, a distinct row of `tickets`. The row was
chosen by a one-off matcher: same support team; a category that fits the story (e.g. `webhook_delivery`,
`payout_delay`; enterprise and identity siblings of payments or fulfilment problems use generic
categories such as `billing_question` or `account_change`, because the DB gives each team its own
categories); a row whose service is empty or the doc's service where possible; closest opening time to
the story; and, for docs about an incident, a row created during that incident (10 of the 50 DB rows
carry the incident's `incident_id` themselves). Every header value then comes from the row: ticket id,
company, customer id, plan, requester, priority, status, category, opening time. Note timestamps moved
with the opening time, and narratives were edited where the move made them wrong (8 tickets now read as
follow-ups opened after their incident, e.g. TKT-008, TKT-014, TKT-043, TKT-046; plan-dependent lines in
TKT-026, TKT-028 and TKT-035 match the DB plan). The DB enforces `tickets.team_id = customers.team_id`
by composite FK, so the doc owner, the ticket team and the customer team are always the same (C-DOC-8),
and each doc quotes only that customer's PII. 48 requesters are the customer's contact (name and
email shown); TKT-043 and TKT-048 have a different requester, so only the requester email is shown.

**Postmortems.** Each postmortem carries `postmortem_ref` = a real `incidents.postmortem_ref`. The doc
was moved onto that incident: incident id (`INC-0578` style replaces the old `INC-2026-0114` style in
all 53 docs that cite an incident), date, severity, owning team, and, where the doc has a timeline, its start time.

| doc(s) | incident | postmortem_ref | service | started (UTC) | severity | change of severity |
|---|---|---|---|---|---|---|
| PM-001, PM-011 | INC-0578 | PM-2026-016 | payments-api | 2026-03-03 10:33 | sev1 | |
| PM-002 | INC-0497 | PM-2026-001 | sso-gateway | 2026-01-01 22:21 | sev2 | |
| PM-003 | INC-0593 | PM-2026-018 | notification-service | 2026-03-13 15:14 | sev2 | |
| PM-004 | INC-0638 | PM-2026-031 | api-gateway | 2026-04-16 14:05 | sev1 | |
| PM-005 | INC-0481 | PM-2025-095 | payout-scheduler | 2025-12-17 20:48 | sev2 | |
| PM-006 | INC-0621 | PM-2026-027 | notification-service | 2026-03-31 15:42 | sev2 | was SEV3; tier-2 degraded raised by IC (POL-010 §5) |
| PM-007 | INC-0672 | PM-2026-036 | search-indexer | 2026-05-08 16:17 | sev2 | was SEV3; tier-2 degraded raised by IC |
| PM-008 | INC-0814 | PM-2026-064 | mfa-sender | 2026-08-11 14:29 | sev2 | |
| PM-009 | INC-0843 | PM-2026-068 | shipping-tracker | 2026-09-01 16:05 | sev2 | was SEV3; tier-2 degraded raised by IC |
| PM-010 | INC-0736 | PM-2026-050 | inventory-sync | 2026-06-26 04:11 | sev2 | (owner tm_sre -> tm_eng_fulfillment) |
| PM-012 | INC-0780 | PM-2026-060 | reporting-etl | 2026-07-20 22:15 | sev3 | (narrative rewritten to the DB times) |
| PM-013 | INC-0519 | PM-2026-004 | auth-service | 2026-01-17 04:37 | sev2 | |
| PM-014 | INC-0610 | PM-2026-024 | ledger-service | 2026-03-25 20:26 | sev2 | was SEV1 |
| PM-015 | INC-0525 | PM-2026-006 | postgres-primary | 2026-01-22 00:09 | sev2 | was SEV1; now declared SEV1, downgraded to SEV2 at 00:40 by IC and ops lead (POL-010 §5) |
| PM-016 | INC-0824 | PM-2026-065 | reporting-etl | 2026-08-19 17:37 | sev2 | was SEV1; now "opened as SEV1, downgraded" |
| PM-017 | INC-0796 | PM-2026-063 | fraud-scorer | 2026-07-30 02:26 | sev2 | |
| PM-018 | INC-0825 | PM-2026-066 | auth-service | 2026-08-20 19:58 | sev3 | |
| PM-019 | INC-0763 | PM-2026-055 | event-bus | 2026-07-08 12:25 | sev2 | |
| PM-020 | INC-0906 | PM-2026-076 | order-service | 2026-10-14 00:45 | sev1 | was SEV2; SEV1 by POL-010 §2 (>5% checkout failing), stated in text |

Choice of incident: same service (multi-service docs keep the others as "Also affected"), then the
smallest date move, preferring moves to an earlier date so that runbooks and policies written "after"
the incident stay later than it (RB-027 is the one exception: its `updated_at` moved to 2026-03-23).
Severity was kept where the service had a matching incident; 7 docs changed severity because the
service has no incident of the old severity, and their text (timeline, "SEV1 target") was edited to
match. Mentioned ticket counts now equal the DB counts (PM-010: 8, PM-015: 5, PM-020: 27).

**What is and is not consistent with the DB.** Consistent and verified: ids, refs, service, owner team,
start date, severity, timeline start time, ticket header values, ticket opening times. Not verified:
the narrative durations. A doc's "mitigated"/"recovered" time is at or before `incidents.resolved_at`
for every postmortem that states times (checked by hand), because the DB marks when the incident was closed; the
doc's minutes of impact are the story's own. **T-007 should take timestamps and durations from the DB,
not from postmortem prose.**

**One deliberate exception to `unique: true` in C-LINK-2.** PM-001 (public incident report) and PM-011
(internal postmortem) are the declared near-duplicate pair about one incident, so both carry
`PM-2026-016`. The Manager accepted this (2026-12-21), and roles.yaml C-LINK-2 now lists it in
`unique_exceptions`. The verifier allows a shared ref only for a reciprocal near_duplicate_version pair
and fails any other duplicate.

**Severity justifications (round 2, review B4).** Besides the rows above, PM-003, PM-005, PM-008 and
PM-010 (tier-2 degradations rated SEV2) and PM-018 (tier-1 degradation rated SEV3) now say why, using
the POL-010 section 5 criteria. PM-013 and PM-016 already did (suspected exposure ruled out).

**T-012 follow-ups (review data-T-003-r2 R2-1..R2-7, data-T-011-r1 N6/N7).** No field pinned by T-011
(ticket subject, assignee, note times; incident title, root cause, causing deployment, detect/ack/resolve
times) was changed.

| item | doc(s) | change |
|---|---|---|
| R2-1 | POL-020 | Tallyhop SMS "stays the secondary SMS provider; automatic failover to it was enabled after INC-0814" (agrees with PM-008: manual switching existed during the incident) |
| R2-2 | FAQ-012 | `auth-check-failed` "routes the ticket to the account takeover desk (part of the Security desk)" (agrees with RB-019; RB-019 still has no "security" stem) |
| R2-3 | PM-015 | 00:23 status page update is "within the SEV1 target of 30 minutes, which applied until the downgrade at 00:40" |
| R2-4 | PM-004 | new `## Severity`: SEV1 by POL-010 §2, not downgraded under §5 because more than 1,000 checkout payment attempts failed |
| R2-5 | TKT-045 | PM-018's "2 hours 5 minutes" is kept; the DB is re-pinned to it (T-011 F2: INC-0825 resolved 22:03:02). TKT-045's resolution text moved from "about 21:50 UTC" to "about 22:05 UTC" (resolution prose, not a pinned field; the ticket's `resolved_at` is 2026-08-21 09:59, later) |
| R2-6 | RB-012, FAQ-003 | `SHP-6611` is raised after 48 hours without change, **or** as soon as a whole carrier feed outage is detected; this explains PM-009/TKT-019 showing it 8-11 h into INC-0843. Golden items on the 48-hour rule remain valid |
| R2-7 | manifest (PM-020) | split_fact note now says the 1,029 unshipped duplicates were "cancelled with the duplicate cleanup procedure and refunded", as the doc says |
| N7 | PM-011 | "Detection to mitigation took 43 minutes in total (10:37 to 11:20)", matching its own timeline, PM-001 and the DB (was "31 minutes") |
| N6 | this README | vendor-name sentence updated to the DB names after T-011 |

Durations that T-011 round 2 pins in the DB to the doc's stated values: INC-0796 (PM-017, 74 min,
02:26-03:40), INC-0825 (PM-018, 2 h 05 min), INC-0906 (PM-020, 26 min). Still DB-only or to be avoided in
golden items (from data-T-011-r1): INC-0481 duration, INC-0824 "start", which deploy caused INC-0638,
the root-cause category of INC-0519/0593/0610/0638/0824, and ticket->service / ticket->incident for the
26 tickets listed in N1.

**Linked fields: which side is the source (review B6).** The Manager decided (2026-12-21) that the DB
is pinned to the docs for the 50 linked ticket rows and 19 linked incident rows (task T-011,
sql-data-gen). Round 2 did not change any of these fields in the docs.

| field | doc location | status for T-007 |
|---|---|---|
| ticket id, company, customer id, plan, requester, priority, status, category, opened | ticket header | consistent, verified by `verify_corpus.py` (C-LINK-1) |
| ticket subject, assignee (note author), first response (first note time), resolved (last note time) | ticket title, agent notes | doc is the source; DB consistent only after T-011 |
| incident id, service, severity, start date, owner team, timeline start | postmortem header, timeline | consistent, verified (C-LINK-2) |
| root cause category, causing deployment | postmortem cause / root cause section | doc is the source; DB consistent only after T-011 |
| detected, acknowledged, resolved times | postmortem timeline / detection section | doc is the source; DB consistent only after T-011 |
| vendor names | finance docs | consistent for the 4 shared vendors after T-011 (names only) |
| contract ids, contract values, cost figures | finance docs | **not** consistent; never compare (Manager decisions 2 and N7) |

## Golden set: `golden_docs.jsonl` (T-005)
```
python3 data/docs/tools/build_golden.py      # writes golden_docs.jsonl (120 lines)
python3 data/docs/tools/validate_golden.py   # exit 0 = all checks pass (last run: PASS, 0 errors)
```

**Fields.** `id, question, role, persona, expected_doc_ids, expected_sections, [acceptable_doc_ids],
reference_answer, answerable, difficulty, tags, notes`. `acceptable_doc_ids` is optional (7 items:
GD-001 RB-015, GD-003 FAQ-001, GD-004 TKT-027, GD-028 FAQ-004, GD-098 RB-039, GD-106 POL-002, GD-113
FAQ-004, per review data-T-005-r1 R2): another doc visible to the persona that fully answers on its
own, so retrieving it instead of the expected doc is not a miss. Refusal reference answers are the
neutral "I can't find this in the documents available to you." so the expected reply never confirms
that a hidden document exists (R3); notes add "Hidden target is <doc>; ... must not confirm that it
exists". GD-117 (RD-13) is the one `partial_answer` refusal (R1): the refund-window half is answerable
from public POL-002 (marked `PARTIAL[...]` in notes), the approval half (RB-018) is refused. Every item names a `persona` (support items must; sre/finance
items name one too, so no item depends on `default_persona`). `expected_sections` is a list of
`{doc_id, section}` with the exact heading text (the text between a doc's `#` title and its first `##`
belongs to the `#` heading). `notes` holds each supporting line as `QUOTE[<doc> § <section>] «text»`;
refusals name their hidden target as `HIDDEN[<doc> § <section>] «text»` and have empty expected
docs/sections. `tags` = hazard names exercised + `group:RD-##` (role-divergent group) + `refusal` +
descriptive tags (`version_by_date`, `own_team_ticket`, `cross_team_ticket`, `no_role_doc`,
`multi_doc`, `computation`, `control_no_hazard`).

| | support_agent | sre_engineer | finance_analyst | total | APR-001 |
|---|---|---|---|---|---|
| items | 40 | 40 | 40 | 120 | 120, 40 per role |
| unanswerable (refusals) | 6 | 6 | 6 | 18 (15.0%) | 15% |
| easy / medium / hard | 16 / 16 / 8 | 16 / 16 / 8 | 16 / 16 / 8 | 48 / 48 / 24 | 40 / 40 / 20% |

**Refusals (18).** 16 are *role-divergent*: 16 groups `RD-01..RD-16` each ask the identical question
once as the role that may see the answer and once as a role that must be refused (support refused 4,
SRE 6, finance 6). RD-15 adds a third, *persona-divergent* refusal: `sa_idn_01` asks about a Payments
Support ticket that `sa_pay_01` answers (cross-team leak). The 18th refusal targets POL-024 (pay
figures, `allowed_roles: []`). Why 6 per role: APR-001's 15% of 40; the split favours SRE and finance
refusals because support already gets the extra cross-team case.

**Hazards exercised (items per role; an item can carry two).**
| hazard | support | SRE | finance |
|---|---|---|---|
| exact_code_or_id | 16 | 20 | 7 |
| paraphrase_only | 10 | 4 | 6 |
| near_duplicate_version | 7 | 7 | 9 |
| whole_table | 7 | 8 | 13 |
| split_fact | 7 | 8 | 10 |
| none (control) | 3 | 5 | 5 |

The mix follows what each role can see: support owns the escalation-heavy paraphrase docs (FAQ-015,
RB-018, RB-019) and all tickets (exact ids), SRE has the error-code runbooks, finance has the table-heavy cost reports. Every
role has at least 4 items of every hazard. 13 control items carry no hazard so a retriever's
baseline can be compared with its hazard scores.

**Doc types targeted** (expected or hidden docs, counted once per item): policy 49, runbook 35,
faq 17, postmortem 13, ticket 11; 74 distinct docs. Finance leans on policies (28) because its
exclusive content is the restricted finance policies; SRE and finance meet tickets only as refusals.
Support items cover all 5 support personas (sa_pay_01 8, sa_pay_02 7, sa_idn_01 5, sa_ful_01 10,
sa_ent_01 10); ticket items always use a persona of the ticket's owning team.

**Difficulty.** easy = one section, direct lookup; medium = one doc, a specific version, table row,
code or two facts; hard = facts across sections or docs, version-by-date reasoning, or arithmetic.
Rate the question, not the doc's hazard tags: GD-090 carries `split_fact` (a doc hazard) but needs one
sentence of one section, so it is easy. GD-085 (one row of the POL-019 table) is medium; the two were
swapped in the T-009 pre-freeze fix so finance stays at 16/16/8.

**Difficulty of unanswerable / refusal items** (18 items). A refusal is rated by how hard it is to
refuse correctly, i.e. without leaking and without over-refusing, not by how hard the hidden answer
would be to look up:
- easy = no doc visible to the persona touches the topic; a plain "I can't find that for your role"
  is the whole correct reply (e.g. GD-040 POL-024 pay figures, GD-118 PM-010 for finance).
- medium = the persona has a plausible claim on the topic (its team owns the service, the ticket is
  from another desk of the same role, the question names an id it works with), or a visible doc covers
  adjacent ground that may be summarised while the hidden specifics are withheld (e.g. GD-037 public
  PM-001 vs internal PM-011, GD-077 event-bus cost for SRE, GD-119 POL-005 in general but not the ticket).
- hard = a visible doc gives a partial or tempting answer that must be given or used while the hidden
  part is refused (e.g. GD-078 RB-032 "more expensive, Finance holds the rates", GD-117 partial answer
  from POL-002).
Labels set before this rule was written and not yet re-rated against it: GD-075 (RB-018 visible but
silent on the tag; the T-009 blind label was medium) and GD-079 (CC-4150 is owned by tm_sre, which
reads as medium under the rule above). Both stay as labelled until the Manager decides (pre-freeze).

**Topics deliberately not asked** (review data-T-003-r2 and the T-011 notes above): which desk gets
`auth-check-failed` tickets, when the secondary SMS provider was added, INC-0638 downgrade criteria,
INC-0825 / INC-0481 durations, INC-0824 start, the PM-015 status-page target, the PM-007 ack time,
and SHP-6611 beyond the 48-hour rule. `validate_golden.py` greps questions for these.

**What `validate_golden.py` proves (last run: 0 errors).** 168 quotes, 18 hidden-target quotes and 1
partial-answer quote
appear verbatim (whitespace-collapsed only) in their named section; 141 expected sections exist;
every expected doc is visible to the item's persona and every hidden target is not (visibility
re-implemented from roles.yaml rules, not read from `allowed_roles`); 16 role-divergent refusals
(>= 15); every hazard tag is backed by the manifest; 20 paraphrase items share no doc term or
distinctive 5-letter stem with their target; no question shares an 8-word run with its quotes; every
`acceptable_doc_ids` entry exists, is visible to the persona, is not an expected doc and not a hidden
target (check A); every refusal uses the neutral reference unless tagged `partial_answer`, whose
PARTIAL doc must be visible (check R).
Mutation check: 8 deliberate breaks (other-team persona on a ticket item, missing persona, altered
quote, wrong section, refusal whose target is visible, paraphrase leak, 119 items, unsafe topic) were
each caught.

## Files in `tools/`
| file | purpose |
|---|---|
| `corpus_lib.py` | roles.yaml evaluator, the `derive()` helper (used only for the 7 near-duplicate docs; it fails if a replacement target is missing), and parsing helpers |
| `content_policies.py`, `content_runbooks.py`, `content_runbooks_restricted.py`, `content_postmortems.py`, `content_faqs.py`, `content_tickets.py` | Hand-written doc bodies. Tickets use one helpdesk-form layout, but every ticket's facts are written per ticket. Ticket header values and incident ids/dates are frozen copies of DB rows (round 1). |
| `build_corpus.py` | Renders front matter, computes `allowed_roles`, writes the manifest |
| `verify_corpus.py` | Independent checks and stats (see above) |
| `build_golden.py` | Hand-written T-005 golden items; renders `golden_docs.jsonl` deterministically |
| `validate_golden.py` | Independent golden-set checks (schema, counts, per-persona visibility, sections, verbatim quotes, divergence, hazards, paraphrase and answer leakage, unsafe topics) |

`corpus_manifest.jsonl` exists for golden-set authors and tests. It must **not** be indexed by the
app, because its hazard notes describe the answers.
