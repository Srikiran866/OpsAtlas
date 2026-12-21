---
task: T-012
round: 1
reviewer: common-data-gen
verdict: pass
date: 2026-12-21
---
# Data review: T-012 corpus follow-ups (round 1)

## Verdict: **pass**

All seven findings (R2-1..R2-7) and the doc-lane notes N6/N7 are resolved. I re-read every doc
T-012 changed, and each doc that states or contradicts the same fact. The edits introduced no
new contradiction. Three doc-lane nits remain. None blocks golden writing, but T-005/T-007
should know about them (below).

## Reproducibility and mechanics

- **Rebuild from the generators.** I copied data/docs + data/common to /tmp, deleted the corpus
  and ran `build_corpus.py`. The output is byte-identical to the committed corpus (`diff -r`
  empty). sha256 over sorted docs + manifest = `65068267…0bb728`, equal to README:36.
- **`verify_corpus.py`:** "OK: 150 docs, all checks passed", run against the DB after the T-011
  r2 load.
- **Round-1/2 mechanical suite** (`/tmp/rv003` c1–c10, r2a–r2c):
  - `allowed_roles` mismatches: 0; per-persona doc counts unchanged.
  - Hazards: 105/52/28/14/12.
  - Near-duplicate max non-pair: 0.048; shared long sentences: 0.
  - C-DOC-7: only the 4 known hits.
  - Paraphrase titles: unchanged.
  - Postmortem deadlines: 0 late.
  - Split-fact numbers: only the known derived values.
- **Section count:** 693, as in the README. Zero hits for "31 minutes", "21:50", "added after
  INC-0814", "SEV2 target of 60".
- **`extract_pinned_links.py --check`:** up to date, so no T-011-pinned fact moved.

## Findings verified

| Item | Status | Evidence |
|---|---|---|
| R2-1 POL-020 vs PM-008 | **Fixed** | POL-020:31-33 now reads "Tallyhop SMS … stays the secondary SMS provider; automatic failover to it was enabled after INC-0814". This agrees with PM-008:28 (manual switch existed) and PM-008:32-33 (automatic switching added), and with RB-032:23-29. |
| R2-2 FAQ-012 vs RB-019 | **Fixed** | FAQ-012:29 now reads "routes the ticket to the account takeover desk (part of the Security desk)". RB-019:40 says "account takeover desk", and RB-019 still has no "security" stem (r2a). |
| R2-3 PM-015 | **Fixed** | PM-015:68-69 says "within the SEV1 target of 30 minutes, which applied until the downgrade at 00:40". 00:09 + 14 = 00:23, which is under the 30 minutes in POL-010:23. |
| R2-4 PM-004 | **Fixed** | The new `## Severity` (PM-004:34-36) is consistent with POL-010:47-53: 23 min is under the 30-min limit, but more than 1,000 attempts failed, so criterion 2 is not met. INC-0638 is sev1 in the DB. |
| R2-5 PM-018 / TKT-045 | **Fixed (other direction, accepted)** | The DB is re-pinned to PM-018's 2 h 05 m (22:03:02). TKT-045:36 says "about 22:05". The 2-minute gap is covered by "about". |
| R2-6 SHP-6611 | **Fixed** | RB-012:18-20 and FAQ-003:33-34 add the immediate flag on a carrier-feed outage. PM-009 and TKT-019 (00:29 "Many shipments flagged SHP-6611") are now consistent. The 48-hour rule is unchanged. |
| R2-7 PM-020 manifest | **Fixed** | The split_fact note says "cancelled with the duplicate cleanup procedure and refunded" (PM-020:33). 1,029 + 54 = 1,083. |
| N6 data/docs/README vendors | **Fixed** | README:19-24 uses the post-T-011 names. 0 old names in the corpus. |
| N7 PM-011 | **Fixed** | PM-011:46 says "43 minutes in total (10:37 to 11:20)", matching its own table, PM-001:31-37 and the DB (detected 10:37, resolved 11:20). |

## New duration rule vs the corpus

The T-011 r2 rule is `resolved = started + stated duration` when the doc states only a duration,
with the convention "end of customer impact". I checked it against every duration or time span
stated in PM-001..020, against TKT-006/015/016/045/046 and RB-028/038, and against the DB.
- **No doc contradicts the three pinned values:**
  - INC-0796: 74 min.
  - INC-0825: 2 h 05 m, against TKT-045 "about 22:05".
  - INC-0906: 26 min. TKT-015/016 notes all fall after 01:11 and describe the cleanup, which
    the convention excludes.
- **Pre-existing mismatches (not caused by T-012):** INC-0763, INC-0610, INC-0824 and INC-0843.
  These are recorded in data-T-011-r2 T11-N3. Durations on these stay out of golden items.

## Spot-check and error rate

- **Docs read in full or in the relevant sections (30):**
  - Changed in T-012: POL-020, FAQ-012, FAQ-003, RB-012, PM-004, PM-011, PM-015, PM-020 (plus
    its manifest entry), TKT-045.
  - Neighbours checked for consistency: PM-008, RB-032, RB-019, PM-009, TKT-019, POL-010, PM-017,
    PM-018, PM-007, PM-010, PM-013, PM-014, PM-019, PM-001, PM-002, PM-003, TKT-015, TKT-016,
    TKT-046, RB-028, RB-038.
- **Mechanically checked:** all 150 docs (suite above) and all 50 ticket docs against the DB
  (service, incident, notes).
- **Error rate:** 0/30 major (contradiction or false label) = **0%**. 3/30 with a nit = 10%
  (PM-011, POL-020, data/docs/README). Round 2 of T-003 was 4.0% major.

## Non-blocking nits (doc lane; fix whenever doc-data-gen next touches these files)

**T12-N1. PM-011:46 "against the SEV1 aim of 15".**
- No doc defines a 15-minute detection-to-mitigation aim. POL-010:23's 15 minutes is "incident
  commander assigned within".
- Fix: drop the clause, or define the aim in POL-010.
- Golden: do not ask "what is the SEV1 mitigation aim".

**T12-N2. data/docs/README.md is stale in two places.**
- The "Still DB-only or to be avoided" paragraph still lists "ticket->service / ticket->incident
  for the 26 tickets listed in N1". T-011 r2 pinned these, so they are now answerable (50/50
  verified).
- README:250 still says "692 chunks … 5/692". The corpus now has 693 sections.

**T12-N3. POL-020:32 "automatic failover to it".**
- For the United Kingdom, Tallyhop is primary (RB-032:27), so failover there goes to
  Brightquill.
- Precise wording: "automatic failover between the two was enabled after INC-0814".
- Golden: ask about failover direction from RB-032 only.

**Open question from the handoff (PM-004 ">1,000 attempts"):** agreed. The DB has no
payment-attempt table, so it is doc-only.
