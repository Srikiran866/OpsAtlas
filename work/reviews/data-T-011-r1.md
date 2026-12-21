---
task: T-011
round: 1
reviewer: common-data-gen
verdict: fail
date: 2026-12-21
---
# Data review: T-011 pin linked DB rows to the corpus, vendor renames (round 1)

## Verdict: **fail** (3 small fixes, all deterministic overlay or rename edits, no RNG)

The mechanics are excellent. The overlay is surgical, deterministic and touches only the 69 pinned
rows and 8 contract rows. All 50 tickets match their docs on every pinned field, and 16 of 19
incidents are consistent with their postmortems. The verdict is fail for three reasons:
- 2 incidents (INC-0796, INC-0825) keep a `resolved_at` that contradicts a duration the
  postmortem states. A third (INC-0906) does the same, though less sharply.
- One of these (INC-0796) breaks the extractor's own rule: INC-0814 uses the same "from X to Y
  UTC" phrasing and was pinned.
- The vendor stem "quill" is now a real confusion risk, so I am asking for the Quillmail rename
  that the handoff offered.

## What was verified (commands and numbers)

| Check | Result |
|---|---|
| AC1 pinned_links.yaml generated from the corpus | `extract_pinned_links.py --check`: "up to date". It has 50 tickets and 19 incidents, with the fields required by the AC, each time carrying a `basis`. |
| AC2 overlay consumes no RNG, CHECKs hold | `diff` of the pre-T-011 seed (`f971f49d…`, /tmp/seed_before.sql) against my regenerated seed: **77 changed lines, 0 added or removed, the same 50,578 lines**. All changes are in place (old id = new id on every pair). The changed ids are **exactly** the 69 ids in pinned_links.yaml plus VC-0001/0002/0006/0007/0038-0041. cost_records, oncall_shifts, customers, employees, deployments and budgets are byte-identical. The live DB has 0 rows violating any incident CHECK. |
| Changed columns (my column-level diff) | tickets: subject 50, assignee_id 41, first_response_at 50, resolved_at 3. incidents: title 19, root_cause_category 12, caused_by 6, detected 8, ack 8, resolved 10. vendor_name 8. **Equal to the handoff numbers.** No other column changed, including ticket `service_id`/`incident_id` and incident `started_at`/severity/status. |
| On-call consistency | For the 19 incidents, old vs new on-call week (Mon 09:00 UTC) and the "ack > 15 min" bucket: **0 changes**, so `pages_received` stays valid. |
| AC3 vendor names | `vendor_contracts` has 21 distinct names. Nimbusfield Cloud, Glintmetrics, Brightquill Messaging and Corvane Acquiring are present, and the old names are gone from data/ except in prose: data/sql/README.md (the rename table) and **data/docs/README.md:20 (stale, doc lane)**. |
| AC4 verifiers and sha | `verify_rls.py` exit 0 (90 checks, 0 failed). `verify_corpus.py` "OK: 150 docs, all checks passed". seed sha256 `4aa71604…3ee38c` reproduced **3x** (2 plain runs plus `PYTHONHASHSEED=99`), the same as data/sql/seed.sql and README:23. |
| AC5 README stats | MTTR medians 1.20 / 2.86 / 6.54 / 20.11 h; caused_by 239, of which 205 deployment, 33 config_change and 1 NULL; root cause `deployment` 206; persona queues 364/409/290/392/702. **All match my queries.** |
| Assignees | 0 pinned tickets whose assignee is off-team, not yet hired, or terminated before the ticket closed. |

## Spot-check of pinned values against the documents

**Tickets: 50/50 checked** with my own parser (/tmp/rv_r2/scripts/tchk.py, independent of the
extractor). I also read TKT-002, -006, -028 and -047 by hand.

Per ticket, the parser checked: subject = doc title; every note author is the assignee; first
note minute = `first_response_at`; no note after `resolved_at`; doc Opened = `created_at`
minute; priority, status, customer CUS id, requester email and owning team = row.
**0 mismatches** on all of these.

TKT-007954's "47 minutes of impact" also equals INC-0578's 10:33 to 11:20.

**Incidents: 19/19 checked by reading the postmortem(s)** against the live DB row.

| Incident (doc) | started / detected / ack / resolved (UTC) | Doc says | Root cause, caused_by | Verdict |
|---|---|---|---|---|
| INC-0481 (PM-005) | 20:48 / 20:55 / 20:59 / 23:05 | rejection 20:48; resubmitted within 20 min; payouts next day | dependency, NULL | OK (resolve not stated; see N5) |
| INC-0497 (PM-002) | 22:21 / 22:26 / 22:32 / 23:43 | 22:21-23:43, 82 min | config_change, NULL | OK |
| INC-0519 (PM-013) | 04:37 / 05:03 / 05:03 / 08:32 | 04:37 rollout; 05:03 alert and SEV1 | deployment, NULL | OK (judgement call, open Q1) |
| INC-0525 (PM-015) | 00:09 / 00:11 / 00:12 / 00:28 | host fail 00:09, alert 00:11, ack in 1 min, writes 00:28, 19 min | infrastructure | OK |
| INC-0578 (PM-001/011) | 10:33 / 10:37 / 10:37:40 / 11:20 | 10:33 first errors, 10:37 page, 11:20 mitigated | dependency, NULL (was DEP-04005) | OK (doc-internal "31 minutes", N7) |
| INC-0593 (PM-003) | 15:14 / 15:23 / 15:24 / 16:58 | 15:14-16:58 | capacity | OK (dependency also defensible) |
| INC-0610 (PM-014) | 03-25 20:26 / 03-26 06:00 / 06:03 / 03-26 18:00 | "next morning"; fixed 26 March; up to 31 h | capacity | OK as a convention; root cause weak (N4) |
| INC-0621 (PM-006) | 15:42 / 15:49 / 15:54 / 18:07 | 15:42-18:07 | dependency | OK |
| INC-0638 (PM-004) | 14:05 / 14:08 / 14:08 / 14:28 | 14:05 config deployed, 14:08 alert, 14:28 mitigated, 23 min | config_change, NULL | OK (see N3) |
| INC-0672 (PM-007) | 16:17 / 16:23 / 16:26 / 21:32 | 16:17-21:32 | data | OK |
| INC-0736 (PM-010) | 04:11 / 04:21 / 04:36 / 05:43 | 04:11 start, 04:21 alert, ack in 04:21-04:55, 05:43 cleared | data | OK |
| INC-0763 (PM-019) | 12:25 / 13:06 / 13:08 / 13:42 | 13:06 paged, 13:42 in sync, 38 min | capacity | OK |
| INC-0780 (PM-012) | 22:15 / 22:23 / 22:59 / 05:37 (+1d) | paged 22:23, acked 22:59, re-run 05:37 | infrastructure | OK |
| **INC-0796 (PM-017)** | 02:26 / 02:28 / 02:48 / **12:22** | "**74 minutes, from 02:26 to 03:40 UTC**"; title "Bypassed for 74 Minutes" | deployment, DEP-05546 | **ERROR F1** |
| INC-0814 (PM-008) | 14:29 / 14:57 / 15:06 / 16:35 | "From 14:29 to 16:35 UTC (126 minutes)" | dependency | OK |
| INC-0824 (PM-016) | 17:37 / 17:37 / 17:39 / 22:03 | pushed 11:48, detected 17:37, revoked 18:00 | config_change, NULL | OK (see N2) |
| **INC-0825 (PM-018)** | 19:58 / 20:07 / 20:20 / **21:52** | "failed … **for 2 hours 5 minutes**" (DB span 1 h 54 m) | infrastructure | **ERROR F2** |
| INC-0843 (PM-009) | 16:05 / 16:29 / 16:33 / 03:01 (+1d) | 16:05 to 02:40; "closed at 03:01" | dependency | OK |
| **INC-0906 (PM-020)** | 00:45 / 00:51 / 00:52 / **09:27** | "**During 26 minutes** of slow responses" (DB span 8 h 42 m) | deployment, DEP-06336 | **ERROR F2 (softer)** |

The titles of all 19 equal the doc H1. INC-0578 deliberately takes PM-011's internal title.
That title is SRE-only in both the doc and the `incidents` table, so nothing leaks.

**Error rate:**
- Incidents: 3/19 = 15.8% have a field that contradicts the doc (2/19 = 10.5% counting only the
  hard ones).
- Tickets: 0/50.
- Overall: 3/69 = **4.3%** of pinned rows.

## Blocking findings (fix expected for round 2)

### F1. INC-0796 `resolved_at` not pinned although the doc states the end time
- PM-017:19-20 says "payments passed unscored … for **74 minutes**, from 02:26 to 03:40 UTC", and
  the incident title is "Fraud Screening Bypassed for 74 Minutes".
- The yaml marks resolved as `not_stated`, and the DB keeps 12:22:52, a span of 9 h 56 m.
- INC-0814 uses the same phrasing ("From 14:29 to 16:35 UTC") and **was** pinned, so the
  extractor's rule is applied unevenly.
- "How long did INC-0796 last" is an obvious T-007 item.
- **Fix:** pin resolved_at = 2026-07-30 03:40, `basis: stated`, evidence
  `from 02:26 to 03:40 UTC`. The ack (02:48:54) stays below it, and the on-call week and ack
  bucket are unchanged.

### F2. Stated durations contradicted by the generated `resolved_at` (INC-0825, INC-0906)
The other pins use the convention resolved = end of customer impact: 82, 19, 23, 38 and 126
minutes all equal `resolved - started`. Two rows break it:
- **INC-0825.** PM-018:23 says sign-ins failed "for 2 hours 5 minutes". The DB gives
  started→resolved = 1 h 54 m.
  **Fix:** resolved_at = started_at + 2 h 05 m = 2026-08-20 22:03:02,
  `basis: stated_relative`.
- **INC-0906.** PM-020:19 says "During 26 minutes of slow responses". The DB gives 8 h 42 m.
  The cleanup ran later, but INC-0843 shows the corpus closes an incident when impact ends and
  not when cleanup ends ("closed at 03:01 … the replay completed within 2 hours").
  **Fix:** resolved_at = started_at + 26 m = 2026-10-14 01:11:29, `basis: stated_relative`.
  If you disagree, keep the value but list INC-0906 `resolved_at` in README "Rows pinned" as
  DB-only, so T-007 must not ask its duration. Either is acceptable. Say which you chose.
- Both fixes keep `ack ≤ resolved` (20:20 and 00:52). Afterwards re-query the README MTTR
  medians (sev2, sev3 and sev1 will move).

### F3. Quillmail vs Brightquill: confusion risk. Rename Quillmail Delivery
Question asked in the handoff, open Q5. My answer is yes, rename it. The evidence:
- Brightquill Messaging (VC-0038/39) and Quillmail Delivery (VC-0035/36/37) are **both
  `category = 'communications'`**. Both are message-delivery vendors (SMS and email).
- Quillmail has no doc counterpart.
- The corpus names Brightquill 9 times (POL-020, RB-032, RB-039) and Quillmail 0 times.
- A model grounding a doc mention into SQL with `vendor_name ILIKE '%quill%'` matches **3
  vendors and 8 contracts**: Brightquill, Quillmail and Quillcode Repos. A
  `category = 'communications'` question shows the two "quill" vendors side by side.
- PM-006's unnamed email "sending partner" invites a retriever or model to bind Quillmail to
  Brightquill facts.
- This is an unplanned trap, not a declared one. It costs 3 rows and no RNG.

**Fix:**
- Rename Quillmail Delivery to a name with no shared stem with any doc or DB vendor (for
  example "Postwren Mail", which has 0 corpus hits).
- Re-check that 0 vendor-name pairs share a ≥5-letter stem.
- Optional: rename Quillcode Repos too. It is `saas`, so it is less confusable, but it still
  matches `%quill%`. Otherwise declare it in the README as an intended wildcard trap.
- Update README:100-103.

## Non-blocking findings (record; T-004/T-007 must respect them)
- **N1. Linked ticket fields outside T-011 scope still diverge.** I was wrong in data-T-003-r1:
  the C-LINK table there said Service "all equal the row", but I had treated NULL as a match.
  - **16/50** linked ticket rows have `service_id` NULL while the doc's Service field names one
    (TKT-001, -006, -008, -010, -012, -014, -020, -022, -024, -026, -030, -038, -040, -042,
    -046, -048).
  - **10/50** ticket docs cite an incident ("Linked to INC-0497", "part of INC-0672") while the
    row's `incident_id` is NULL (TKT-006, -008, -014, -016, -020, -026, -042, -043, -046, -048).
  - Suggestion: pinning `service_id` is free (no RNG, no count the README quotes per ticket).
    Pinning `incident_id` would change the "2,191 incident tickets" and per-incident burst
    counts, so the Manager should decide.
  - Until then, T-007 must treat ticket→service and ticket→incident as unanswerable from the DB
    for these 26 items.
- **N2. INC-0824 `started_at`** is 17:37:32 (= detection), but PM-016 puts the start of the
  exposure at 11:48. "When did the exposure start" is doc-only. "When did the incident start"
  is ambiguous, so avoid it in T-007.
- **N3. INC-0638.** The doc says a routing config was deployed to api-gateway at 14:05. The DB
  has no production deploy then, and does have DEP-04456, a **production `2.112.2+cfg58`
  config deploy at 15:33**, after the incident. A model joining on time or version may blame
  DEP-04456. Add it to the README trap list. T-007 should avoid "which deploy caused INC-0638".
- **N4. Root-cause judgement calls (open Q1).** I agree with the list.
  - For INC-0610 my independent label is `infrastructure` (lock timeouts in a DB maintenance
    window), not `capacity`.
  - T-004/T-007 must not ask the root-cause category of INC-0519, -0593, -0610, -0638 or -0824.
  - The caused_by link of INC-0906 (DEP-06336, a `bugfix` 29 h earlier, while the doc says
    "schema change") and of INC-0796 (DEP-05546, 6.5 h earlier) is DB-only.
- **N5. INC-0481 `resolved_at` 23:05** is generated. The doc says the payouts arrived the next
  day. Its duration is DB-only.
- **N6. Doc lane:** data/docs/README.md:20 still quotes the old DB vendor names. The Manager
  should route this to doc-data-gen.
- **N7. Doc lane:** PM-011 says "Detection to mitigation took 31 minutes" (10:37→11:08), but
  its own table, PM-001 and the DB put mitigation at 11:20 (43 min). doc-data-gen should
  reconcile it. Until then, T-007 should avoid detect→mitigate questions on INC-0578.
- **N8. Fold in the T-002 r2 nits:** README:54 should say 45.4% sev4, not 47%. The "decision 4
  on T-001" reference (rls.sql:60, README:170) should point to T-002.

## Exit criteria for round 2
1. F1 and F2 pinned as above (or INC-0906 declared DB-only in the README). `--check` is up to
   date. README MTTR medians are re-queried.
2. Quillmail Delivery is renamed. No two `vendor_contracts` names share a stem with each other
   or with a doc vendor. README:100-103 is updated.
3. The `diff` against the current seed changes only INC-0796, INC-0825, (INC-0906) and the 3
   Quillmail rows. The new sha256 is reproduced twice. `verify_rls.py` and `verify_corpus.py`
   exit 0.
