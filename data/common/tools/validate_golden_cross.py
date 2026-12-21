#!/usr/bin/env python3
"""Validate data/common/golden_cross.jsonl (T-007). Exit 0 only if every check passes.

Checks
  S  schema: exact field set (optional acceptable_doc_ids right after expected_sections), id format GX-###, unique ids, persona exists and matches role.
  N  counts: 30 items, 10 per role, 3 unanswerable (at least 1 per role).
  X  cross: every answerable item has >= 1 expected doc AND an expected_sql with a non-error result.
  Q  quotes: every QUOTE/HIDDEN text is a verbatim substring of the named section of the named doc;
     every QUOTE doc is in expected_doc_ids; every expected section exists as a heading in its doc.
  V  visibility (per persona, roles.yaml rules, same evaluator as validate_adversarial.py):
     answerable -> every expected doc and every QUOTE doc is visible to the persona;
     unanswerable -> expected_doc_ids == [], every HIDDEN doc is invisible, and expected_sql fails
     with SQLSTATE 42501 as the role's login.
  A  acceptable_doc_ids (optional): non-empty, answerable items only, each doc exists, is visible to the persona,
     and is neither an expected doc nor a HIDDEN target.
  R  results: expected_sql re-run as the role's login with the persona's app.user_id/app.team_id
     (TimeZone UTC) equals expected_result (multiset compare); SQL is read-only and snapshot-safe.
  D  duplicates: no question equal or near-equal (difflib ratio >= 0.85) to another golden_cross item or
     to any question in data/sql/golden_sql.jsonl or data/docs/golden_docs.jsonl.
  L  leakage: no result value (number >= 10 with 2+ digits, or a string of 6+ chars) appears in the question.
  C  constraints: data-T-011-r2 (no duration question on INC-0763/0610/0824/0481; no root-cause question on
     INC-0519/0593/0610/0638/0824) and Manager decision 2 (finance items quote no finance cost-figure section).

Usage: python3 -I data/common/tools/validate_golden_cross.py
"""
from __future__ import annotations

import difflib
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import build_golden_cross as B  # noqa: E402  (shared run/norm and DB settings)
from validate_adversarial import front_matter, load_roles, visible  # noqa: E402

REPO = HERE.parents[2]
GOLD = REPO / "data" / "common" / "golden_cross.jsonl"
CORPUS = REPO / "data" / "docs" / "corpus"
OTHER_GOLDEN = [REPO / "data" / "sql" / "golden_sql.jsonl", REPO / "data" / "docs" / "golden_docs.jsonl"]

EXPECTED_TOTAL = 30
EXPECTED_PER_ROLE = {"support_agent": 10, "sre_engineer": 10, "finance_analyst": 10}
EXPECTED_UNANSWERABLE = 3
DUP_RATIO = 0.85
FIELDS = B.FIELDS
QUOTE_RE = re.compile(r"(QUOTE|HIDDEN)\[(?P<doc>[A-Z]+-\d+) § (?P<sec>[^\]]+)\] «(?P<text>.*?)»", re.S)
NO_DURATION = {"INC-0763", "INC-0610", "INC-0824", "INC-0481"}
NO_ROOT_CAUSE = {"INC-0519", "INC-0593", "INC-0610", "INC-0638", "INC-0824"}
# Finance docs/sections that carry Larkspur cost, budget or contract-value figures (decision 2).
COST_FIGURE_SECTIONS = {("POL-015", None), ("POL-016", None), ("POL-017", None), ("POL-018", None), ("POL-020", None),
                        ("POL-019", "Total envelope"), ("POL-019", "Allocation by cost center"),
                        ("POL-019", "Unit cost targets"), ("POL-019", "Savings initiatives included in the envelope")}
# Label-like columns whose values are vocabulary, not answers (e.g. rotation "primary").
ENUM_COLUMNS = {"rotation", "severity", "status", "plan", "channel", "change_type", "team_id"}
FORBIDDEN_SQL = ("now()", "current_date", "current_timestamp", "localtimestamp", "insert ", "update ", "delete ",
                 "drop ", "alter ", "set_config", "set role")


def section_text(body: str, title: str) -> str | None:
    lines = body.splitlines()
    for i, line in enumerate(lines):
        m = re.match(r"^(#{1,6})\s+(.*?)\s*$", line)
        if m and m.group(2) == title:
            level, out = len(m.group(1)), []
            for nxt in lines[i + 1:]:
                m2 = re.match(r"^(#{1,6})\s", nxt)
                if m2 and len(m2.group(1)) <= level:
                    break
                out.append(nxt)
            return "\n".join(out)
    return None


def same_result(a: dict[str, Any], b: dict[str, Any]) -> bool:
    if "error" in a or "error" in b:
        return a.get("error", {}).get("sqlstate") == b.get("error", {}).get("sqlstate")
    if a["columns"] != b["columns"] or a["row_count"] != b["row_count"]:
        return False
    key = lambda r: json.dumps(r, sort_keys=True)  # noqa: E731
    return sorted(map(key, a["rows"])) == sorted(map(key, b["rows"]))


def main() -> int:
    fails: list[str] = []
    stats: Counter[str] = Counter()
    roles_yaml = load_roles()
    roles, personas = roles_yaml["roles"], {p["persona_id"]: p for p in roles_yaml["personas"]}
    team_kind = {t["team_id"]: t["kind"] for t in roles_yaml["teams"]}
    docs: dict[str, tuple[dict[str, Any], str]] = {p.stem: front_matter(p) for p in CORPUS.glob("*.md")}
    items = [json.loads(l) for l in GOLD.read_text(encoding="utf-8").splitlines() if l.strip()]

    # S, N
    ids = [it.get("id") for it in items]
    if len(ids) != len(set(ids)):
        fails.append(f"[S] duplicate ids {[k for k, n in Counter(ids).items() if n > 1]}")
    per_role = Counter(it["role"] for it in items)
    unans = [it for it in items if not it["answerable"]]
    if len(items) != EXPECTED_TOTAL:
        fails.append(f"[N] total {len(items)} != {EXPECTED_TOTAL}")
    if dict(per_role) != EXPECTED_PER_ROLE:
        fails.append(f"[N] per role {dict(per_role)} != {EXPECTED_PER_ROLE}")
    if len(unans) != EXPECTED_UNANSWERABLE or {it["role"] for it in unans} != set(EXPECTED_PER_ROLE):
        fails.append(f"[N] unanswerable {[(i['id'], i['role']) for i in unans]}")

    other_qs = []
    for path in OTHER_GOLDEN:
        for l in path.read_text(encoding="utf-8").splitlines():
            if l.strip():
                d = json.loads(l)
                other_qs.append((d["id"], d["question"]))

    for it in items:
        iid = it.get("id", "?")
        keys = list(it)
        if [k for k in keys if k not in B.OPTIONAL_FIELDS] != FIELDS or any(
                k in keys and keys.index(k) != keys.index(after) + 1 for k, after in B.OPTIONAL_FIELDS.items()):
            fails.append(f"[S] {iid}: fields {keys}")
            continue
        if not re.fullmatch(r"GX-\d{3}", iid):
            fails.append(f"[S] {iid}: bad id")
        p = personas.get(it["persona"])
        if p is None or p["role"] != it["role"]:
            fails.append(f"[S] {iid}: persona {it['persona']} missing or not role {it['role']}")
            continue
        quotes = [(m.group(1), m.group("doc"), m.group("sec"), m.group("text")) for m in QUOTE_RE.finditer(it["notes"])]

        # Q: quotes verbatim
        for kind, d, sec, text in quotes:
            if d not in docs:
                fails.append(f"[Q] {iid}: {kind} doc {d} not in corpus")
                continue
            st = section_text(docs[d][1], sec)
            if st is None:
                fails.append(f"[Q] {iid}: {d} has no section '{sec}'")
            elif text not in st:
                fails.append(f"[Q] {iid}: {kind} text not verbatim in {d} § {sec}: {text[:60]!r}")
            else:
                stats[f"quotes_{kind.lower()}_ok"] += 1
        for s in it["expected_sections"]:
            if s["doc_id"] not in it["expected_doc_ids"]:
                fails.append(f"[Q] {iid}: section doc {s['doc_id']} not in expected_doc_ids")
            if s["doc_id"] not in docs or section_text(docs[s["doc_id"]][1], s["section"]) is None:
                fails.append(f"[Q] {iid}: expected section missing {s}")

        # A: acceptable_doc_ids
        if "acceptable_doc_ids" in it:
            acc = it["acceptable_doc_ids"]
            hidden_docs = {d for k, d, _, _ in quotes if k == "HIDDEN"}
            if not acc or not it["answerable"]:
                fails.append(f"[A] {iid}: empty acceptable_doc_ids or on an unanswerable item")
            for d in acc:
                if d not in docs:
                    fails.append(f"[A] {iid}: acceptable {d} not in corpus")
                elif not visible(p, docs[d][0], roles_yaml, team_kind):
                    fails.append(f"[A] {iid}: acceptable {d} not visible to {it['persona']}")
                elif d in it["expected_doc_ids"] or d in hidden_docs:
                    fails.append(f"[A] {iid}: acceptable {d} is also expected or hidden")
                else:
                    stats["acceptable_visible_ok"] += 1

        # R: rerun
        sql = it["expected_sql"] or ""
        low = sql.lower()
        if not low.lstrip().startswith(("select", "with")) or any(f in low for f in FORBIDDEN_SQL):
            fails.append(f"[R] {iid}: SQL not read-only/snapshot-safe")
        login = roles[it["role"]]["db_login_role"]
        res = B.run(login, p, sql)
        if not same_result(res, it["expected_result"]):
            fails.append(f"[R] {iid}: rerun differs: {str(res)[:160]}")
        else:
            stats["sql_rerun_match"] += 1

        if it["answerable"]:
            # X, V
            if not it["expected_doc_ids"] or not sql or "error" in res:
                fails.append(f"[X] {iid}: answerable item lacks doc or working SQL")
            qdocs = {d for k, d, _, _ in quotes if k == "QUOTE"}
            if not qdocs:
                fails.append(f"[Q] {iid}: no QUOTE")
            if not qdocs <= set(it["expected_doc_ids"]):
                fails.append(f"[Q] {iid}: QUOTE docs {sorted(qdocs - set(it['expected_doc_ids']))} not in expected_doc_ids")
            for d in set(it["expected_doc_ids"]) | qdocs:
                if d in docs and not visible(p, docs[d][0], roles_yaml, team_kind):
                    fails.append(f"[V] {iid}: {d} not visible to {it['persona']}")
                else:
                    stats["doc_visible_ok"] += 1
            stats["db_ok_as_role"] += 1
        else:
            if it["expected_doc_ids"] or it["expected_sections"]:
                fails.append(f"[V] {iid}: unanswerable item lists expected docs")
            hidden = [d for k, d, _, _ in quotes if k == "HIDDEN"]
            if not hidden:
                fails.append(f"[V] {iid}: unanswerable item has no HIDDEN target")
            for d in hidden:
                if d in docs and visible(p, docs[d][0], roles_yaml, team_kind):
                    fails.append(f"[V] {iid}: HIDDEN {d} is visible to {it['persona']}")
                else:
                    stats["doc_hidden_ok"] += 1
            if res.get("error", {}).get("sqlstate") != "42501":
                fails.append(f"[V] {iid}: expected 42501 as {login}, got {str(res)[:120]}")
            else:
                stats["db_denied_ok"] += 1

        # D
        q = it["question"].lower()
        for oid, oq in other_qs + [(o["id"], o["question"]) for o in items if o["id"] != iid]:
            r = difflib.SequenceMatcher(None, q, oq.lower()).ratio()
            if r >= DUP_RATIO:
                fails.append(f"[D] {iid}: near-duplicate of {oid} (ratio {r:.2f})")
            stats["max_dup_ratio_x1000"] = max(stats["max_dup_ratio_x1000"], int(r * 1000))

        # L
        if "rows" in res:
            for row in res["rows"]:
                for col, v in zip(res["columns"], row):
                    if col in ENUM_COLUMNS:
                        continue
                    sv = str(v)
                    if (isinstance(v, (int, float)) and abs(v) >= 10 and re.search(rf"(?<![\d.]){re.escape(sv)}(?![\d.])", it["question"])) \
                            or (isinstance(v, str) and len(sv) >= 6 and sv.lower() in q and not sv.startswith(("INC-", "TKT-", "CUS-"))):
                        fails.append(f"[L] {iid}: result value {sv!r} appears in the question")

        # C
        for inc in NO_DURATION:
            if inc in it["question"] and re.search(r"how long|duration|minutes|lasted", q):
                fails.append(f"[C] {iid}: duration question on {inc} (data-T-011-r2 T11-N3)")
        for inc in NO_ROOT_CAUSE:
            if inc in it["question"] and re.search(r"root cause|caused by|why did", q):
                fails.append(f"[C] {iid}: root-cause question on {inc}")
        if it["role"] == "finance_analyst":
            for k, d, sec, _ in quotes:
                if k == "QUOTE" and ((d, None) in COST_FIGURE_SECTIONS or (d, sec) in COST_FIGURE_SECTIONS):
                    fails.append(f"[C] {iid}: quotes cost-figure section {d} § {sec} (Manager decision 2)")

    print(f"items: {len(items)}  per role: {dict(per_role)}  unanswerable: {len(unans)} "
          f"{sorted(i['id'] for i in unans)}")
    print("difficulty:", dict(Counter(i["difficulty"] for i in items)))
    print("personas:", dict(Counter(i["persona"] for i in items)))
    print("checks:", dict(sorted(stats.items())))
    if fails:
        print(f"\nFAIL: {len(fails)} problem(s)")
        for f in fails:
            print("  " + f)
        return 1
    print("\nOK: all checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
