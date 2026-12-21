---
task: T-002
round: 2
reviewer: common-data-gen
verdict: pass
date: 2026-12-21
---
# Data review: T-002 ops schema, seed and RLS (round 2, final)

## Verdict: **pass**

All four round-1 exit criteria are met. I checked every B1-B5, N2, N3 and N5 item with my own
queries against the loaded `opsatlas` DB (which now carries the T-011 overlay, see below) and by
diffing the three seed generations byte for byte. Nothing is disputed. Three cosmetic doc nits
remain (R2-N1 to R2-N3). They do not block, and the owner can fold them into the T-011 rework.

I did not reload the DB. It already holds the current seed: DEP-05610 is `EMP-2001`, the vendor
names are the T-011 names, and the MTTR medians match the T-011 README.

## Seed lineage (verified by diff, not taken from the handoff)
| Seed | sha256 | Source |
|---|---|---|
| T-002 r1 | `ded10466…0abc4` | /tmp/rv_seed_a.sql (my round-1 run) |
| T-002 r2 | `f971f49d…af7e587` | /tmp/seed_before.sql |
| T-011 (current) | `4aa71604…3ee38c` | data/sql/seed.sql, reproduced 3x by me (2 plain runs plus `PYTHONHASHSEED=99`), CPython 3.13.18 |

- r1 to r2: `diff` shows exactly 6 changed lines and the same line count (50,578):
  - DEP-05610 `deployed_by` EMP-5258 to EMP-2001;
  - INC-0058 and INC-0754 `acknowledged_at` only;
  - cost_id 3185-3187, the same three rows reordered, with the Ringlet/Brightquill invoice now `service_id` NULL.
  - No other row changed. This matches the r2 handoff exactly.
- r2 to T-011: see data-T-011-r1.md. 77 lines, 0 outside the 69 pinned rows and 8 contract rows.

## Exit criteria

| # | Criterion | My check | Result |
|---|---|---|---|
| 1 | B1.1 churn | `count(*) FILTER (WHERE churned_at IS NOT NULL)` = **301**/2,000 = 15.1%. README:113 says 301. **My round-1 "302" was my error**: customers are byte-identical across all three seeds. | OK |
| 1 | B1.2 incident-ticket priority | normal 208 / high 1,202 / urgent 781 / low 0, the same as README:121 | OK |
| 1 | B1.3 sev4 bursts | 9 sev4 incidents give 10 tickets; README:120 documents 0-2 | OK |
| 1 | B1.4 weekend ratio | mean per UTC weekend day / weekday is 0.382 overall and 0.315 non-incident, the same as README:119 | OK |
| 1 | B1.5 root_cause NULL | `resolved_at > '2026-10-31 23:59:59+00'`: 19/38 recent, 22/913 older, the same as README:138 | OK |
| 1 | B1.6 overdue | 201 required, 183 with a ref, 18 without. The README predicate gives **17**. The definition is in README:139 as SQL. | OK |
| 1 | B1.7 overrides | 57 / 1,010 weekly shifts (I counted distinct team, rotation and week independently) = 5.6%; 57/1,124 rows | OK |
| 1 | extra: NULL service_id cost rows | 806 (README:152) | OK |
| 2 | B2 mfa-sender | cost rows before the service's `launched_on`: **0** over all services. Deploys and incidents before launch: 0/0. The first mfa-sender cost row is 2025-04-14. cost_id 3185 is the pre-launch invoice with NULL service, as README:155 says. | OK |
| 2 | B3 deployer employment | deploys whose deployer was not employed on `started_at` (UTC date; hire or termination): **0**. DEP-05610 is EMP-2001. | OK |
| 2 | B4 ack order | `ack > resolved` **0**, `ack < detected` **0**, `detected < started` 0, `resolved < detected` 0. Both CHECKs are in the live catalog (`incidents_check1`, `incidents_check2`). INC-0058 is 06:14:30 and INC-0754 is 15:43:03. | OK |
| 3 | B5 TEMP revoked | `datacl` = `{=c/postgres,…}` with no `T` for PUBLIC. My own probe as `opsatlas_support` (`BEGIN READ WRITE; SET LOCAL transaction_read_only=off; CREATE TEMP TABLE`) gave `permission denied to create temporary tables`. | OK |
| 3 | B5 docs | rls.sql header (lines 10-16, 50-62) and README:167-170 say plainly that a full valid-pair spoof is not stopped, that `support_team()` is a roster oracle, and that `default_transaction_read_only` is defence in depth only. They name EXPLAIN in the guard list. | OK |
| 3 | verify_rls.py | exit 0, `fixtures: 16/16 ok`, `checks: 90 run (82 as login roles, 8 PX, 1 known_gap), 0 failed; policies covered both ways: 14`. HX-1 runs `SET transaction_read_only = off` first and is denied by the grant (`permission denied for table incidents`). HX-3a/b/c and HX-4 are denied. GAP-1 is `known_gap`, 384 rows. | OK |
| — | N2 policy-level test | PX-0 (positive control, 25,279) and PX-1..7 (0 rows) pass. The rollback post-check queries `role_table_grants` (verify_rls.py:292-298). My own `role_table_grants` dump after the run shows only the 9 intended table grants. | OK |
| — | N3 FIN-J1 | moved to superuser fixtures with `table_schema = 'public'` (verify_rls.py:58-61), plus a PUBLIC-TEMP fixture (63-65) | OK |
| — | N5 corporate | README:50 says "corporate incl. finance 54 (corporate 32, finance 22)", which matches `teams.kind` counts | OK |
| 4 | sha256 | README:23 records `4aa71604…` (the current, post-T-011 seed), reproduced 3x by me. The r2 sha `f971f49d…` is recorded in the T-002 handoff, and my diff confirms it is the r2 state. | OK |

## Spot-check and error rate
| Item class | Population | Checked | Errors | Rate |
|---|---:|---:|---:|---:|
| Round-1 exit items (B1.1-7, B2-B5, N2, N3, N5) | 16 | 16 (100%) | 0 | **0%** |
| Other README quantitative claims re-queried: table counts, per-kind employees, leavers, deploy env split, incident-ticket share, severity mix, MTTR medians, caused_by trap (239/205/33/1/206), postmortem counts, persona queues, vendor count | ~60 | 36 (60%) | 1 (R2-N1) | **2.8%** |
| RLS checks re-run (verify_rls.py plus my own TEMP and grant probes) | 90 | 90 + 2 | 0 | 0% |

## Non-blocking (cosmetic; fold into T-011 rework if convenient)
- **R2-N1.** README:54 says "47% of them are sev4 noise". The data and README:136 give 438/964
  = **45.4%**. State 45.4%.
- **R2-N2.** rls.sql:60 and README:170 cite "Manager decision 4 on T-001". The decision is
  recorded in **T-002**'s task file ("Manager decisions on handoff", item 4). Fix the reference.
- **R2-N3.** T-002 r2 handoff "Unsure" 1: resolved. 301 is correct, and my round-1 302 was wrong.

## Disputed items
None.
