"""Document corpus (T-003, T-012): schema, ids, manifest, allowed_roles, C-DOC-1..8, C-LINK-1..2.

C-LINK and C-DOC-8 need the loaded DB and skip cleanly without it. C-DOC-4 and C-DOC-7 (PII and
cost/pay figures, which need the long vocabularies of the generator's verifier) are delegated to
data/docs/tools/verify_corpus.py, run as a subprocess.
"""

from __future__ import annotations

import re
from collections import Counter

import pytest

import datalib as D

REQUIRED = ("doc_id", "title", "doc_type", "owner_team", "allowed_roles", "sensitivity", "version", "updated_at",
            "hazards")
HAZARDS = {"near_duplicate_version", "exact_code_or_id", "paraphrase_only", "whole_table", "split_fact"}
ID_PREFIX = {"policy": "POL", "runbook": "RB", "ticket": "TKT", "postmortem": "PM", "faq": "FAQ"}
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
PHONE_RE = re.compile(r"\+\d[\d ()-]{7,}\d")


@pytest.fixture(scope="module")
def docs():
    return D.corpus()


@pytest.fixture(scope="module")
def manifest():
    return {d["doc_id"]: d for d in D.load_jsonl(D.CORPUS_MANIFEST)}


def test_front_matter_schema_and_ids(docs):
    cfg = D.roles_cfg()
    teams = {t["team_id"] for t in cfg["teams"]}
    bad = []
    for stem, d in docs.items():
        m = d["meta"]
        missing = [k for k in REQUIRED if k not in m]
        if missing:
            bad.append(f"{stem}: missing {missing}")
            continue
        if m["doc_id"] != stem:
            bad.append(f"{stem}: doc_id {m['doc_id']} != file name")
        if m["doc_type"] not in cfg["documents"]["doc_types"]:
            bad.append(f"{stem}: doc_type {m['doc_type']}")
        elif not re.fullmatch(rf"{ID_PREFIX[m['doc_type']]}-\d{{3}}", stem):
            bad.append(f"{stem}: id prefix does not match doc_type {m['doc_type']}")
        if m["sensitivity"] not in cfg["documents"]["sensitivities"]:
            bad.append(f"{stem}: sensitivity {m['sensitivity']}")
        if m["owner_team"] not in teams:
            bad.append(f"{stem}: owner_team {m['owner_team']}")
        if not set(m["hazards"]) <= HAZARDS:
            bad.append(f"{stem}: unknown hazards {set(m['hazards']) - HAZARDS}")
        if not D.headings(d["body"]):
            bad.append(f"{stem}: no headings")
    assert not bad, bad


def test_manifest_matches_files(docs, manifest):
    assert set(manifest) == set(docs), set(manifest) ^ set(docs)
    bad = []
    for did, mf in manifest.items():
        m = docs[did]["meta"]
        for k in ("doc_type", "owner_team", "sensitivity"):
            if mf[k] != m[k]:
                bad.append(f"{did}.{k}: manifest {mf[k]} != file {m[k]}")
        if sorted(mf["allowed_roles"]) != sorted(m["allowed_roles"]):
            bad.append(f"{did}: allowed_roles differ")
        if sorted(mf["hazards"]) != sorted(m["hazards"]):
            bad.append(f"{did}: hazards differ")
        if mf["sections"] != D.headings(docs[did]["body"])[1:] and mf["sections"] != D.headings(docs[did]["body"]):
            bad.append(f"{did}: manifest sections != headings")
    assert not bad, bad


def test_allowed_roles_follow_roles_yaml(docs):
    bad = {did: (sorted(d["meta"]["allowed_roles"]), D.allowed_roles(d["meta"]))
           for did, d in docs.items() if sorted(d["meta"]["allowed_roles"]) != D.allowed_roles(d["meta"])}
    assert not bad, bad


def test_c_doc_1_tickets_internal_and_support_owned(docs):
    kinds = D.team_kind()
    bad = [did for did, d in docs.items() if d["meta"]["doc_type"] == "ticket"
           and (d["meta"]["sensitivity"] != "internal" or kinds[d["meta"]["owner_team"]] != "support")]
    assert not bad, bad


def test_c_doc_2_no_restricted_faq(docs):
    bad = [did for did, d in docs.items() if d["meta"]["doc_type"] == "faq" and d["meta"]["sensitivity"] == "restricted"]
    assert not bad, bad


def test_c_doc_3_cost_reports_are_restricted_finance_policies(docs):
    reports = [did for did, d in docs.items() if re.search(r"(?i)cost report", d["meta"]["title"])]
    assert reports, "no finance cost report in the corpus"
    bad = [did for did in reports if (docs[did]["meta"]["doc_type"], docs[did]["meta"]["owner_team"],
                                      docs[did]["meta"]["sensitivity"]) != ("policy", "tm_finance", "restricted")]
    assert not bad, bad


def test_c_doc_4_finance_docs_have_no_customer_contact_pii(docs):
    bad = []
    for did, d in docs.items():
        if d["meta"]["owner_team"] == "tm_finance":
            for hit in EMAIL_RE.findall(d["body"]) + PHONE_RE.findall(d["body"]):
                if not hit.endswith("larkspur.example") and "@larkspur" not in hit:
                    bad.append(f"{did}: {hit}")
    assert not bad, bad


def test_c_doc_5_at_most_five_docs_visible_to_no_role(docs):
    none = [did for did, d in docs.items() if not D.allowed_roles(d["meta"])]
    assert len(none) <= 5, none
    bad = [did for did in none if docs[did]["meta"]["doc_type"] != "policy" or docs[did]["meta"]["owner_team"] == "tm_finance"]
    assert not bad, f"C-DOC-5: no-role docs must be restricted non-finance policies: {bad}"


def test_c_doc_6_every_ticket_has_cross_team_sibling(docs, manifest):
    team = {did: d["meta"]["owner_team"] for did, d in docs.items() if d["meta"]["doc_type"] == "ticket"}
    bad = [did for did in team if not any(s in team and team[s] != team[did] for s in manifest[did]["siblings"])]
    assert not bad, bad


def test_c_doc_7_and_4_full_verifier():
    """verify_corpus.py implements C-DOC-4/7 vocabularies and the DB link checks; it exits 1 if the DB is down."""
    D.require_db()
    r = D.run_tool("data/docs/tools/verify_corpus.py")
    assert r.returncode == 0, (r.stdout + r.stderr)[-3000:]
    assert "all checks passed" in r.stdout


# --------------------------------------------------------------------------- links to the DB


def _ticket_fields(body: str) -> dict[str, str]:
    return {m.group(1): m.group(2).strip() for m in re.finditer(r"^\| ([A-Za-z ]+) \| (.+?) \|\s*$", body, re.M)}


@pytest.fixture(scope="module")
def su():
    D.require_db()
    conn = D.connect("postgres")
    yield conn
    conn.close()


def test_c_link_1_and_c_doc_8_ticket_docs_match_db(docs, su):
    tickets = {did: d for did, d in docs.items() if d["meta"]["doc_type"] == "ticket"}
    ids = Counter(d["meta"].get("db_ticket_id") for d in tickets.values())
    assert None not in ids, "ticket doc without db_ticket_id"
    assert all(n == 1 for n in ids.values()), [k for k, n in ids.items() if n > 1]
    bad = []
    for did, d in tickets.items():
        tid = d["meta"]["db_ticket_id"]
        row = su.execute(
            "SELECT t.team_id, t.customer_id, t.requester_email, c.company_name, c.team_id, c.contact_email, c.contact_name"
            " FROM tickets t JOIN customers c ON c.customer_id = t.customer_id WHERE t.ticket_id = %s", (tid,)).fetchone()
        if row is None:
            bad.append(f"{did}: {tid} not in tickets")
            continue
        t_team, cust, req_email, company, c_team, c_email, c_name = row
        f = _ticket_fields(d["body"])
        if d["meta"]["owner_team"] != t_team or c_team != t_team:
            bad.append(f"{did}: owner {d['meta']['owner_team']} ticket team {t_team} customer team {c_team}")
        merchant = f.get("Merchant", "")
        if company not in merchant or f"({cust})" not in merchant:
            bad.append(f"{did}: Merchant '{merchant}' != {company} ({cust})")
        allowed_emails = {e for e in (req_email, c_email) if e}
        for email in EMAIL_RE.findall(d["body"]):
            if email not in allowed_emails and "larkspur" not in email:
                bad.append(f"{did}: email {email} is not the ticket's requester/contact")
        if f.get("Ticket") and f["Ticket"] != tid:
            bad.append(f"{did}: Ticket field {f['Ticket']} != {tid}")
    assert not bad, bad


def test_c_link_2_postmortem_docs_match_db(docs, su):
    cfg = D.roles_cfg()
    rule = next(r for r in cfg["documents"]["link_rules"] if r["id"] == "C-LINK-2")
    allowed_shared = {e["postmortem_ref"]: sorted(e["docs"]) for e in rule.get("unique_exceptions", [])}
    pms = {did: d for did, d in docs.items() if d["meta"]["doc_type"] == "postmortem"}
    by_ref: dict[str, list[str]] = {}
    bad = []
    for did, d in pms.items():
        ref = d["meta"].get("postmortem_ref")
        if not ref:
            bad.append(f"{did}: no postmortem_ref")
            continue
        by_ref.setdefault(ref, []).append(did)
        row = su.execute(
            "SELECT i.incident_id, s.name, s.owner_team, (i.started_at AT TIME ZONE 'UTC')::date, i.postmortem_required"
            " FROM incidents i JOIN services s ON s.service_id = i.service_id WHERE i.postmortem_ref = %s", (ref,)).fetchall()
        if len(row) != 1:
            bad.append(f"{did}: {ref} matches {len(row)} incidents")
            continue
        inc, svc, owner, day, required = row[0]
        hdr = re.search(r"\*\*Incident:\*\* (\S+).*?\*\*Service:\*\* ([^·\n]+?)\s*·.*?\*\*Date:\*\* (\d{4}-\d{2}-\d{2})",
                        d["body"])
        if not hdr:
            bad.append(f"{did}: no Incident/Service/Date header")
            continue
        if hdr.group(1) != inc:
            bad.append(f"{did}: incident {hdr.group(1)} != {inc}")
        if re.sub(r"\s*\(.*\)$", "", hdr.group(2).strip()) != svc:  # "mfa-sender (gloss)" names mfa-sender
            bad.append(f"{did}: service {hdr.group(2)} != {svc}")
        if d["meta"]["owner_team"] != owner:
            bad.append(f"{did}: owner {d['meta']['owner_team']} != service owner {owner}")
        if hdr.group(3) != day.isoformat():
            bad.append(f"{did}: date {hdr.group(3)} != {day}")
        if not required:
            bad.append(f"{did}: incident {inc} has postmortem_required false")
    for ref, dids in by_ref.items():
        if len(dids) > 1 and allowed_shared.get(ref) != sorted(dids):
            bad.append(f"{ref} shared by {dids} without a declared exception")
    assert not bad, bad
