---
id: T-003
title: Build the 150-document corpus
owner: doc-data-gen
step: 1
status: review
depends_on: ['T-001']
needs_approval: null
review_round: 2
---
## Goal
Build the 150-document corpus, per APR-001 (work/approvals/APR-001-step-1-spec.md).

## Acceptance criteria (each must be checkable)
- [x] 150 docs: 25 policy, 40 runbook, 50 ticket, 20 postmortem, 15 faq
- [x] Sensitivity 30/45/25 public/internal/restricted (within +-2 docs)
- [x] >=10 docs per hazard: near_duplicate_version, exact_code_or_id, paraphrase_only, whole_table, split_fact
- [x] allowed_roles consistent with roles.yaml; README with counts and token length distribution

## Decisions made (and the data behind them)
- Sensitivity split 45/68/37. C-DOC-1 (50 tickets internal) and C-DOC-2 (no restricted FAQ) fix the 100 non-ticket docs at 45 public, 18 internal and 37 restricted. That is within +0/+0.5/-0.5 docs of 30/45/25%.
- Restricted docs are split by role exclusivity: 25 SRE-only (17 runbooks, 8 postmortems), 9 finance-only (8 restricted finance policies per C-DOC-3, plus RB-039), and 3 visible to no role (POL-023/024/025, under the C-DOC-5 cap of 5). Every role has exclusive content: support 53, SRE 34, finance 9.
- Public docs (45) are spread across policy 9, runbook 16, postmortem 9 and faq 11, so every role has answerable items of every type. The smallest visible pool is finance with 56 docs, enough for 40 golden items per role.
- Tickets are 25 cross-team sibling pairs (C-DOC-6) built around shared symptoms or incidents. Per team: 14/9/12/15 (payments/identity/fulfilment/enterprise).
- Near-duplicates come from a `derive()` helper that fails if a replacement target is missing, so a pair can never be an accidental identical copy. The 7 pairs score 5-gram Jaccard 0.256-0.797; all other 11,168 pairs score <= 0.050. The verifier enforces a 0.20 split, and this is the evidence that no doc is templated filler.
- Hazard notes go in `data/docs/corpus_manifest.jsonl`, not in front matter. They describe answers, so they must not be indexed by the app.
- Long tail: 8 docs run 600-907 tokens, so that chunking and split_fact are tested on realistic long docs. Tickets stay short (156-266), like helpdesk exports.

## Handoff (filled by owner)
- Files changed (all new, all under data/docs/):
  - `corpus/*.md` (150 docs)
  - `corpus_manifest.jsonl`
  - `corpus_stats.json`
  - `README.md`
  - `tools/corpus_lib.py`, `tools/build_corpus.py`, `tools/verify_corpus.py`
  - `tools/content_{policies,runbooks,runbooks_restricted,postmortems,faqs,tickets}.py`
  - Outside data/docs/: only this task file (status and handoff).
- Verified with (command + result):
  - `python3 data/docs/tools/build_corpus.py` -> `wrote 150 docs`. Deterministic: two builds give the same SHA-256 over docs + manifest (d9d5362f...26d0ba).
  - `python3 data/docs/tools/verify_corpus.py --json data/docs/corpus_stats.json` -> `OK: 150 docs, all checks passed` (exit 0). It checks:
    - front-matter schema and key order
    - type counts
    - sensitivity within +-2 docs
    - allowed_roles against an independent re-implementation of the roles.yaml rules (0 mismatches)
    - C-DOC-1..6
    - at least 10 docs per hazard, with every hazard tag checked against the text (codes present; paraphrase query terms absent and doc terms present; whole tables with min rows; split-fact sections exist; near-dup pairs reciprocal with different versions)
    - near-dup vs filler similarity separation
- Numbers:
  - Types: policy 25, runbook 40, ticket 50, postmortem 20, faq 15.
  - Sensitivity: public 45 (30.0%), internal 68 (45.3%), restricted 37 (24.7%).
  - Hazards: near_duplicate_version 14 (7 pairs), exact_code_or_id 105 (50 of them tickets), paraphrase_only 12, whole_table 28, split_fact 52. 145/150 docs have at least one hazard; 5 are plain controls.
  - Visible per role: support_agent 103 (per persona 62-68, team-scoped), sre_engineer 84, finance_analyst 56. No-role docs: 3.
  - Tokens (words x 1.3), all docs: min 153, p25 194, median 234, p75 272, p90 385, max 907, total 40,386. Sections: 681 (median 4 per doc).
- Open questions:
  1. APR-001 assumed "about 1,200 chunks" (random top-5 hit rate 0.42%). This corpus has 681 sections and about 40k tokens, so section-level chunking gives about 680 chunks and a random top-5 hit rate of about 0.73%. Retrieval is still a real test (random hit rate under 1%). Reaching 1,200 chunks would need about 1.8x more text, or chunks of about 34 tokens. Manager: accept and correct the evidence line, or ask for longer docs? Changing the 150-doc count itself would be a G1 change.
  2. The cost figures in the finance docs (POL-015..019) are not aligned with the SQL seed's cost_records/budgets (T-002). If T-007 cross-domain items need docs and DB to agree, sql-data-gen should seed from these numbers (README lists them), or T-007 should avoid numeric doc-vs-DB comparisons.
  3. Fictional vendor names (Nimbusfield Cloud, Corvane Acquiring, Brightquill Messaging, Tallyhop SMS, ParcelTrail, Glintmetrics, Ostwind Fraud Labs) were invented and checked only by eye, not against a trademark database. common-data-gen review may want to confirm none collides with a real company.
  4. For the tester (T-008): `corpus_manifest.jsonl` must stay out of the retrieval index. verify_corpus.py can be ported into tests/ as is.

## Manager decisions on handoff (2026-12-21)
1. Chunk count: accepted, APR-001 evidence corrected (0.73% random hit rate). No longer docs.
2. Doc vs DB cost figures: cross-domain items (T-007) must not compare finance-doc cost figures with DB costs. No reseed.
3. Vendor-name realness check goes to the common-data-gen review.
4. Rework round requested for roles.yaml findings F2, F3, F9 (see work/reviews/test-T-001-r1.md).

## Handoff, review round 1 (filled by owner, 2026-12-21)
Scope: Manager decision 4 (review findings F2, F3, F9 in work/reviews/test-T-001-r1.md), implemented as
roles.yaml C-DOC-7, C-DOC-8, C-LINK-1 and C-LINK-2 (already present in roles.yaml when this round ran).

- Files changed (all under data/docs/, plus this task file):
  - `tools/content_tickets.py`, `tools/content_postmortems.py`, `tools/content_runbooks_restricted.py`,
    `tools/content_runbooks.py`, `tools/content_policies.py` (incident ids only in the last two)
  - `tools/build_corpus.py` (emits `db_ticket_id` / `postmortem_ref` after `hazards`; fails if missing)
  - `tools/verify_corpus.py` (C-DOC-7, C-LINK-1, C-LINK-2, C-DOC-8, incident citations; DB via psql)
  - `corpus/*.md` (84 docs changed: 50 tickets, 20 postmortems, 13 runbooks, POL-020), `corpus_manifest.jsonl`,
    `corpus_stats.json`, `README.md` (new sections "Cost and pay figures" and "Links to the ops database")
  - data/sql was only read (psql queries), not edited.
- Verified with (command + result):
  - `python3 data/docs/tools/build_corpus.py` twice -> same SHA-256 over docs + manifest
    (`1ef3c81cf4a945b8ff5fe8b69c0f2017332abe631d0c279e22e26bf896a88599`). The build does not need the DB.
  - `python3 data/docs/tools/verify_corpus.py --json data/docs/corpus_stats.json` -> `OK: 150 docs, all checks passed`
    (exit 0) against the DB at /tmp/pg. All round-0 checks still pass (types, sensitivity, 0 allowed_roles
    mismatches, C-DOC-1..6, hazards, near-dup separation 0.26-0.80 vs <= 0.050).
  - Mutation check: 14 deliberate breaks of the rendered files (restored cost sentences x4, a salary line,
    foreign db_ticket_id, wrong merchant, foreign email + company, shifted Opened, wrong severity, wrong date,
    wrong owner, reused ref, back-dated incident citation) -> 31 failures, every break caught; then rebuilt.
- Numbers:
  - C-DOC-7: 4 violations found, all in restricted docs visible to SRE (RB-027, RB-032, RB-037, PM-017);
    figures removed, no sensitivity change. Mix still 45/68/37 (30.0/45.3/24.7%), allowed_roles unchanged.
    Cost figures now only in POL-015..POL-020 + RB-039 (restricted, tm_finance); pay figures only in POL-024
    (restricted, tm_people, no role). 0 public/internal docs with cost or pay figures.
  - C-LINK-1 / C-DOC-8: 50/50 ticket docs linked to 50 distinct tickets rows; team, customer (company, id,
    plan), requester, priority, status, category and Opened (to the minute) equal the row; 0 foreign PII.
    10 of the 50 rows carry the incident's incident_id; 48 requesters are the customer contact.
  - C-LINK-2: 20/20 postmortems linked to 19 distinct incidents (PM-001 + PM-011 share PM-2026-016, see Q1);
    service, owner team, start date, severity and timeline start time equal the row. 7 severities changed
    (no incident of the old severity exists for that service); PM-010 owner tm_sre -> tm_eng_fulfillment.
    All 53 docs citing an incident now use DB ids (INC-0578 style); every cited id exists.
  - Tokens: total 41,193 (was 40,386); tickets 162-278.
- Open questions:
  1. roles.yaml C-LINK-2 says `unique: true`, but PM-001 (public report) and PM-011 (internal postmortem)
     are the declared near-duplicate pair of ONE incident, so both carry PM-2026-016. The verifier allows a
     shared ref only for a reciprocal near_duplicate_version pair. Manager: amend roles.yaml to
     "unique except a declared near_duplicate_version pair" (recommended: keeps the public-vs-internal
     version hazard and a support-vs-SRE contrast on one incident), or tell me to move PM-001 to another
     incident (loses that pair; near_duplicate_version would drop from 14 to 12 docs, still >= 10).
  2. Postmortem narrative durations are the story's own; only ids, date, start time, severity, service and
     owner are DB-consistent. Every stated "mitigated" time is at or before incidents.resolved_at. Suggest
     T-007 takes timestamps/durations from the DB, not from postmortem prose (same idea as decision 2).
  3. The links are frozen copies of the current seed. If T-002 regenerates data/sql/seed.sql with different
     ticket or incident rows, the verifier will fail and the links must be re-matched; please tell
     doc-data-gen if the seed changes.
  4. The old merchant names and CS-/MER- ids are gone; golden_docs.jsonl (T-005) does not exist yet, so
     nothing downstream needed updating.

- Manager (2026-12-21, after rework r1): accept the shared postmortem_ref for the declared near-duplicate pair PM-001/PM-011; common-data-gen amends roles.yaml C-LINK-2 to "unique except a declared near_duplicate_version pair".
- Manager (after data-T-003-r1): B6 resolved by pinning the DB to the docs (T-011, sql-data-gen). doc-data-gen fixes B1-B5 and minors in round 2 without changing the linked fields T-011 pins.

## Handoff, review round 2 (filled by owner, 2026-12-21)
Scope: work/reviews/data-T-003-r1.md B1-B5 and N1-N6 (N7 vendor names left as they are, per Manager).
B6 is handled by T-011 (DB pinned to docs); no T-011 field was changed (see "Linked fields" below).
A previous run of this round was cut off; its partial edits (B1, TKT-015/028, N2, N3, N6) were reviewed,
kept and completed.

- Files changed: `data/docs/tools/content_{policies,runbooks,runbooks_restricted,postmortems,tickets,faqs}.py`,
  24 rendered docs in `data/docs/corpus/`, `corpus_manifest.jsonl`, `corpus_stats.json`, `README.md`; this task file.
  `tests/data/test_roles.py` also shows as modified in the working tree; that is not from this task (tester lane).
- Fixes:
  - B1 TKT-005: Growth merchant now eligible for the 10% credit (99.89% < 99.9%), told to file a billing
    request within 30 days after month end (POL-005). Agrees with TKT-006 and POL-005.
  - B2 RB-039 v2.1 and POL-021 aligned: draft on business day 5, queries days 5-9, final report and recharges day 10.
  - B3 POL-020 v2026.5: added VC-2025-024 Halden Acquiring (`acq-backup-halden`) and VC-2026-004 Tallyhop SMS,
    a "Usage rates referenced by runbooks" table (the rates RB-027/RB-032 point to), dropped the "evaluating a
    second SMS provider" line. RB-027 names Halden Acquiring. Contract ids checked: no clash with DB `VC-NNNN`.
  - B4 POL-010 v3.2: section 5 now has written upgrade (tier-2/3 degradation SEV3 -> SEV2) and downgrade criteria;
    section 8 uses the `INC-####` sequence. DB severities kept; every postmortem whose severity differs from its
    POL-010 section 2 level now says why: PM-003/005/006/007/008/009/010 (raised by IC), PM-015 (declared SEV1 at
    00:12, downgraded to SEV2 at 00:40 by IC and ops lead), PM-018 (opened SEV2, downgraded to SEV3), PM-020
    (SEV1 by section 2, >5% checkout failing). I swept all 20, not only the 4 flagged.
  - B5 PM-006 retitled "Late Buyer Purchase Notices on 31 March 2026" and "confirming" removed. TKT-015 (note 3 no
    longer gives the per-order amount) and TKT-028 (note 2 no longer gives USD 640) now really split. All 52
    split_fact notes re-read against their sections: notes corrected for TKT-004, PM-005, PM-015, PM-017,
    RB-038; the rest true.
  - N1 README shared-ref sentence updated. N2 `MER-` -> `CUS-` (FAQ-012, RB-017, RB-019, RB-026; 0 `MER-` left).
    N3 TKT-028 team lead = Arjun Tanaka (EMP-5069, tm_sup_fulfillment, Support Manager, manager of the
    agent EMP-1004). N4 PM-020 updated_at 2026-10-21 (5 business days). N5 RB-009 (no `returns-service`,
    "back", "send", "number") and RB-019 (no "Identity", "confirming", "Security"). N6 POL-024 uses L1-L5/M1-M2;
    bands contain the DB salary min/max per level for engineering and SRE (e.g. L3 95,000-137,000 vs DB
    96,500-136,400), bonus ranges match DB bonus_target ranges.
- Verified with:
  - `python3 data/docs/tools/build_corpus.py` twice -> same SHA-256 over docs + manifest
    `f17779256df98ff36fae963afc4945a1e0cd321774d682feb23a21180d52ca66`.
  - `python3 data/docs/tools/verify_corpus.py --json data/docs/corpus_stats.json` -> `OK: 150 docs, all checks passed`.
  - Own checks (scripts in /tmp, not committed): postmortem publication vs POL-010 section 4 for all 20 -> 0 late
    (max SEV1 5 business days, max SEV2 10); stemmed paraphrase check over 12 docs -> only generic words shared;
    sentences of >= 10 words shared outside declared pairs -> 1 (a POL-017/018 table row, pre-existing).
- Numbers: counts, sensitivity 45/68/37 and allowed_roles unchanged. Hazards 14/105/12/28/52. Near-dup pairs
  0.260-0.799, max non-pair 0.050. Tokens 42,340 (was 41,193); 692 `##` sections (random top-5 hit 0.72%).
- Linked fields (T-011): no ticket subject, assignee/note author, note timestamp, incident root cause, causing
  deployment, or detection/ack/resolve time was changed. Changed in linked docs, for T-011 awareness: PM-006
  title (not a pinned field); PM-015 timeline 00:12 row text (declared SEV1, time unchanged) and a new 00:40
  downgrade row; PM-010 04:58 row text (time unchanged).
- Open questions:
  1. If T-011 also pins incident titles, PM-006's title changed in this round.
  2. README "Linked fields" table tells T-007 which doc fields are consistent with the DB only after T-011 lands.
