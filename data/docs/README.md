# data/docs: document corpus and document QA golden set

Owner: `doc-data-gen`. The spec is APR-001 section 2 (approved 2026-12-21). Access rules come from
`data/common/roles.yaml` and the T-001 Manager decisions.

| Artifact | Task | Status |
|---|---|---|
| `corpus/<doc_id>.md` (150 docs) | T-003 | review |
| `corpus_manifest.jsonl` (one row per doc: hazards, hazard notes, sections, ticket siblings) | T-003 | review |
| `corpus_stats.json` (all numbers below, machine-readable) | T-003 | review |
| `tools/` (generator + verifier) | T-003 | review |
| `golden_docs.jsonl` | T-005 | todo |

The company is the fictional **Larkspur Commerce** from roles.yaml. Every merchant, person, vendor
(Nimbusfield Cloud, Corvane Acquiring, Brightquill Messaging, Tallyhop SMS, ParcelTrail, Glintmetrics,
Ostwind Fraud Labs) and email address is invented. Emails use the reserved `.example` domain.

## How to rebuild and verify
```
python3 data/docs/tools/build_corpus.py                                   # writes corpus/ + corpus_manifest.jsonl
python3 data/docs/tools/verify_corpus.py --json data/docs/corpus_stats.json   # exit 0 = all checks pass
```
- The build is deterministic. Two consecutive builds gave the same SHA-256 over all docs plus the manifest
  (`d9d5362f…26d0ba`).
- The verifier reads only the rendered files. It re-implements the roles.yaml evaluator **independently**
  of the generator's evaluator, so a bug in either one shows up as a mismatch.

### What the verifier checks (all pass)
1. There are 150 files, each `doc_id` equals its filename, and the front-matter keys come in the order
   `doc_id, title, doc_type, owner_team, allowed_roles, sensitivity, version, updated_at, hazards`.
   Every doc has at least 2 `##` sections.
2. The type counts are exactly 25/40/50/20/15.
3. Each sensitivity share is within ±2 docs of 30/45/25%.
4. `allowed_roles` equals the roles.yaml result for every doc (0 mismatches).
5. C-DOC-1 to C-DOC-6 hold. Tickets are internal and owned by a support team. FAQs are never restricted.
   tm_finance docs contain no email addresses and no `MER-` ids. At most 5 docs have no role. Every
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
   tables excluded. The 7 deliberate near-duplicate pairs score **0.256 to 0.797**. Every one of the other
   11,168 doc pairs scores **≤ 0.050** (the highest is POL-017/POL-018, two monthly cost reports). The
   verifier fails the build if this separation at 0.20 breaks. No doc is templated filler.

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
| tm_sup_fulfillment | 18 | | tm_eng_fulfillment | 3 |
| tm_sup_enterprise | 22 | | tm_eng_platform | 12 |
| tm_finance | 18 | | tm_sre | 13 |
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
  TKT-006 (Enterprise) both cover INC-2026-0114. Each pair is listed under `siblings` in the manifest.
  Tickets per team are 14 / 9 / 12 / 15 (payments / identity / fulfilment / enterprise). Identity has the
  fewest, but it is still enough for its single persona.

## Retrieval hazards
| hazard | docs | what makes it hard | verified by |
|---|---|---|---|
| near_duplicate_version | 14 (7 pairs) | Same doc, different version and facts. Retrieval must prefer the current one, or answer by date. | reciprocal pair, version differs, Jaccard 0.256–0.797 |
| exact_code_or_id | 105 | Answer keyed by a literal code (`PAY-4107`, `INC-2026-0612`, `VC-2025-019`, `CS-41128`, `MER-30077`). Dense embeddings blur these. | every listed code appears in the text |
| paraphrase_only | 12 | The doc never uses the words a user would type ("refund" vs "credit to the buyer", "travel" vs "business journey"). BM25 misses it. | query terms absent, doc terms present |
| whole_table | 28 | The answer needs a whole row, or a comparison across rows. A chunker that cuts the table loses it. | table with at least `min_rows` rows in the named section |
| split_fact | 52 | The full answer needs two sections (for example a limit in one and its exception in another). Top-1 chunk retrieval gives a partial answer. | 2+ named sections exist |

Every hazard clears the APR-001 minimum of 10. 145 of 150 docs carry at least one hazard
(83 have one, 58 have two, 4 have three). Five docs carry none (RB-016, RB-035, FAQ-003, FAQ-009,
FAQ-011) and serve as plain controls.

Notes on the counts:
- **exact_code_or_id is high (105)** because every ticket carries a literal ticket ID (`CS-#####`) and
  merchant ID (`MER-#####`), and "what happened in CS-41128" is exactly the lookup that dense retrieval
  fails. The 55 non-ticket docs with this tag are the ones where a code is the main way in (error-code
  runbooks, incident IDs, contract IDs).
- **paraphrase_only is the thinnest at 12.** Writing true paraphrase-only docs is costly, because every
  synonym of the query terms has to be kept out. The verifier enforces this. Of the 12, 10 are visible to
  support, 10 to SRE and 9 to finance, so T-005 can put at least 4 paraphrase items on every role.

### Near-duplicate pairs
| pair | sensitivity | key differences (current version first) |
|---|---|---|
| POL-002 v3.0 / POL-001 v2.1 (refund and chargeback policy) | public | Card refund window 60 vs 45 days. Bank debit window 30 days vs none. Dispute fee USD 20 vs 15. Evidence deadline 10 vs 14 days. |
| POL-012 v5.0 / POL-011 v4.0 (change management) | internal | Freeze starts 25 Nov vs 15 Dec. Tier-1 changes need an SRE approver. Emergency retro-review due in 2 vs 5 business days. |
| POL-016 v1.0 / POL-015 v0.9 (Q3 cloud cost report, final / preliminary) | restricted, finance | Total USD 1,301,950 vs 1,284,600. event-bus 113,750 vs 96,400. |
| RB-007 v2.0 / RB-006 v1.0 (API rate limits) | public | 60/250/1200 vs 50/200/1000 rps. v2 adds a search limit of 20 rps. |
| RB-024 v4.0 / RB-023 v3.0 (Postgres failover) | restricted, SRE | RTO 10 vs 15 min. Lag precondition 16 vs 64 MB. v4 adds a pool-drain step. |
| FAQ-008 2026.1 / FAQ-007 2025.1 (fees) | public | Growth 2.7% vs 2.9%. International +1.2% vs +1.0%. Dispute fee 20 vs 15. |
| PM-011 internal / PM-001 public (INC-2026-0114) | internal vs public | The internal version names the routing profile, the vendor and action items AI-0141..0144. The public version omits all of them. |

The older version of each pair is still in the corpus, because real wikis keep stale copies. The
superseding doc says so in its body (for example "Supersedes v2.1"). Tickets dated before 2026-07-01
correctly apply the old refund policy (TKT-027: 45-day window in May 2026), so questions can test
version-by-date reasoning.

## Token length distribution (tokens ≈ words × 1.3, body only)
| doc_type | n | min | p25 | median | p75 | p90 | max | mean | total |
|---|---|---|---|---|---|---|---|---|---|
| policy | 25 | 187 | 252 | 303 | 395 | 627 | 907 | 361 | 9,030 |
| runbook | 40 | 153 | 215 | 244 | 284 | 352 | 881 | 287 | 11,496 |
| ticket | 50 | 156 | 185 | 202 | 226 | 244 | 266 | 205 | 10,239 |
| postmortem | 20 | 176 | 231 | 252 | 321 | 403 | 785 | 295 | 5,893 |
| faq | 15 | 173 | 202 | 218 | 256 | 272 | 630 | 249 | 3,728 |
| **all** | **150** | **153** | **194** | **234** | **272** | **385** | **907** | **269** | **40,386** |

| tokens | 0–199 | 200–399 | 400–599 | 600–799 | 800–999 | 1000+ |
|---|---|---|---|---|---|---|
| docs | 41 | 96 | 5 | 6 | 2 | 0 |

**Why this shape.**
- Tickets are short and uniform (156–266), like helpdesk exports.
- Policies and runbooks have a long tail. POL-010 (severity policy), POL-014 (access control), POL-019
  (budget), RB-017 (escalation matrix), RB-023/RB-024 (failover) and PM-015 (failover postmortem) run
  600–907 tokens. That makes section-aware chunking matter.
- The corpus has **681 `#`/`##` sections** in total, with a median of 4 per doc (min 3, max 10).
- The whole corpus is about 40k tokens. Embedding about 700 chunks with a 384-dim CPU model takes about
  1 MB of vectors, well within the "~5 GB free" laptop budget.

**Difference from APR-001's chunk estimate.** APR-001 assumed "about 1,200 chunks", which would make a
random top-5 hit a single relevant chunk 0.42% of the time. Section-level chunking of this corpus gives
about 681 chunks, so a random top-5 hit is about 0.73% (5/681). Retrieval is still a real test (a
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
- **SLA credits** (POL-005, TKT-006: 99.89% for an Enterprise account gives a 10% credit).
- **SEV1 postmortem deadline:** 5 business days (POL-010, FAQ-009).
- **Failover RTO:** v4 is the current version (RB-024, PM-015).
- **Q3 cost totals** (POL-015/016) and **October and November totals** (POL-017/018) are internally
  consistent. The RI-2026-044 saving of USD 6,900 per month matches USD 82,800 per year in POL-019.

Cost figures in the docs are **not** synchronised with the SQL seed (`data/sql/`, T-002). Cross-domain
items (T-007) must not assume they match unless sql-data-gen aligns them.

## Files in `tools/`
| file | purpose |
|---|---|
| `corpus_lib.py` | roles.yaml evaluator, the `derive()` helper (used only for the 7 near-duplicate docs; it fails if a replacement target is missing), and parsing helpers |
| `content_policies.py`, `content_runbooks.py`, `content_runbooks_restricted.py`, `content_postmortems.py`, `content_faqs.py`, `content_tickets.py` | Hand-written doc bodies. Tickets use one helpdesk-form layout, but every ticket's facts are written per ticket. |
| `build_corpus.py` | Renders front matter, computes `allowed_roles`, writes the manifest |
| `verify_corpus.py` | Independent checks and stats (see above) |

`corpus_manifest.jsonl` exists for golden-set authors and tests. It must **not** be indexed by the
app, because its hazard notes describe the answers.
