"""Verify the OpsAtlas document corpus (T-003) against APR-001 and roles.yaml.

Usage:  python3 data/docs/tools/verify_corpus.py [--json data/docs/corpus_stats.json]

Reads ONLY the rendered files in data/docs/corpus/ plus corpus_manifest.jsonl and roles.yaml.
The allowed_roles evaluator here is a second, independent implementation of the roles.yaml
rules (it does not import the one used by the generator), so a bug in one shows up as a mismatch.
Exit code 1 if any check fails.
"""
from __future__ import annotations

import argparse
import itertools
import json
import re
import statistics
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import yaml

REPO = Path(__file__).resolve().parents[3]
CORPUS = REPO / "data" / "docs" / "corpus"
MANIFEST = REPO / "data" / "docs" / "corpus_manifest.jsonl"
ROLES = REPO / "data" / "common" / "roles.yaml"

EXPECTED_TYPES = {"policy": 25, "runbook": 40, "ticket": 50, "postmortem": 20, "faq": 15}
EXPECTED_SENS_SHARE = {"public": 0.30, "internal": 0.45, "restricted": 0.25}
SENS_TOLERANCE_DOCS = 2
HAZARDS = ["near_duplicate_version", "exact_code_or_id", "paraphrase_only", "whole_table", "split_fact"]
MIN_PER_HAZARD = 10
# 5-gram Jaccard that separates deliberate near-duplicates (above) from all other pairs (below).
# Observed at build time: pairs 0.26-0.74, every other pair <= 0.05.
SIM_SPLIT = 0.20
REQUIRED_KEYS = ["doc_id", "title", "doc_type", "owner_team", "allowed_roles", "sensitivity", "version", "updated_at", "hazards"]
TOKEN_BUCKETS = [(0, 200), (200, 400), (400, 600), (600, 800), (800, 1000), (1000, 10**9)]

failures: list[str] = []


def check(cond: bool, msg: str) -> None:
    if not cond:
        failures.append(msg)


def parse(path: Path) -> tuple[dict[str, Any], str]:
    text = path.read_text(encoding="utf-8")
    assert text.startswith("---\n"), path
    end = text.index("\n---\n", 4)
    return yaml.safe_load(text[4:end]), text[end + 5 :]


# ----------------------------------------------------------------- independent rule evaluator
def visible(role: str, fm: dict[str, Any], roles: dict[str, Any], kinds: dict[str, str]) -> bool:
    attrs = {
        "doc_type": fm["doc_type"],
        "sensitivity": fm["sensitivity"],
        "owner_team": fm["owner_team"],
        "owner_team_kind": kinds[fm["owner_team"]],
        "same_team": True,  # allowed_roles lists the owning team's agents for tickets (roles.yaml)
    }

    def hit(rule: dict[str, Any]) -> bool:
        conds = {k: v for k, v in rule.items() if k not in {"id", "why"}}
        return all(attrs[k] in (v if isinstance(v, list) else [v]) for k, v in conds.items())

    rules = roles["documents"]["rules"]
    grants = rules["all_roles"]["grants"] + rules[role].get("grants", [])
    return any(map(hit, grants)) and not any(map(hit, rules[role].get("forbidden", [])))


def section_text(body: str, title: str) -> str | None:
    """Text from the heading named `title` to the next heading of the same or higher level."""
    lines = body.splitlines()
    for i, line in enumerate(lines):
        m = re.match(r"^(#{1,6})\s+(.*?)\s*$", line)
        if m and m.group(2) == title:
            level = len(m.group(1))
            out = []
            for nxt in lines[i + 1 :]:
                m2 = re.match(r"^(#{1,6})\s", nxt)
                if m2 and len(m2.group(1)) <= level:
                    break
                out.append(nxt)
            return "\n".join(out)
    return None


def shingles(text: str, n: int = 5) -> set[tuple[str, ...]]:
    words = re.findall(r"[a-z0-9]+", text.lower())
    return {tuple(words[i : i + n]) for i in range(max(0, len(words) - n + 1))}


def jaccard(a: set[Any], b: set[Any]) -> float:
    return len(a & b) / len(a | b) if a | b else 0.0


def pct(values: list[int], p: float) -> int:
    s = sorted(values)
    k = (len(s) - 1) * p
    lo, hi = int(k), min(int(k) + 1, len(s) - 1)
    return round(s[lo] + (s[hi] - s[lo]) * (k - lo))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", type=Path, default=None, help="write stats JSON here")
    args = ap.parse_args()

    roles = yaml.safe_load(ROLES.read_text(encoding="utf-8"))
    kinds = {t["team_id"]: t["kind"] for t in roles["teams"]}
    role_names = list(roles["roles"])
    manifest = {r["doc_id"]: r for r in map(json.loads, MANIFEST.read_text(encoding="utf-8").splitlines())}

    docs: dict[str, tuple[dict[str, Any], str]] = {}
    for path in sorted(CORPUS.glob("*.md")):
        fm, body = parse(path)
        docs[fm["doc_id"]] = (fm, body)
        check(path.stem == fm["doc_id"], f"{path.name}: doc_id {fm['doc_id']} != filename")
        check(list(fm)[: len(REQUIRED_KEYS)] == REQUIRED_KEYS, f"{path.name}: front matter keys {list(fm)}")
        check(fm["doc_type"] in EXPECTED_TYPES, f"{path.name}: bad doc_type")
        check(fm["sensitivity"] in EXPECTED_SENS_SHARE, f"{path.name}: bad sensitivity")
        check(fm["owner_team"] in kinds, f"{path.name}: unknown owner_team")
        check(set(fm["hazards"]) <= set(HAZARDS), f"{path.name}: unknown hazard")
        check(re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(fm["updated_at"])) is not None, f"{path.name}: updated_at")
        check(len(re.findall(r"^## ", body, re.M)) >= 2, f"{path.name}: fewer than 2 sections")

    n = len(docs)
    check(n == 150, f"doc count {n} != 150")
    by_type = Counter(fm["doc_type"] for fm, _ in docs.values())
    check(dict(by_type) == EXPECTED_TYPES, f"type counts {dict(by_type)}")
    by_sens = Counter(fm["sensitivity"] for fm, _ in docs.values())
    for s, share in EXPECTED_SENS_SHARE.items():
        check(abs(by_sens[s] - share * n) <= SENS_TOLERANCE_DOCS, f"sensitivity {s}: {by_sens[s]} vs target {share * n}")

    # allowed_roles
    mismatches = []
    for did, (fm, _) in docs.items():
        want = sorted(r for r in role_names if visible(r, fm, roles, kinds))
        if sorted(fm["allowed_roles"]) != want:
            mismatches.append((did, fm["allowed_roles"], want))
    check(not mismatches, f"allowed_roles mismatches: {mismatches}")

    # corpus constraints C-DOC-1..6
    for did, (fm, body) in docs.items():
        if fm["doc_type"] == "ticket":
            check(fm["sensitivity"] == "internal" and kinds[fm["owner_team"]] == "support", f"C-DOC-1 {did}")
        if fm["doc_type"] == "faq":
            check(fm["sensitivity"] in {"public", "internal"}, f"C-DOC-2 {did}")
        if fm["owner_team"] == "tm_finance":
            check(not re.search(r"[\w.+-]+@[\w-]+\.\w+", body) and "MER-" not in body, f"C-DOC-4 {did}: PII-like token in finance doc")
        for email in re.findall(r"[\w.+-]+@([\w.-]+)", body):
            check(email.endswith(".example"), f"{did}: email domain not .example: {email}")
    cost_reports = [d for d, (fm, _) in docs.items() if fm["owner_team"] == "tm_finance" and fm["doc_type"] == "policy" and fm["sensitivity"] == "restricted"]
    no_role = [d for d, (fm, _) in docs.items() if fm["allowed_roles"] == []]
    check(len(no_role) <= 5, f"C-DOC-5: {len(no_role)} docs with no role")
    ticket_team = {d: fm["owner_team"] for d, (fm, _) in docs.items() if fm["doc_type"] == "ticket"}
    for did, team in ticket_team.items():
        sibs = manifest[did]["siblings"]
        check(any(s in ticket_team and ticket_team[s] != team for s in sibs), f"C-DOC-6 {did}: no cross-team sibling")

    # hazards
    hazard_counts = Counter(h for fm, _ in docs.values() for h in fm["hazards"])
    for h in HAZARDS:
        check(hazard_counts[h] >= MIN_PER_HAZARD, f"hazard {h}: {hazard_counts[h]} < {MIN_PER_HAZARD}")
    near_dup_sims = {}
    for did, (fm, body) in docs.items():
        notes = manifest[did]["hazard_notes"]
        check(set(fm["hazards"]) == set(manifest[did]["hazards"]), f"{did}: manifest hazards differ")
        for h in fm["hazards"]:
            check(h in notes, f"{did}: hazard {h} has no hazard_notes")
        if "exact_code_or_id" in fm["hazards"]:
            for code in notes["exact_code_or_id"]["codes"]:
                check(code in body, f"{did}: code {code} not in body")
        if "paraphrase_only" in fm["hazards"]:
            p = notes["paraphrase_only"]
            low = " ".join((fm["title"] + " " + body).split()).lower()
            for term in p["query_terms"]:
                check(re.search(r"\b" + re.escape(term.lower()) + r"\b", low) is None, f"{did}: paraphrase query term '{term}' appears in doc")
            for term in p["doc_terms"]:
                check(term.lower() in low, f"{did}: paraphrase doc term '{term}' missing")
        if "whole_table" in fm["hazards"]:
            w = notes["whole_table"]
            sec = section_text(body, w["section"])
            check(sec is not None, f"{did}: whole_table section '{w['section']}' missing")
            if sec is not None:
                rows = [l for l in sec.splitlines() if l.startswith("|") and not re.match(r"^\|[-| ]+\|$", l)]
                check(len(rows) - 1 >= w["min_rows"], f"{did}: table in '{w['section']}' has {len(rows) - 1} rows < {w['min_rows']}")
        if "split_fact" in fm["hazards"]:
            secs = notes["split_fact"]["sections"]
            check(len(set(secs)) >= 2, f"{did}: split_fact needs 2+ distinct sections")
            for s in secs:
                check(section_text(body, s) is not None, f"{did}: split_fact section '{s}' missing")
        if "near_duplicate_version" in fm["hazards"]:
            pair = notes["near_duplicate_version"]["pair"]
            check(pair in docs, f"{did}: near-dup pair {pair} missing")
            if pair in docs:
                pfm, pbody = docs[pair]
                check("near_duplicate_version" in pfm["hazards"], f"{did}: pair {pair} not tagged")
                check(manifest[pair]["hazard_notes"]["near_duplicate_version"]["pair"] == did, f"{did}: pair not reciprocal")
                check(pfm["version"] != fm["version"] or pfm["sensitivity"] != fm["sensitivity"], f"{did}: pair has same version")
                check(pbody != body, f"{did}: pair body identical")
                key = tuple(sorted((did, pair)))
                near_dup_sims[key] = round(jaccard(shingles(body), shingles(pbody)), 3)

    # templated-filler check: prose similarity of every non-near-dup pair (tables removed)
    def prose(body: str) -> str:
        return "\n".join(l for l in body.splitlines() if not l.startswith("|"))

    sh = {d: shingles(prose(b)) for d, (_, b) in docs.items()}
    dup_keys = set(near_dup_sims)
    worst = sorted(
        ((round(jaccard(sh[a], sh[b]), 3), a, b) for a, b in itertools.combinations(sorted(docs), 2) if (a, b) not in dup_keys),
        reverse=True,
    )[:5]
    check(worst[0][0] < SIM_SPLIT, f"non-near-dup pair too similar: {worst[0]}")
    for k, v in near_dup_sims.items():
        check(v >= SIM_SPLIT, f"near-dup pair {k} similarity {v} < {SIM_SPLIT} (not near-duplicate)")

    # stats
    tokens = {d: round(len(re.findall(r"\S+", b)) * 1.3) for d, (_, b) in docs.items()}
    tok_by_type: dict[str, list[int]] = defaultdict(list)
    for d, (fm, _) in docs.items():
        tok_by_type[fm["doc_type"]].append(tokens[d])
    tok_by_type["all"] = list(tokens.values())
    tok_stats = {
        t: {"n": len(v), "min": min(v), "p25": pct(v, 0.25), "median": pct(v, 0.5), "p75": pct(v, 0.75),
            "p90": pct(v, 0.9), "max": max(v), "mean": round(statistics.mean(v)), "total": sum(v)}
        for t, v in tok_by_type.items()
    }
    buckets = {f"{lo}-{hi if hi < 10**9 else 'inf'}": sum(lo <= x < hi for x in tokens.values()) for lo, hi in TOKEN_BUCKETS}

    type_sens = {t: dict(Counter(fm["sensitivity"] for fm, _ in docs.values() if fm["doc_type"] == t)) for t in EXPECTED_TYPES}
    per_role = {}
    for r in role_names:
        vis = [fm for fm, _ in docs.values() if r in fm["allowed_roles"]]
        per_role[r] = {"visible": len(vis), "by_type": dict(Counter(fm["doc_type"] for fm in vis)),
                       "by_sensitivity": dict(Counter(fm["sensitivity"] for fm in vis)),
                       "exclusive": sum(fm["allowed_roles"] == [r] for fm in vis)}
    per_role["support_agent"]["tickets_by_team"] = dict(Counter(ticket_team.values()))
    per_persona_team = {
        p["persona_id"]: sum(
            1 for fm, _ in docs.values()
            if "support_agent" in fm["allowed_roles"] and (fm["doc_type"] != "ticket" or fm["owner_team"] == p["team_id"])
        )
        for p in roles["personas"] if p["role"] == "support_agent"
    }
    allowed_combos = dict(Counter(",".join(fm["allowed_roles"]) or "(none)" for fm, _ in docs.values()))
    stats = {
        "docs": n,
        "by_type": dict(by_type),
        "by_sensitivity": dict(by_sens),
        "type_x_sensitivity": type_sens,
        "by_owner_team": dict(Counter(fm["owner_team"] for fm, _ in docs.values())),
        "allowed_roles_combinations": allowed_combos,
        "per_role": per_role,
        "support_persona_visible_docs": per_persona_team,
        "no_role_docs": no_role,
        "finance_restricted_policies": cost_reports,
        "hazard_counts": {h: hazard_counts[h] for h in HAZARDS},
        "docs_with_any_hazard": sum(bool(fm["hazards"]) for fm, _ in docs.values()),
        "hazards_per_doc": dict(Counter(len(fm["hazards"]) for fm, _ in docs.values())),
        "near_duplicate_pairs_jaccard5": {"/".join(k): v for k, v in sorted(near_dup_sims.items())},
        "max_non_pair_prose_jaccard5": [list(w) for w in worst],
        "tokens_words_x1_3": tok_stats,
        "token_histogram_all": buckets,
        "failures": failures,
    }
    if args.json:
        args.json.write_text(json.dumps(stats, indent=2, sort_keys=False) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in stats.items() if k != "failures"}, indent=1))
    if failures:
        print(f"\nFAIL: {len(failures)} check(s) failed", file=sys.stderr)
        for f in failures:
            print(" -", f, file=sys.stderr)
        return 1
    print(f"\nOK: {n} docs, all checks passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
