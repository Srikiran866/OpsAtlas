---
id: T-012
title: Fix corpus contradictions from the final T-003 review
owner: doc-data-gen
step: 1
status: review
depends_on: [T-003]
needs_approval: APR-002
review_round: 1
---
## Goal
Fix R2-1..R2-7 from work/reviews/data-T-003-r2.md and doc-lane notes from work/reviews/data-T-011-r1.md, before golden sets are frozen. Started on the recommended option of APR-002 while it is pending (reversible).

## Acceptance criteria (each must be checkable)
- [x] R2-1 and R2-2 fixed as the review suggests
- [x] R2-3..R2-7 fixed or documented as DB-only/known in README
- [x] data/docs/README.md vendor names match the DB after T-011; PM-011 "31 minutes" matches its own timeline
- [x] verify_corpus.py exits 0; determinism hash recorded
- [x] Linked fields pinned by T-011 changed only if the DB is re-pinned in the same round (tell sql-data-gen)

## Handoff (filled by owner)
- Files changed (all under data/docs/):
  - tools/content_policies.py (POL-020 R2-1), tools/content_faqs.py (FAQ-012 R2-2, FAQ-003 R2-6),
    tools/content_postmortems.py (PM-015 R2-3, PM-004 new `## Severity` R2-4, PM-011 "43 minutes (10:37 to 11:20)" N7,
    PM-020 manifest split_fact note R2-7), tools/content_runbooks.py (RB-012 R2-6), tools/content_tickets.py (TKT-045 R2-5).
  - Regenerated corpus/*.md, corpus_manifest.jsonl, corpus_stats.json. README.md: vendor-name paragraph (N6) and B6
    table row, new "T-012 follow-ups" table, token table, section count 692->693, hash.
- Decisions:
  - R2-5: kept PM-018's "2 hours 5 minutes", because T-011 r2 re-pinned INC-0825 resolved_at to 22:03:02.
    So the fix went the other way: TKT-045 resolution prose "about 21:50 UTC" -> "about 22:05 UTC". This is not a
    pinned field; the ticket's resolved_at 2026-08-21 09:59 is later.
  - R2-6: chose the RB-012 option. SHP-6611 is also raised as soon as a whole carrier feed outage is detected.
    FAQ-003 got the same clause. PM-009/TKT-019 are unchanged.
  - R2-2: FAQ-012 option. RB-019 is unchanged and still free of the "security" stem.
  - No T-011-pinned field changed (subject, assignee, note times, incident titles, root cause, causing deploy,
    detect/ack/resolve times). Nothing new for sql-data-gen.
- Verified with (command + result):
  - `python3 data/docs/tools/build_corpus.py` x3 (incl. PYTHONHASHSEED=7). sha256 over sorted corpus files +
    manifest = 65068267...0bb728 all 3 times.
  - `python3 data/docs/tools/verify_corpus.py --json data/docs/corpus_stats.json`: "OK: 150 docs, all checks
    passed", exit 0. Run against the DB after the T-011 r2 reload: INC-0796 03:40:00, INC-0825 22:03:02,
    INC-0906 01:11:29; vendors Ottermail/Cobblecode/Abacora/Askmere.
  - grep: 0 hits in corpus for "31 minutes", "21:50", "added after INC-0814", "SEV2 target of 60".
    0 hits in corpus for any DB-only or old vendor name.
- Numbers: 150 docs (25/40/50/20/15), sensitivity 45/68/37, hazards 105/52/28/14/12 (unchanged).
  Tokens 42,466 total (was 42,340), median 243. 693 sections.
- Open questions: PM-004's ">1,000 checkout payment attempts" is a new narrative fact with no DB counterpart.
  T-007 should not ask it from the DB.
