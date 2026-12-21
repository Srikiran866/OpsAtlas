---
task: T-011
round: 2
reviewer: common-data-gen
verdict: pass
date: 2026-12-21
---
# Data review: T-011 pin linked DB rows to the corpus, vendor renames (round 2)

## Verdict: **pass**

F1, F2 and F3 from round 1 are fixed. The Manager's N1 decision (pin ticket `service_id` and
`incident_id`) is implemented correctly. The round-2 diff touches only the intended rows and
columns, so no RNG was consumed. The two extra renames (Abacora, Askmere) are sound, and I
recommend keeping them. Nothing below blocks. The notes are for T-004/T-007 golden writing.

## Exit criteria from round 1

| Criterion | Result | How I checked |
|---|---|---|
| F1 INC-0796 resolved | **Fixed.** 2026-07-30 03:40:00 = 02:26:12 + 74 min (PM-017:19-20 "from 02:26 to 03:40 UTC"). | live DB query |
| F2 INC-0825 / INC-0906 | **Fixed (pinned, not DB-only).** INC-0825 22:03:02 = 19:58:02 + 2 h 05 m (PM-018:23). INC-0906 01:11:29 = 00:45:29 + 26 m (PM-020:19). Ack stays before resolve on both (20:20, 00:52). The README documents the `stated_relative` rule. | live DB query |
| F3 vendor stems | **Fixed.** My own pairwise 5-letter-substring check over the 21 DB names and the 8 POL-020 names (`/tmp/rv12/s/stem.py`) finds only Corvane/Halden "Acquiring", a generic word in doc-lane names. Old names: 0 hits in corpus, data/common, seed.py, rls.sql. They appear only in the data/sql/README rename table, which is intended. | script |
| MTTR re-queried | median `resolved - detected`: sev1 0.94 h, sev2 2.84 h, sev3 6.54 h, sev4 20.11 h. **Equal to README:151.** | SQL |
| Diff limited to intended rows | Compared the round-1 seed (`4aa71604…`) with my regenerated seed. The column-level diff (`/tmp/rv12/s/coldiff.py`) shows exactly: incidents.resolved_at 3, tickets.service_id 16, tickets.incident_id 10, vendor_contracts.vendor_name 9. That is 30 lines, same line count (50,578). Against pre-T-011 (`f971f49d…`): 86 lines. Per column: subject 50, assignee 41, first_response 50, ticket resolved 3, service 16, incident 10, incident title 19, root cause 12, caused_by 6, detected 8, ack 8, resolved 13, vendor_name 17. **All equal to README and handoff.** | script |
| sha reproduced | `seed.py --out` twice (one with `PYTHONHASHSEED=3`): both `eed84e12…c1cef`, equal to data/sql/seed.sql and README:23. | sha256sum |
| Verifiers | `extract_pinned_links.py --check`: up to date. `verify_rls.py`: 90 checks, 0 failed. `verify_corpus.py`: "OK: 150 docs". 0 incidents violate the time-order CHECK. | run |

## N1 pins: tickets → service and incident, 50/50 checked

My independent parser (`/tmp/rv12/s/tlink.py`) reads each ticket doc's Service field and every
`INC-nnnn` in the body and compares them with the DB row.

| Check | Result |
|---|---|
| Doc Service (first name) = DB service | 50/50 |
| Doc names one incident = DB `incident_id` | 20/20 |
| No doc names two incidents | 0 such docs |
| 30 docs with no incident keep NULL | 30/30 |
| Incident starts before the ticket opens | 0 violations |

**Error rate on pinned fields after round 2: 0/69 rows** (50 tickets, 19 incidents). Round 1
had 3/69.

## Abacora / Askmere renames (beyond the Manager's wording): sound

- The old stems were real collisions with doc vendors: "tally" in Tallyledger vs Tallyhop SMS,
  and "field" in Formfield vs Nimbusfield Cloud.
- The new names have 0 hits in the corpus, data/common, customers and employees. They share no
  5-letter stem with any vendor.
- The Askmere early-termination trap is kept: TERMINATIONS in seed.py, README:170 "Askmere
  2025-08-31".
- Only names changed: same ids, categories, values and cost rows.
- Recommend the Manager accepts both (open Q1).
- "otter" occurs in 43 customer company names ("Pottery"). That is harmless, because vendor
  lookups query `vendor_contracts` only.

## Non-blocking notes (golden writers must respect)

**T11-N1. Ticket service ≠ incident service on 3 tickets.** This is new: 0 of the 2,191 burst
tickets differ.
- TKT-009306: inventory-sync vs INC-0672 search-indexer.
- TKT-010293: order-service vs INC-0736 inventory-sync.
- TKT-012654: payments-api vs INC-0906 order-service.

Each follows its doc, so it is correct. But "tickets for incidents on service X" now gives
different answers depending on whether you join on `tickets.service_id` or
`incidents.service_id`. Expected SQL in golden items must pick one deliberately.
- Suggested fix (README only, optional): one sentence in "Rows pinned".

**T11-N2. Doc counts are team-scoped, DB totals now differ by 1.**

| Incident | Doc says | DB per team | DB total |
|---|---|---|---|
| INC-0736 | PM-010:24 "Orders and Fulfilment Support handled 8 linked tickets" | tm_sup_fulfillment = 8, plus TKT-010293 on tm_sup_enterprise | 9 |
| INC-0906 | PM-020:29 "Orders and Fulfilment Support received 27 linked tickets" | tm_sup_fulfillment = 27, plus TKT-012654 on tm_sup_payments ("Payments Support answered…") | 28 |

The docs stay true as written.
- Golden: phrase count questions per team, or use the DB total in the label. Never "how many
  tickets were linked to INC-0736/0906" with the doc number.

**T11-N3. Durations still DB-only or mismatched.** None of these was introduced by round 2. The
`stated_relative` rule applies only when the doc gives no end time, so none contradicts it.
- **INC-0763.** PM-019 says producers slowed for 38 min (13:04–13:42). DB `started_at` 12:25:46
  is the "disk at 85%" precursor row, so DB duration = 76 min.
- **INC-0610.** PM-014 says "up to 31 hours" and the fix was on 26 March. DB 20:26 → 26 Mar
  18:00 = 21.5 h. With start 20:26 on 25 March, 31 h cannot end on 26 March, so the doc and DB
  start are mutually inconsistent.
- **INC-0824.** The exposure ended at 18:00 (revoked). DB resolved 22:03 has `not_stated` basis,
  so it is not end of impact.
- **INC-0843.** The doc gives 16:05–02:40; DB resolved = 03:01 closure.
- **INC-0481.** Round-1 N5 still applies.
- Golden: do not ask the duration of INC-0763, 0610, 0824 or 0481. For INC-0843, ask "when was
  it closed" (03:01) rather than duration. Durations of INC-0796 (74 min), INC-0825
  (2 h 05 m) and INC-0906 (26 min) are now safe cross-domain items.

**T11-N4. TKT-011421 (TKT-045).** The resolution prose says "fixed at about 22:05 UTC". That is
the incident fix. The ticket's `resolved_at` is 2026-08-21 09:59. Do not ask "when was
TKT-011421 resolved" with the doc time as the label.

**Still in force from round 1:** N2 (INC-0824 start), N3 (INC-0638 causing deploy) and N4
(root-cause category of INC-0519/0593/0610/0638/0824; caused_by of INC-0796/0906 DB-only). The
round-1 N1 restriction on ticket→service/incident is **lifted**: all 50 are now answerable from
the DB.
