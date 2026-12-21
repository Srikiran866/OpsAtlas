---
task: T-003
round: 2
reviewer: common-data-gen
verdict: fail
date: 2026-12-21
---
# Data review: T-003 document corpus (round 2, final)

## Verdict: **fail** (narrow; nothing here blocks golden-set writing)

All round-1 blocking findings B1-B5 and minors N1-N6 are fixed. I confirmed each one with my own checks
(below), not with `verify_corpus.py`. The mechanical rules still hold on all 150 docs.

The verdict is fail because two of the round-2 fixes **introduced two new contradictions between docs that
the same role can see** (R2-1, R2-2). In round 1 I treated this class (B1-B3) as blocking, so I hold the same
bar here. Each one is a single-clause edit. Neither blocks golden-set writing if T-005/T-007 avoid the two
topics named below until the edits land. This is the last review round, so per CLAUDE.md this goes to the
human as a G7 decision.

**My recommendation for G7:** accept T-003. Open a small follow-up task for doc-data-gen that makes the two
edits (R2-1, R2-2) before the golden/adversarial freeze (G5). The minors (R2-3..R2-7) can ride along in that
task or stay as known issues.

## Error rate

| Sample | Docs | Major (contradiction or false label) | Any finding |
|---|---|---|---|
| Docs changed in round 2, re-read in full | 28 | 2 (POL-020, RB-019) = 7.1% | 6 (POL-020, RB-019, PM-015, PM-018, PM-009, PM-020 manifest note) = 21.4% |
| Spot-check, docs not read in round 1 | 22 | 0 = 0% | 1 (PM-004) = 4.5% |
| **Total** | **50** | **2/50 = 4.0%** | **7/50 = 14.0%** |

Each contradiction pair is counted once, against the doc that changed in round 2 (POL-020 for R2-1,
RB-019 for R2-2). Round 1 was 20% major and 29% any.

- Changed docs re-read (28): TKT-004, 005, 015, 028; PM-003, 005, 006, 007, 008, 009, 010, 015, 017, 018, 020;
  POL-010, 020, 021, 024; RB-009, 017, 019, 026, 027, 032, 038, 039; FAQ-012.
- New spot-check (22, none read in round 1): TKT-016, 025, 026, 033, 034, 036, 045, 049; PM-002, 004, 012,
  013, 019; POL-001, 008, 009; RB-005, 014, 033; FAQ-001, 003, 005.

## Round-1 findings: verification

| Item | Status | How I checked |
|---|---|---|
| B1 TKT-005 SLA credit | **Fixed** | TKT-005:39 now: Growth eligible for 10%, billing request within 30 days after month end. 1 − 47/44,640 = 99.895% < 99.9% (POL-005:22,30,40). Agrees with TKT-006:36,39 and FAQ-005. |
| B2 close calendar | **Fixed** | RB-039:18-31 and POL-021:30-34 agree: drivers day 3, draft day 5, queries days 5-9, final report and recharges day 10. Grep of "business day"/"recharge" over the corpus finds no third version. |
| B3 vendor register | **Fixed, but see R2-1** | POL-020:24,26 add VC-2025-024 Halden Acquiring (`acq-backup-halden`) and VC-2026-004 Tallyhop SMS. The usage-rate table (POL-020:37-40) agrees with RB-027:29 ("higher per-transaction rate") and RB-032:38 ("more expensive per message": 0.041 vs 0.029). Notice deadlines: 2027-01-31 − 30 d = 2027-01-01, 2027-02-28 − 60 d = 2026-12-30, both exact. README:15,265-267 list both vendors. The "evaluating" line is gone. C-DOC-7 still holds: RB-027/RB-032 carry no figures. |
| B4 severity vs POL-010 | **Fixed** | POL-010 v3.2 §5 (lines 40-54) now gives written upgrade and downgrade criteria, and §8 uses `INC-####`. Against DB `services.tier`, every postmortem's severity is now explained: PM-003/006/007/009 (upgrade criterion 1), PM-005/010 (criterion 2), PM-008 (criterion 3), PM-015 (declared SEV1, downgraded by criterion 2: 19 min, < 400 attempts), PM-018 (tier-1 degraded SEV2, downgraded by criterion 3: 3/12 hosts), PM-013/016 (§9 SEV1, downgraded by criterion 1), PM-020 (SEV1 by >5% checkout). PM-012 (tier 3), PM-017 (tier-2 unavailable), PM-002/014/019 (tier-1 degraded) match §2 without comment. DB severity equals the doc for 20/20. Publication deadline by final severity: 0 late out of 20 (max SEV1 5 business days, max SEV2 10; PM-015 exactly 10). |
| B5 hazard tags | **Fixed** | PM-006 retitled; my stemmed check over all 12 paraphrase docs finds no query stem in any title except generic words already disclosed in README:192 (RB-014 "payment", RB-018 "outside"). All doc_terms present once whitespace is normalised (the 2 hits from my old c7.py are line-wrap artefacts). TKT-015: the shipped count (2) is only in the notes, USD 46.80 only in the resolution. TKT-028: Arjun Tanaka only in note 3, USD 640 not in the notes. TKT-004 note corrected. Mechanical check of all 52 split_fact notes: every number quoted in a note appears in a named section, except derived values (PM-001/011 "47 minutes" from the timeline) and section numbers. That is 0 false notes. |
| N1 README shared ref | **Fixed** | README:366-369. |
| N2 merchant id | **Fixed** | 0 `MER-` left; FAQ-012:18, RB-017:48, RB-019:29, RB-026:29,39 use `CUS-`. |
| N3 team lead | **Fixed** | Arjun Tanaka = EMP-5069, tm_sup_fulfillment, Support Manager, manager of EMP-1004 (Jonah Abernath, the note author). USD 640 > USD 250 agent limit, within the team-lead band (RB-018:32-33). |
| N4 PM-020 date | **Fixed** | 2026-10-21 = 5 business days after Wed 2026-10-14. |
| N5 weak paraphrase | **Fixed, but see R2-2** | RB-009 has no `returns-service`/"return"/"send"/"number"; RB-019 has no "Identity"/"Security". |
| N6 level codes | **Fixed** | POL-024 uses L1-L5/M1-M2. Each band contains the DB min/max salary of engineering + SRE employees at that level (e.g. L3 95,000-137,000 vs DB 96,500-136,400; M2 186,000-238,000 vs 187,900-237,200). Bonus ranges equal the DB ranges (L1-L3 5-10%, L4-L5 10-15%, M1-M2 17-24%). |
| B6 | Out of scope (T-011) | Observation only: my round-1 scripts now show the DB matches the docs: first note = `first_response_at` 50/50, last note ≤ `resolved_at`, postmortem detect/ack times equal the DB. T-011's own review owns this. |

Mechanical re-run (`/tmp/rv003/c1-c10.py`, plus new `r2a.py` stemmed paraphrase, `r2b.py` deadlines,
`r2c.py` split-fact numbers):
- 150 docs, types 25/40/50/20/15, sensitivity 45/68/37.
- `allowed_roles` 0/150 mismatches; per-persona counts unchanged.
- Hazards 105/52/28/14/12.
- Near-dup pairs 0.261-0.799, max non-pair 0.090 (POL-017/018); 0 shared ≥10-word sentences outside pairs.
- C-DOC-7: only the known FAQ-013/POL-013/TKT-005 hits, all policy terms, not Larkspur costs.
- `verify_corpus.py` → `OK: 150 docs, all checks passed`.

## Disputed items (the reason for fail)

**R2-1. POL-020 vs PM-008: when Tallyhop SMS was added. Introduced by the B3 fix.**
- POL-020:31-32 says Tallyhop SMS is "the secondary SMS provider it added after INC-0814".
- PM-008:28-29 says that during INC-0814 "We could move traffic to another partner, but only by hand", and
  PM-008:32 makes *automatic* switching the change. So a second provider already existed during the incident.
- PM-008 is public, so finance_analyst sees both docs.
- *Fix (one clause):* POL-020:32 → "Tallyhop SMS (VC-2026-004) stays the secondary SMS provider;
  automatic failover to it was enabled after INC-0814." VC-2026-004 can keep its id, since a 2026 contract
  can still predate August.
- *Blocks golden writing?* **No**, as long as no golden or cross item asks when the secondary SMS provider
  was added or whether one existed during INC-0814 until the fix lands.

**R2-2. RB-019 vs FAQ-012: where `auth-check-failed` tickets go. Introduced by the N5 fix.**
- RB-019:40 now says "hand it to the account takeover desk". It is the only mention of that desk in the corpus.
- FAQ-012:29 says the tag "routes the ticket to the Security desk". Before round 2, RB-019 said "Security desk"
  too.
- support_agent sees both docs, and "What happens after two failed authenticity checks?" is a natural
  support question.
- *Fix (one clause, keeps RB-019 free of the "security" stem):* FAQ-012:29 → "routes the ticket to the account
  takeover desk (part of the Security desk)". Or have RB-019 name no desk ("tag it `auth-check-failed`; the tag
  routes it automatically, see the tooling FAQ").
- *Blocks golden writing?* **No**, as long as no golden item asks which desk receives `auth-check-failed`
  tickets until the fix lands.

## Minor findings (not blocking, no golden item should depend on them)

- **R2-3. PM-015:56 names the wrong target (introduced in round 2).**
  - It says the 00:23 status page update was "within the SEV2 target of 60 minutes".
  - At 00:23 the incident was SEV1 (declared 00:12, downgraded 00:40), so the target that applied was SEV1's 30 minutes.
  - *Fix:* "within the SEV1 target of 30 minutes". Either way the answer to "was the update on time?" is yes.
- **R2-4. PM-004 vs the new POL-010 §5 downgrade criterion 2.**
  - INC-0638 is a tier-1 outage mitigated in 23 minutes, which is under the 30-minute limit.
  - PM-004 does not say how many payment attempts were affected. It only says order endpoints and 9.4% of API requests.
  - A reader cannot tell why the incident stayed SEV1.
  - *Fix:* add one Severity sentence to PM-004 (e.g. "not downgraded: more than 1,000 checkout payment attempts failed").
  - *Golden:* do not ask whether INC-0638 met the downgrade criteria.
- **R2-5. PM-018:23 duration (pre-existing).**
  - It says "2 hours 5 minutes" of impact.
  - The DB has INC-0825 from 19:58 to 21:52 (1 h 54 min), and TKT-045:37 says it was fixed "at about 21:50 UTC".
  - *Fix:* "1 hour 54 minutes". README already tells T-007 to take durations from the DB.
- **R2-6. SHP-6611 threshold (pre-existing).**
  - RB-012:18-19 and FAQ-003:33 raise `SHP-6611 tracking_stale` after **48 hours** without change.
  - PM-009:21 and TKT-019:33 show it 8-11 hours into INC-0843.
  - *Fix:* PM-009/TKT-019 should cite the feed failure (`SHP-6604`) instead, or RB-012 should add "or when a carrier feed is down".
  - *Golden:* ask about the 48-hour rule from RB-012/FAQ-003 only.
- **R2-7. PM-020 manifest split_fact note.**
  - The note says the 1,029 duplicates were "cancelled automatically".
  - The doc says they were cancelled "using the duplicate cleanup procedure", and RB-038 is a manual `orderctl` procedure.
  - *Fix:* reword the note. This is manifest text only and is not indexed.
- **For T-011, not T-003.**
  - PM-007:27 says the `SRX-3008` alert went to a business-hours queue, not to on-call.
  - The pinned DB row has an ack 3 minutes after detection (16:23 → 16:26).
  - The T-011 reviewer should check whether that ack time is intended.

## New spot-check: what was verified clean

- **POL-001/002 version pair.**
  - The 45 → 60-day window, USD 15 → 20 dispute fee and 14 → 10-day evidence deadline are consistent with FAQ-001 and TKT-028/029/036.
  - Both say "Status: Current", which is the intended version hazard. Only POL-002 says it supersedes POL-001.
- **TKT-036 arithmetic:** 34 days > 30-day return window (RB-009/FAQ-003), and 38 days < 60-day card window.
- **TKT-025/026 vs PM-008.**
  - Both agree with PM-008 on 16:35 recovery.
  - TKT-026's "sign-in is not covered by service credits" matches POL-005:16-17.
- **TKT-033/034:** consistent with RB-014 (identical body, same key, 24 h).
- **RB-033 vs PM-004:**
  - the 3-minute rollback propagation equals 14:14 → 14:17;
  - "the second rollback goes two versions back" matches PM-004:18.
- **RB-005 / POL-008 / FAQ-001/007/008:** 1.0% conversion fee plus 1 business day, 16:00 UTC cut-off, 3-business-day pause.
- **PM-013:** §9 SEV1, downgraded after Security ruled out theft (criterion 1). Detection 05:03.
- **PM-019:** 13:04 → 13:42 = 38 minutes.
- **PM-012:** 1.5 h late (04:00 → 05:37 ≈ 1 h 37 min, stated as "about").
- **POL-009 / FAQ-005:** no conflicts with POL-005 or RB-017.
