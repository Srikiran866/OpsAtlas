---
id: T-003
title: Build the 150-document corpus
owner: doc-data-gen
step: 1
status: review
depends_on: ['T-001']
needs_approval: null
review_round: 0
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
