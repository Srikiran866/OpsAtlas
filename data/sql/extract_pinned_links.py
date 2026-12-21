#!/usr/bin/env python3
"""Extract the DB overlay for corpus-linked rows from the document corpus (T-011).

Reads ``data/docs/corpus/*.md`` (front matter and body) and writes
``data/sql/pinned_links.yaml``. ``seed.py`` applies that file after generation, without
consuming RNG, so the 50 linked tickets and the 19 linked incidents agree with the docs
(finding B6 of work/reviews/data-T-003-r1.md; Manager decision on T-011: the docs are the
richer narrative, so the DB is pinned to them).

What is extracted
-----------------
Tickets (every doc with ``db_ticket_id``):
  * ``subject``: the doc title without the ``TKT-nnnnnn: `` prefix.
  * ``assignee``: the author of the agent notes (if several authors, the author of the last
    note, i.e. the current owner). Resolved to an employee_id through roles.yaml personas;
    seed.py re-resolves by name against the generated employees and checks the team.
  * ``first_response_at``: timestamp of the first agent note.
  * ``last_note_at``: timestamp of the last agent note. seed.py sets
    ``resolved_at = max(generated resolved_at, last_note_at)`` so no note is written after closure.

Incidents (every doc with ``postmortem_ref``; the PM-001/PM-011 near-duplicate pair must agree):
  * ``title``: the internal postmortem title if there is one, else the public report title
    without the "Incident Report: " prefix and the " on <date>" suffix.
  * ``root_cause_category`` and ``caused_by_deployment_id``: curated per postmortem in SPEC below.
    Each carries an evidence regex that must still match the doc body, so the extractor fails
    loudly if a doc edit removes the sentence the label rests on.
  * ``detected_at``, ``acknowledged_at``, ``resolved_at``: each has a ``basis``:
      - ``stated``: the time is read from the doc with the SPEC regex (minute precision);
      - ``stated_relative``: derived from another stated time plus a stated offset
        (e.g. "acknowledged in 1 minute");
      - ``convention``: the doc states the day but not the hour; the value is a documented choice;
      - ``stated_relative`` with ``relative_to: started_at`` and ``offset_minutes``: the doc states the
        duration of impact (e.g. "for 2 hours 5 minutes"); seed.py sets resolved_at = started_at + offset;
      - ``not_stated``: the doc gives no time; seed.py keeps the generated value (for
        acknowledged_at, shifted by the same amount as detected_at so the generated ack
        latency is preserved) and asserts the detected <= acknowledged <= resolved order.

The rules for turning a stated minute into a timestamp live in seed.py (apply_pinned_links).

Usage::

    python3 data/sql/extract_pinned_links.py            # writes data/sql/pinned_links.yaml
    python3 data/sql/extract_pinned_links.py --check    # exit 1 if the file on disk is stale

Rerunnable: the output is a pure function of the corpus files, roles.yaml and SPEC.
Dependencies: stdlib + PyYAML.
"""

from __future__ import annotations

import argparse
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import yaml

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
CORPUS = REPO / "data" / "docs" / "corpus"
ROLES_YAML = REPO / "data" / "common" / "roles.yaml"
OUT = HERE / "pinned_links.yaml"

ROOT_CAUSES = ("deployment", "config_change", "capacity", "dependency", "infrastructure", "data", "unknown")

# Per postmortem_ref. Time specs:
#   ("stated", regex_with_one_HH:MM_group, day_offset_from_incident_date)
#   ("stated_relative", base_field, regex_with_minutes_group)
#   ("convention", "YYYY-MM-DD HH:MM", evidence_regex, note)
#   ("duration", regex_with_named_groups_h_optional_and_m)   resolved_at only: the doc states how
#       long the impact lasted; seed.py sets resolved_at = started_at + duration (second precision,
#       because started_at keeps its generated seconds). Convention: resolved = end of customer impact.
#   ("not_stated",)
# Regexes run on the body with all whitespace runs collapsed to one space.
SPEC: dict[str, dict[str, Any]] = {
    "PM-2025-095": {  # INC-0481 payouts delayed (PM-005)
        "root_cause": ("dependency", r"Our bank upgraded its file intake system"),
        "caused_by": (None, "bank format change, no Larkspur deployment"),
        "detected_at": ("not_stated",),
        "acknowledged_at": ("not_stated",),
        "resolved_at": ("not_stated",),
    },
    "PM-2026-001": {  # INC-0497 SSO failures (PM-002)
        "root_cause": ("config_change", r"configuration change to the time synchronisation settings"),
        "caused_by": (None, "time-sync settings change on the hosts, no service deployment cited"),
        "detected_at": ("not_stated",),
        "acknowledged_at": ("not_stated",),
        "resolved_at": ("stated", r"Sign-in recovered at (\d\d:\d\d) UTC", 0),
    },
    "PM-2026-004": {  # INC-0519 refresh token reuse (PM-013)
        "root_cause": ("deployment", r"merchant mobile app version \*\*5\.2\.0\*\*"),
        "caused_by": (None, "merchant mobile app release 5.2.0, not a server deployment row"),
        "detected_at": ("stated", r"\| (\d\d:\d\d) \| AUTH-1203 rate alert", 0),
        # "alert; SEV1 declared" in the same row: someone acknowledged by then.
        "acknowledged_at": ("stated", r"\| (\d\d:\d\d) \| AUTH-1203 rate alert; SEV1 declared", 0),
        "resolved_at": ("not_stated",),
    },
    "PM-2026-006": {  # INC-0525 database failover (PM-015)
        "root_cause": ("infrastructure", r"The host of `pg-primary-1` failed"),
        "caused_by": (None, "host failure"),
        "detected_at": ("stated", r"write-probe alert fired at (\d\d:\d\d) UTC", 0),
        "acknowledged_at": ("stated_relative", "detected_at", r"on-call engineer acknowledged in (\d+) minute"),
        "resolved_at": ("stated", r"Manual failover restored writes at (\d\d:\d\d) UTC", 0),
    },
    "PM-2026-016": {  # INC-0578 card payment failures (PM-001 public, PM-011 internal)
        "root_cause": ("dependency", r"failed and held connections open"),
        "caused_by": (None, "acquirer load balancer failure; the 11:08 deploy was the mitigation"),
        "detected_at": ("stated", r"\| (\d\d:\d\d) \| Alert on authorisation error rate pages", 0),
        "acknowledged_at": ("not_stated",),
        "resolved_at": ("stated", r"\| (\d\d:\d\d) \| Error rate back to baseline; incident mitigated", 0),
    },
    "PM-2026-018": {  # INC-0593 webhook delays (PM-003)
        "root_cause": ("capacity", r"occupied most delivery workers"),
        "caused_by": (None, "slow merchant endpoint saturating shared delivery workers"),
        "detected_at": ("not_stated",),
        "acknowledged_at": ("not_stated",),
        "resolved_at": ("stated", r"backlog was cleared at (\d\d:\d\d) UTC", 0),
    },
    "PM-2026-024": {  # INC-0610 refunds posted twice (PM-014)
        "root_cause": ("capacity", r"postings hit `LDG-5002 posting_lock_timeout`"),
        "caused_by": (None, "lock timeouts during a database maintenance window"),
        "detected_at": ("convention", "2026-03-26 06:00", r"raised `LDG-2207` the next morning",
                        "doc says 'the next morning' (nightly reconciliation); 06:00 UTC is a convention"),
        "acknowledged_at": ("not_stated",),
        "resolved_at": ("convention", "2026-03-26 18:00",
                        r"Compensating entries were posted for all 2,214 duplicates on 26 March",
                        ("doc gives the day (26 March) only; 18:00 UTC keeps start-to-fix within the "
                         "doc's 'up to 31 hours'")),
    },
    "PM-2026-027": {  # INC-0621 late order emails (PM-006)
        "root_cause": ("dependency", r"partner held back the excess"),
        "caused_by": (None, "sending partner volume ceiling"),
        "detected_at": ("not_stated",),
        "acknowledged_at": ("not_stated",),
        "resolved_at": ("stated", r"held messages were released by (\d\d:\d\d) UTC", 0),
    },
    "PM-2026-031": {  # INC-0638 API errors after routing change (PM-004)
        "root_cause": ("config_change", r"routing configuration change sent order API traffic to the wrong backend pool"),
        "caused_by": (None, "no production config deployment of api-gateway exists before 14:05 that day"),
        "detected_at": ("stated", r"\| (\d\d:\d\d) \| Alert fires; Platform on-call starts investigating", 0),
        "acknowledged_at": ("stated", r"\| (\d\d:\d\d) \| Alert fires; Platform on-call starts investigating", 0),
        "resolved_at": ("stated", r"\| (\d\d:\d\d) \| Incident mitigated", 0),
    },
    "PM-2026-036": {  # INC-0672 stale search (PM-007)
        "root_cause": ("data", r"product with an unusually large description"),
        "caused_by": (None, "oversized product document"),
        "detected_at": ("not_stated",),
        "acknowledged_at": ("not_stated",),
        "resolved_at": ("stated", r"lag cleared by (\d\d:\d\d) UTC", 0),
    },
    "PM-2026-050": {  # INC-0736 inventory reservation lag (PM-010)
        "root_cause": ("data", r"reservation message with a null warehouse ID"),
        "caused_by": (None, "malformed producer message"),
        "detected_at": ("stated", r"\| (\d\d:\d\d) \| `EVB-0001` fires", 0),
        "acknowledged_at": ("not_stated",),  # the row gives a 04:21-04:55 range only
        "resolved_at": ("stated", r"\| (\d\d:\d\d) \| Lag cleared\.", 0),
    },
    "PM-2026-055": {  # INC-0763 event bus disk full (PM-019)
        "root_cause": ("capacity", r"grew to 3\.1 TB"),
        "caused_by": (None, "debug topic retention filled a broker disk"),
        "detected_at": ("stated", r"\| (\d\d:\d\d) \| Under-replicated partition alert; SRE on-call paged", 0),
        "acknowledged_at": ("not_stated",),
        "resolved_at": ("stated", r"\| (\d\d:\d\d) \| Broker back in sync", 0),
    },
    "PM-2026-060": {  # INC-0780 reporting partitions late (PM-012)
        "root_cause": ("infrastructure", r"extract nodes in zone b lost their connections"),
        "caused_by": (None, "planned replica rebuild, not a service deployment"),
        "detected_at": ("stated", r"Platform on-call was paged at (\d\d:\d\d) UTC", 0),
        "acknowledged_at": ("stated", r"acknowledged at (\d\d:\d\d) UTC", 0),
        "resolved_at": ("stated", r"the re-run completed at (\d\d:\d\d) UTC", 1),
    },
    "PM-2026-063": {  # INC-0796 fraud screening bypassed (PM-017)
        "root_cause": ("deployment", r"A fraud model rollout doubled CPU use per request"),
        "caused_by": ("DEP-05546", "generated link kept: fraud-scorer production deploy 6.5 h before; doc names no DEP id"),
        "detected_at": ("not_stated",),
        "acknowledged_at": ("not_stated",),
        "resolved_at": ("stated", r"from \d\d:\d\d to (\d\d:\d\d) UTC", 0),
    },
    "PM-2026-064": {  # INC-0814 SMS passcodes (PM-008)
        "root_cause": ("dependency", r"delivery partner limited the volume it accepted from us"),
        "caused_by": (None, "SMS partner configuration error on its side"),
        "detected_at": ("not_stated",),
        "acknowledged_at": ("not_stated",),
        "resolved_at": ("stated", r"From \*\*\d\d:\d\d to (\d\d:\d\d) UTC\*\*", 0),
    },
    "PM-2026-065": {  # INC-0824 credential exposed (PM-016)
        "root_cause": ("config_change", r"credential was stored in a file instead of being fetched from the secrets vault"),
        "caused_by": (None, "credential committed in a configuration file; no deployment"),
        "detected_at": ("stated", r"detected by our secret-scanning partner at (\d\d:\d\d) UTC", 0),
        "acknowledged_at": ("not_stated",),
        "resolved_at": ("not_stated",),
    },
    "PM-2026-066": {  # INC-0825 authenticator codes rejected (PM-018)
        "root_cause": ("infrastructure", r"new hypervisor template did not include the time synchronisation agent"),
        "caused_by": (None, "host migration to a new hypervisor template, not a service deployment"),
        "detected_at": ("not_stated",),
        "acknowledged_at": ("not_stated",),
        "resolved_at": ("duration", r"failed on the first attempt for (?P<h>\d+) hours? (?P<m>\d+) minutes"),
    },
    "PM-2026-068": {  # INC-0843 shipment tracking (PM-009)
        "root_cause": ("dependency", r"partner rotated the secret it uses to sign carrier updates"),
        "caused_by": (None, "tracking partner secret rotation"),
        "detected_at": ("not_stated",),
        "acknowledged_at": ("not_stated",),
        "resolved_at": ("stated", r"incident was closed at (\d\d:\d\d) UTC", 1),
    },
    "PM-2026-076": {  # INC-0906 duplicate orders (PM-020)
        "root_cause": ("deployment", r"lock contention after a schema change"),
        "caused_by": ("DEP-06336", "generated link kept: order-service production deploy before the incident; doc names no DEP id"),
        "detected_at": ("not_stated",),
        "acknowledged_at": ("not_stated",),
        "resolved_at": ("duration", r"During (?P<m>\d+) minutes of slow responses"),
    },
}

NOTE_RE = re.compile(r"^\d+\. (\d{4}-\d\d-\d\d \d\d:\d\d) UTC, ([^:]+): ", re.MULTILINE)
HEADER_RE = re.compile(r"\*\*Incident:\*\* (INC-\d{4}) · \*\*Postmortem:\*\* (\S+) · .*?\*\*Date:\*\* (\d{4}-\d\d-\d\d)")


class ExtractError(Exception):
    pass


def parse(path: Path) -> tuple[dict[str, Any], str]:
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---\n"):
        raise ExtractError(f"{path.name}: no front matter")
    _, fm, body = text.split("---\n", 2)
    return yaml.safe_load(fm), body


def section(body: str, title: str) -> str:
    m = re.search(r"^## " + re.escape(title) + r"\s*$(.*?)(?=^## |\Z)", body, re.MULTILINE | re.DOTALL)
    if not m:
        raise ExtractError(f"section '## {title}' missing")
    return m.group(1)


def flat(body: str) -> str:
    return re.sub(r"\s+", " ", body)


def one(pattern: str, text: str, where: str) -> re.Match[str]:
    hits = list(re.finditer(pattern, text))
    if len(hits) != 1:
        raise ExtractError(f"{where}: pattern {pattern!r} matched {len(hits)} times (want exactly 1)")
    return hits[0]


def extract_ticket(did: str, fm: dict[str, Any], body: str, personas: dict[str, str]) -> dict[str, Any]:
    tid = str(fm["db_ticket_id"])
    title = str(fm["title"])
    if not title.startswith(tid + ": "):
        raise ExtractError(f"{did}: title does not start with '{tid}: '")
    notes = NOTE_RE.findall(section(body, "Agent notes"))
    if not notes:
        raise ExtractError(f"{did}: no agent notes parsed")
    stamps = [s for s, _ in notes]
    if stamps != sorted(stamps):
        raise ExtractError(f"{did}: agent notes are not in time order")
    authors = sorted({a.strip() for _, a in notes})
    owner = notes[-1][1].strip()
    svc = one(r"(?m)^\| Service \| ([a-z][a-z0-9-]*)(?: \(also involves [a-z0-9, -]+\))? \|[ \t]*$", body.replace("\r", ""),
              f"{did} Service")
    incs = sorted(set(re.findall(r"\bINC-\d{4}\b", body)))
    if len(incs) > 1:
        raise ExtractError(f"{did}: names {len(incs)} incidents {incs}; the ticket row holds one")
    out: dict[str, Any] = {
        "doc_id": did,
        "subject": title[len(tid) + 2:],
        "assignee_name": owner,
        "assignee_employee_id": personas.get(owner),
        "first_response_at": stamps[0],
        "last_note_at": stamps[-1],
        "notes": len(notes),
        # Primary service = first name in the Service field ("x (also involves y)" -> x).
        "service_name": svc.group(1),
        # The one incident the doc names, or null if it names none (the generated value is then kept).
        "incident_id": incs[0] if incs else None,
    }
    if len(authors) > 1:
        out["note_authors"] = authors
    return out


def incident_title(fm: dict[str, Any]) -> str:
    t = str(fm["title"])
    m = re.match(r"Postmortem INC-\d{4}: (.+)$", t)
    if m:
        return m.group(1)
    m = re.match(r"Incident Report: (.+?) on \d{1,2} [A-Z][a-z]+ \d{4}$", t)
    if m:
        return m.group(1)
    raise ExtractError(f"unrecognised postmortem title {t!r}")


def time_field(spec: tuple[Any, ...], text: str, base_day: str, got: dict[str, Any], where: str) -> dict[str, Any]:
    kind = spec[0]
    if kind == "not_stated":
        return {"value": None, "basis": "not_stated"}
    if kind == "stated":
        m = one(spec[1], text, where)
        d = datetime.strptime(base_day, "%Y-%m-%d").replace(tzinfo=timezone.utc) + timedelta(days=spec[2])
        return {"value": f"{d:%Y-%m-%d} {m.group(1)}", "basis": "stated", "evidence": m.group(0).strip()}
    if kind == "stated_relative":
        base = got[spec[1]]["value"]
        m = one(spec[2], text, where)
        t = datetime.strptime(base, "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc) + timedelta(minutes=int(m.group(1)))
        return {"value": f"{t:%Y-%m-%d %H:%M}", "basis": "stated_relative", "evidence": m.group(0).strip()}
    if kind == "duration":
        m = one(spec[1], text, where)
        gd = m.groupdict()
        minutes = int(gd.get("h") or 0) * 60 + int(gd["m"])
        return {"value": None, "basis": "stated_relative", "relative_to": "started_at",
                "offset_minutes": minutes, "evidence": m.group(0).strip()}
    if kind == "convention":
        m = one(spec[2], text, where)
        return {"value": spec[1], "basis": "convention", "evidence": m.group(0).strip(), "note": spec[3]}
    raise ExtractError(f"{where}: unknown time spec {kind}")


def extract_incident(ref: str, docs: list[tuple[str, dict[str, Any], str]]) -> dict[str, Any]:
    spec = SPEC.get(ref)
    if spec is None:
        raise ExtractError(f"postmortem_ref {ref} ({[d for d, _, _ in docs]}) has no SPEC entry; add one")
    results = []
    for did, fm, body in docs:
        text = flat(body)
        hm = HEADER_RE.search(text)
        if not hm or hm.group(2) != ref:
            raise ExtractError(f"{did}: incident header missing or names another postmortem")
        inc_id, day = hm.group(1), hm.group(3)
        cat, ev = spec["root_cause"]
        if cat not in ROOT_CAUSES:
            raise ExtractError(f"{ref}: bad root cause {cat}")
        rc = one(ev, text, f"{did} root_cause")
        got: dict[str, Any] = {}
        for f in ("detected_at", "acknowledged_at", "resolved_at"):
            got[f] = time_field(spec[f], text, day, got, f"{did} {f}")
        results.append((did, fm, inc_id, rc.group(0), got))
    # Near-duplicate pairs must agree on every pinned value.
    first = results[0]
    for other in results[1:]:
        if other[2] != first[2] or {k: v["value"] for k, v in other[4].items()} != {k: v["value"] for k, v in first[4].items()}:
            raise ExtractError(f"{ref}: {first[0]} and {other[0]} disagree on pinned values")
    internal = [r for r in results if str(r[1]["title"]).startswith("Postmortem ")]
    title_src = (internal or results)[0]
    dep, dep_note = spec["caused_by"]
    out: dict[str, Any] = {
        "postmortem_ref": ref,
        "doc_ids": [r[0] for r in results],
        "title": incident_title(title_src[1]),
        "root_cause_category": spec["root_cause"][0],
        "root_cause_evidence": {r[0]: r[3] for r in results},
        "caused_by_deployment_id": dep,
        "caused_by_note": dep_note,
    }
    for f in ("detected_at", "acknowledged_at", "resolved_at"):
        out[f] = first[4][f]
    return {first[2]: out}


def build() -> str:
    roles = yaml.safe_load(ROLES_YAML.read_text(encoding="utf-8"))
    personas = {p["name"]: p["employee_id"] for p in roles["personas"]}
    tickets: dict[str, Any] = {}
    pm_docs: dict[str, list[tuple[str, dict[str, Any], str]]] = {}
    errors: list[str] = []
    for path in sorted(CORPUS.glob("*.md")):
        try:
            fm, body = parse(path)
        except ExtractError as e:
            errors.append(str(e))
            continue
        did = str(fm.get("doc_id", path.stem))
        try:
            if fm.get("db_ticket_id"):
                tid = str(fm["db_ticket_id"])
                if tid in tickets:
                    raise ExtractError(f"{did}: db_ticket_id {tid} also used by {tickets[tid]['doc_id']}")
                tickets[tid] = extract_ticket(did, fm, body, personas)
            if fm.get("postmortem_ref"):
                pm_docs.setdefault(str(fm["postmortem_ref"]), []).append((did, fm, body))
        except ExtractError as e:
            errors.append(str(e))
    incidents: dict[str, Any] = {}
    for ref in sorted(pm_docs):
        try:
            for inc_id, v in extract_incident(ref, pm_docs[ref]).items():
                if inc_id in incidents:
                    raise ExtractError(f"{inc_id} linked by two postmortem refs")
                incidents[inc_id] = v
        except ExtractError as e:
            errors.append(str(e))
    unused = sorted(set(SPEC) - set(pm_docs))
    if unused:
        errors.append(f"SPEC entries with no postmortem doc: {unused}")
    if errors:
        raise ExtractError("\n".join(errors))
    doc = {
        "tickets": {k: tickets[k] for k in sorted(tickets)},
        "incidents": {k: incidents[k] for k in sorted(incidents)},
    }
    header = (
        "# GENERATED by data/sql/extract_pinned_links.py from data/docs/corpus (T-011). Do not edit by hand.\n"
        "# Applied by data/sql/seed.py after generation (no RNG consumed). Times are UTC, minute precision.\n"
        f"# {len(tickets)} tickets, {len(incidents)} incidents. Field rules: see the extractor docstring.\n"
    )
    return header + str(yaml.safe_dump(doc, sort_keys=False, allow_unicode=True, width=120))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, default=OUT)
    ap.add_argument("--check", action="store_true", help="exit 1 if --out differs from a fresh extraction")
    args = ap.parse_args()
    try:
        text = build()
    except ExtractError as e:
        print(f"extraction failed:\n{e}", file=sys.stderr)
        return 2
    if args.check:
        same = args.out.exists() and args.out.read_text(encoding="utf-8") == text
        print("pinned_links.yaml is up to date" if same else "pinned_links.yaml is STALE: rerun the extractor")
        return 0 if same else 1
    args.out.write_text(text, encoding="utf-8", newline="\n")
    data = yaml.safe_load(text)
    print(f"wrote {args.out}: {len(data['tickets'])} tickets, {len(data['incidents'])} incidents")
    return 0


if __name__ == "__main__":
    sys.exit(main())
