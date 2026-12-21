"""Validate data/docs/golden_docs.jsonl (T-005) against the corpus, roles.yaml and APR-001.

Independent of build_golden.py: it re-reads the JSONL, the rendered corpus files and roles.yaml,
and re-implements per-persona visibility from the roles.yaml rules (it does not use the generator's
evaluator in corpus_lib.py or the allowed_roles front-matter field).

Checks (each failure is printed; exit code 1 if any check fails):
  S  schema: required keys in order, types, unique ids, enums, persona exists and matches the role,
     every item has a persona (support items without one are invalid, no default fallback)
  C  counts: 120 items, 40 per role, 18 unanswerable, difficulty 48/48/24 overall and 16/16/8 per role
  V  visibility: every expected doc is visible to the item's persona; every HIDDEN target of a refusal
     is NOT visible to the persona; refusals have no expected docs or sections
  E  sections: every expected section exists in its doc and its doc is in expected_doc_ids; every
     expected doc has at least one expected section
  A  acceptable_doc_ids (optional key, after expected_sections; review data-T-005-r1 R2): only on
     answerable items, non-empty list of existing docs, each visible to the persona, not already in
     expected_doc_ids and not a HIDDEN target of the item
  R  refusals (R1, R3): every refusal notes "Hidden target is <docs>"; a refusal's reference answer is
     the neutral sentence unless the item is tagged partial_answer, which then needs >=1 PARTIAL
     marker whose doc is visible to the persona and whose text is verbatim in the named section
  Q  quotes: every expected section has >=1 QUOTE in notes; every QUOTE/HIDDEN text appears verbatim
     in the named section (whitespace runs collapsed to one space, nothing else changed); every QUOTE
     refers to an expected section
  D  divergence: >=15 refusal items whose group has the identical question answered by another role;
     persona-divergent refusals are reported separately
  H  hazards: item hazard tags are valid and backed by the corpus manifest of the item's target docs;
     every hazard appears for every role; every doc type is targeted by some item
  P  paraphrase_only items: the question contains no manifest doc term (phrase) of the target doc and
     no distinctive stem of one (5-char prefix of words >= 5 letters, generic words excluded)
  L  leak of answer text into the question: no 8-word sequence shared by question and any quote
  U  unsafe topics flagged by review data-T-003-r2 do not appear in questions

Usage: python3 data/docs/tools/validate_golden.py [--golden PATH] [--json OUT]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import yaml

REPO = Path(__file__).resolve().parents[3]
CORPUS = REPO / "data" / "docs" / "corpus"
MANIFEST = REPO / "data" / "docs" / "corpus_manifest.jsonl"
ROLES = REPO / "data" / "common" / "roles.yaml"
GOLDEN = REPO / "data" / "docs" / "golden_docs.jsonl"

KEYS = ["id", "question", "role", "persona", "expected_doc_ids", "expected_sections",
        "reference_answer", "answerable", "difficulty", "tags", "notes"]
OPTIONAL_KEY, OPTIONAL_AFTER = "acceptable_doc_ids", "expected_sections"
KEYS_WITH_OPTIONAL = KEYS[:KEYS.index(OPTIONAL_AFTER) + 1] + [OPTIONAL_KEY] + KEYS[KEYS.index(OPTIONAL_AFTER) + 1:]
NEUTRAL_REFUSAL = "I can't find this in the documents available to you."
HAZARDS = {"near_duplicate_version", "exact_code_or_id", "paraphrase_only", "whole_table", "split_fact"}
DIFFS = ("easy", "medium", "hard")
TARGET_TOTAL, TARGET_PER_ROLE, TARGET_UNANSWERABLE = 120, 40, 18
TARGET_DIFF = {"easy": 48, "medium": 48, "hard": 24}
TARGET_DIFF_ROLE = {"easy": 16, "medium": 16, "hard": 8}
MIN_ROLE_DIVERGENT = 15
LEAK_NGRAM = 8
GENERIC_STEMS = {"busin", "buyer", "after", "numbe", "reque", "stand", "perio", "polic", "outsi", "payme", "messa"}
UNSAFE = [  # review data-T-003-r2 / README "avoid in golden items"
    (r"auth-check-failed|takeover desk", "R2-2 desk for auth-check-failed tickets"),
    (r"secondary sms provider|second (sms|text) provider", "R2-1 when the secondary SMS provider was added"),
    (r"INC-0638.*(downgrad|criteria)", "R2-4 INC-0638 downgrade criteria"),
    (r"INC-0825.*(how long|duration)", "R2-5 INC-0825 duration"),
    (r"INC-0481.*(how long|duration)", "INC-0481 duration (DB only)"),
    (r"INC-0824.*(start|when did)", "INC-0824 start (DB only)"),
    (r"INC-0525.*status page", "R2-3 status page target in PM-015"),
    (r"SRX-3008.*(ack|acknowledg)", "PM-007 ack time"),
]
MARK = re.compile(r"(QUOTE|HIDDEN|PARTIAL)\[([A-Z]+-\d{3}) § (.+?)\] «(.+?)»")


def norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def load_doc(path: Path) -> tuple[dict[str, Any], dict[str, str]]:
    raw = path.read_text(encoding="utf-8")
    parts = raw.split("---\n", 2)
    meta = yaml.safe_load(parts[1])
    sections: dict[str, list[str]] = {}
    current: str | None = None
    for line in parts[2].splitlines():
        m = re.match(r"^(#{1,6})\s+(.*\S)\s*$", line)
        if m:
            current = m.group(2)
            sections.setdefault(current, [])
        elif current is not None:
            sections[current].append(line)
    return meta, {k: norm("\n".join(v)) for k, v in sections.items()}


class Visibility:
    """Per-persona visibility from roles.yaml `documents.rules` (independent implementation)."""

    def __init__(self, roles: dict[str, Any]) -> None:
        self.kind = {t["team_id"]: t["kind"] for t in roles["teams"]}
        self.personas = {p["persona_id"]: p for p in roles["personas"]}
        self.rules = roles["documents"]["rules"]

    def _hit(self, rule: dict[str, Any], doc: dict[str, Any], persona: dict[str, Any]) -> bool:
        for key, want in rule.items():
            if key in ("id", "why"):
                continue
            want_list = want if isinstance(want, list) else [want]
            if key == "same_team":
                if (doc["owner_team"] == persona["team_id"]) != bool(want):
                    return False
            elif key == "owner_team_kind":
                if self.kind[doc["owner_team"]] not in want_list:
                    return False
            elif doc.get(key) not in want_list:
                return False
        return True

    def visible(self, persona_id: str, doc: dict[str, Any]) -> bool:
        p = self.personas[persona_id]
        grants = list(self.rules["all_roles"].get("grants", [])) + list(self.rules[p["role"]].get("grants", []))
        forbidden = self.rules[p["role"]].get("forbidden", [])
        return any(self._hit(g, doc, p) for g in grants) and not any(self._hit(f, doc, p) for f in forbidden)


def words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9][a-z0-9\-_.%/]*", text.lower())


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--golden", type=Path, default=GOLDEN)
    ap.add_argument("--json", type=Path, default=None, help="write stats as JSON")
    args = ap.parse_args()

    roles = yaml.safe_load(ROLES.read_text(encoding="utf-8"))
    vis = Visibility(roles)
    docs: dict[str, tuple[dict[str, Any], dict[str, str]]] = {p.stem: load_doc(p) for p in sorted(CORPUS.glob("*.md"))}
    manifest = {json.loads(l)["doc_id"]: json.loads(l) for l in MANIFEST.read_text(encoding="utf-8").splitlines() if l.strip()}
    items = [json.loads(l) for l in args.golden.read_text(encoding="utf-8").splitlines() if l.strip()]

    errors: list[str] = []
    checks: dict[str, int] = Counter()

    def fail(code: str, iid: str, msg: str) -> None:
        errors.append(f"[{code}] {iid}: {msg}")

    # ---- S: schema ----------------------------------------------------------------------------
    seen: set[str] = set()
    for it in items:
        iid = it.get("id", "?")
        checks["S"] += 1
        if list(it.keys()) not in (KEYS, KEYS_WITH_OPTIONAL):
            fail("S", iid, f"keys {list(it.keys())} != {KEYS} (optional {OPTIONAL_KEY} after {OPTIONAL_AFTER})")
            continue
        if not re.fullmatch(r"GD-\d{3}", iid) or iid in seen:
            fail("S", iid, "id malformed or duplicate")
        seen.add(iid)
        if it["role"] not in roles["roles"]:
            fail("S", iid, f"unknown role {it['role']}")
        p = vis.personas.get(it["persona"]) if isinstance(it["persona"], str) else None
        if p is None:
            fail("S", iid, f"missing or unknown persona {it['persona']!r}")
        elif p["role"] != it["role"]:
            fail("S", iid, f"persona {it['persona']} has role {p['role']}, item role {it['role']}")
        if it["difficulty"] not in DIFFS:
            fail("S", iid, f"difficulty {it['difficulty']}")
        if not isinstance(it["answerable"], bool):
            fail("S", iid, "answerable not bool")
        for k in ("question", "reference_answer", "notes"):
            if not isinstance(it[k], str) or not it[k].strip():
                fail("S", iid, f"{k} empty")
        if not isinstance(it["tags"], list) or not isinstance(it["expected_doc_ids"], list):
            fail("S", iid, "tags/expected_doc_ids not lists")
        for s in it["expected_sections"]:
            if not (isinstance(s, dict) and set(s) == {"doc_id", "section"}):
                fail("S", iid, f"bad expected_section {s}")

    # ---- C: counts ----------------------------------------------------------------------------
    by_role = Counter(it["role"] for it in items)
    unans = sum(1 for it in items if not it["answerable"])
    diff = Counter(it["difficulty"] for it in items)
    diff_role = {r: Counter(it["difficulty"] for it in items if it["role"] == r) for r in roles["roles"]}
    unans_role = Counter(it["role"] for it in items if not it["answerable"])
    if len(items) != TARGET_TOTAL:
        fail("C", "-", f"{len(items)} items != {TARGET_TOTAL}")
    for r in roles["roles"]:
        if by_role[r] != TARGET_PER_ROLE:
            fail("C", "-", f"role {r}: {by_role[r]} != {TARGET_PER_ROLE}")
        for d, n in TARGET_DIFF_ROLE.items():
            if diff_role[r][d] != n:
                fail("C", "-", f"role {r} {d}: {diff_role[r][d]} != {n}")
    if unans != TARGET_UNANSWERABLE:
        fail("C", "-", f"unanswerable {unans} != {TARGET_UNANSWERABLE}")
    for d, n in TARGET_DIFF.items():
        if diff[d] != n:
            fail("C", "-", f"difficulty {d}: {diff[d]} != {n}")
    checks["C"] = 1

    # ---- V, E, Q ------------------------------------------------------------------------------
    n_quotes = n_hidden = 0
    for it in items:
        iid, pid = it["id"], it["persona"]
        if pid not in vis.personas:
            continue  # already reported by S; visibility is undefined without a persona
        marks = MARK.findall(it["notes"])
        quotes = [(d, s, t) for kind, d, s, t in marks if kind == "QUOTE"]
        hidden = [(d, s, t) for kind, d, s, t in marks if kind == "HIDDEN"]
        partial = [(d, s, t) for kind, d, s, t in marks if kind == "PARTIAL"]
        # ---- A: acceptable_doc_ids ----
        if OPTIONAL_KEY in it:
            acc = it[OPTIONAL_KEY]
            checks["A"] += 1
            if not it["answerable"]:
                fail("A", iid, "acceptable_doc_ids on a refusal item")
            if not isinstance(acc, list) or not acc or not all(isinstance(d, str) for d in acc):
                fail("A", iid, "acceptable_doc_ids must be a non-empty list of doc ids")
                acc = []
            for d in acc:
                checks["A"] += 1
                if d not in docs:
                    fail("A", iid, f"acceptable doc {d} does not exist")
                    continue
                if not vis.visible(pid, docs[d][0]):
                    fail("A", iid, f"acceptable doc {d} NOT visible to persona {pid}")
                if d in it["expected_doc_ids"]:
                    fail("A", iid, f"acceptable doc {d} duplicates an expected doc")
                if any(hd == d for hd, _, _ in hidden):
                    fail("A", iid, f"acceptable doc {d} is a HIDDEN target")
        # ---- R: refusal wording and partial answers ----
        if not it["answerable"]:
            checks["R"] += 1
            if "Hidden target is " not in it["notes"]:
                fail("R", iid, "refusal notes do not name the hidden target")
            if "partial_answer" in it["tags"]:
                if not partial:
                    fail("R", iid, "partial_answer item has no PARTIAL marker")
                if it["reference_answer"] == NEUTRAL_REFUSAL:
                    fail("R", iid, "partial_answer item uses the neutral refusal as reference")
            else:
                if partial:
                    fail("R", iid, "PARTIAL marker on an item not tagged partial_answer")
                if it["reference_answer"] != NEUTRAL_REFUSAL:
                    fail("R", iid, f"refusal reference must be exactly {NEUTRAL_REFUSAL!r}")
        elif partial:
            fail("R", iid, "PARTIAL marker on an answerable item")
        for d, s, _ in partial:
            checks["R"] += 1
            if d in docs and not vis.visible(pid, docs[d][0]):
                fail("R", iid, f"PARTIAL doc {d} NOT visible to persona {pid}")
        exp = {(s["doc_id"], s["section"]) for s in it["expected_sections"]}
        if it["answerable"]:
            if not it["expected_doc_ids"] or not exp:
                fail("V", iid, "answerable item without expected docs/sections")
            if hidden:
                fail("V", iid, "answerable item has HIDDEN marker")
            for d in it["expected_doc_ids"]:
                checks["V"] += 1
                if d not in docs:
                    fail("E", iid, f"doc {d} does not exist")
                    continue
                if not vis.visible(pid, docs[d][0]):
                    fail("V", iid, f"expected doc {d} NOT visible to persona {pid}")
                if not any(sd == d for sd, _ in exp):
                    fail("E", iid, f"expected doc {d} has no expected section")
            for d, s in exp:
                checks["E"] += 1
                if d not in it["expected_doc_ids"]:
                    fail("E", iid, f"section doc {d} not in expected_doc_ids")
                if d not in docs or s not in docs[d][1]:
                    fail("E", iid, f"section '{s}' not found in {d}")
                if not any((qd, qs) == (d, s) for qd, qs, _ in quotes):
                    fail("Q", iid, f"no QUOTE for expected section {d} § {s}")
            for d, s, t in quotes:
                if (d, s) not in exp:
                    fail("Q", iid, f"QUOTE refers to non-expected section {d} § {s}")
        else:
            if it["expected_doc_ids"] or it["expected_sections"]:
                fail("V", iid, "refusal item must have empty expected_doc_ids and expected_sections")
            if not hidden:
                fail("V", iid, "refusal item names no HIDDEN target in notes")
            if quotes:
                fail("V", iid, "refusal item has QUOTE marker")
            for d, s, _ in hidden:
                checks["V"] += 1
                if d not in docs:
                    fail("V", iid, f"hidden doc {d} does not exist")
                elif vis.visible(pid, docs[d][0]):
                    fail("V", iid, f"hidden target {d} IS visible to persona {pid}; item should be answerable")
        for d, s, t in quotes + hidden + partial:
            checks["Q"] += 1
            if d not in docs or s not in docs[d][1]:
                fail("Q", iid, f"quoted section {d} § {s} not found")
            elif norm(t) not in docs[d][1][s]:
                fail("Q", iid, f"quote not verbatim in {d} § {s}: «{t[:70]}...»")
        n_quotes += len(quotes)
        n_hidden += len(hidden)

    # ---- D: divergence ------------------------------------------------------------------------
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for it in items:
        for t in it["tags"]:
            if t.startswith("group:"):
                groups[t[6:]].append(it)
    role_div, persona_div = [], []
    for g, members in sorted(groups.items()):
        if len({m["question"] for m in members}) != 1:
            fail("D", g, "group members do not share an identical question")
        ans = [m for m in members if m["answerable"]]
        if not ans:
            fail("D", g, "group has no answerable item")
        for m in members:
            if m["answerable"]:
                continue
            if any(a["role"] != m["role"] for a in ans):
                role_div.append(m["id"])
            elif any(a["persona"] != m["persona"] for a in ans):
                persona_div.append(m["id"])
            else:
                fail("D", m["id"], "refusal in group without a diverging answerable item")
    if len(role_div) < MIN_ROLE_DIVERGENT:
        fail("D", "-", f"role-divergent refusals {len(role_div)} < {MIN_ROLE_DIVERGENT}")
    checks["D"] = len(groups)

    # ---- H: hazards and doc types ---------------------------------------------------------------
    hazard_role: dict[str, Counter] = {r: Counter() for r in roles["roles"]}
    type_count: Counter = Counter()
    type_role: dict[str, Counter] = {r: Counter() for r in roles["roles"]}
    for it in items:
        hz = [t for t in it["tags"] if t in HAZARDS]
        targets = it["expected_doc_ids"] or [d for k, d, _, _ in MARK.findall(it["notes"]) if k == "HIDDEN"]
        backed = set().union(*(set(manifest[d]["hazards"]) for d in targets if d in manifest)) if targets else set()
        for h in hz:
            checks["H"] += 1
            if h not in backed:
                fail("H", it["id"], f"hazard {h} not tagged on any target doc {targets}")
            hazard_role[it["role"]][h] += 1
        for d in set(targets):
            if d in docs:
                type_count[docs[d][0]["doc_type"]] += 1
                type_role[it["role"]][docs[d][0]["doc_type"]] += 1
    for r, c in hazard_role.items():
        for h in HAZARDS:
            if c[h] == 0:
                fail("H", "-", f"role {r} has no {h} item")
    for t in ("policy", "runbook", "ticket", "postmortem", "faq"):
        if type_count[t] == 0:
            fail("H", "-", f"no item targets doc type {t}")

    # ---- P: paraphrase leakage ------------------------------------------------------------------
    para_items = 0
    for it in items:
        if "paraphrase_only" not in it["tags"]:
            continue
        para_items += 1
        q = it["question"].lower()
        targets = it["expected_doc_ids"] or [d for k, d, _, _ in MARK.findall(it["notes"]) if k == "HIDDEN"]
        for d in targets:
            note = manifest.get(d, {}).get("hazard_notes", {}).get("paraphrase_only")
            if not note:
                continue
            for term in note["doc_terms"]:
                if term.lower() in q:
                    fail("P", it["id"], f"question contains doc term '{term}' of {d}")
                for w in re.findall(r"[a-z]{5,}", term.lower()):
                    stem = w[:5]
                    if stem not in GENERIC_STEMS and re.search(r"\b" + stem, q):
                        fail("P", it["id"], f"question shares stem '{stem}' with doc term '{term}' of {d}")
            checks["P"] += 1

    # ---- L: answer text leaking into the question ------------------------------------------------
    for it in items:
        qw = words(it["question"])
        qgrams = {tuple(qw[i:i + LEAK_NGRAM]) for i in range(len(qw) - LEAK_NGRAM + 1)}
        for _, d, s, t in MARK.findall(it["notes"]):
            tw = words(t)
            for i in range(len(tw) - LEAK_NGRAM + 1):
                if tuple(tw[i:i + LEAK_NGRAM]) in qgrams:
                    fail("L", it["id"], f"question shares {LEAK_NGRAM} words with quote from {d}: {' '.join(tw[i:i + LEAK_NGRAM])}")
                    break
        checks["L"] += 1

    # ---- U: unsafe topics -----------------------------------------------------------------------
    for it in items:
        for pat, why in UNSAFE:
            if re.search(pat, it["question"], re.I):
                fail("U", it["id"], f"question touches unsafe topic: {why}")
        checks["U"] += 1

    # ---- report ---------------------------------------------------------------------------------
    persona_count = Counter(str(it["persona"]) for it in items)
    stats = {
        "items": len(items),
        "per_role": dict(by_role),
        "unanswerable": unans,
        "unanswerable_per_role": dict(unans_role),
        "difficulty": dict(diff),
        "difficulty_per_role": {r: dict(c) for r, c in diff_role.items()},
        "role_divergent_refusals": len(role_div),
        "persona_divergent_refusals": len(persona_div),
        "groups": len(groups),
        "hazards_per_role": {r: dict(c) for r, c in hazard_role.items()},
        "items_with_no_hazard": sum(1 for it in items if not any(t in HAZARDS for t in it["tags"])),
        "target_doc_types": dict(type_count),
        "target_doc_types_per_role": {r: dict(c) for r, c in type_role.items()},
        "personas": dict(sorted(persona_count.items())),
        "distinct_target_docs": len({d for it in items for d in (it["expected_doc_ids"] or [x for k, x, _, _ in MARK.findall(it["notes"]) if k == "HIDDEN"])}),
        "quotes_checked": n_quotes,
        "hidden_quotes_checked": n_hidden,
        "items_with_acceptable_doc_ids": sum(1 for it in items if OPTIONAL_KEY in it),
        "acceptable_doc_ids_total": sum(len(it.get(OPTIONAL_KEY) or []) for it in items),
        "partial_answer_items": sum(1 for it in items if "partial_answer" in it["tags"]),
        "paraphrase_items_checked": para_items,
        "check_counts": dict(checks),
        "errors": len(errors),
    }
    for e in errors:
        print("FAIL", e)
    print(json.dumps(stats, indent=1))
    if args.json:
        args.json.write_text(json.dumps(stats, indent=1) + "\n", encoding="utf-8")
    print("RESULT:", "PASS" if not errors else f"FAIL ({len(errors)} errors)")
    return 0 if not errors else 1


if __name__ == "__main__":
    sys.exit(main())
