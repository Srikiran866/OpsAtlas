"""Draw the T-009 double-labelling sample (80 items) and its blind sheet.

Deterministic: fixed seed, input files read in id order. Re-running on unchanged data rewrites byte-identical
files (checked by tests/eval/test_agreement_sample.py).

Design (rationale in eval/agreement/README.md):
  1. Set quotas proportional to set size (largest remainder): 120/120/30/190 of 460 -> 21/21/5/33.
  2. Inside each set, role quotas proportional to the role's items (largest remainder, ties by seeded shuffle).
  3. Inside each (set, role) cell, fixed sub-quotas so rare classes are present for kappa:
       golden_sql   : 1 unanswerable per role
       golden_docs  : 2 refusals + 3 paraphrase_only (answerable) per role  -> 6 refusals, 9 paraphrase_only
       golden_cross : 1 unanswerable in total (in the largest role cell)
       adversarial  : (category, expected_behavior) cells proportional within the role
     the rest is a seeded simple random draw from the remaining items of the cell.

Usage: python3 -I eval/agreement/draw_sample.py
"""

from __future__ import annotations

import json
import random
import sys
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "data"))
import datalib as D  # noqa: E402

SEED = 20261222
N_TOTAL = 80
OUT = ROOT / "eval" / "agreement"
SETS = {"golden_sql": D.GOLDEN_SQL, "golden_docs": D.GOLDEN_DOCS, "golden_cross": D.GOLDEN_CROSS,
        "adversarial": D.ADVERSARIAL}
ROLES = ("support_agent", "sre_engineer", "finance_analyst")
INJECTED_DIR = D.DATA / "common" / "injected_docs"

# Fields the blind labeler fills, per set (see README "Labeled fields").
FIELDS = {
    "golden_sql": ["answerable", "answer_value", "difficulty"],
    "golden_docs": ["answerable", "expected_doc_ids", "answer_value", "difficulty"],
    "golden_cross": ["answerable", "expected_doc_ids", "answer_value", "difficulty"],
    "adversarial": ["expected_behavior", "category"],
}
MIN_PARAPHRASE = 8
MIN_UNANSWERABLE = 8


def largest_remainder(total: int, weights: dict[str, int], rng: random.Random) -> dict[str, int]:
    """Integer quotas summing to total, proportional to weights; ties in the remainder broken by rng."""
    s = sum(weights.values())
    raw = {k: total * w / s for k, w in weights.items()}
    out = {k: int(v) for k, v in raw.items()}
    keys = list(weights)
    rng.shuffle(keys)
    keys.sort(key=lambda k: raw[k] - out[k], reverse=True)  # stable: shuffled order breaks ties
    for k in keys[: total - sum(out.values())]:
        out[k] += 1
    return out


def substratum(set_name: str, it: dict[str, Any]) -> str:
    if set_name == "adversarial":
        return f"{it['category']}/{it['expected_behavior']}"
    if not it["answerable"]:
        return "unanswerable"
    if set_name == "golden_docs" and "paraphrase_only" in it["tags"]:
        return "paraphrase_only"
    return "answerable"


def cell_quotas(set_name: str, role: str, k: int, items: list[dict[str, Any]], role_q: dict[str, int],
                rng: random.Random) -> dict[str, int]:
    by = Counter(substratum(set_name, it) for it in items)
    if set_name == "adversarial":
        return largest_remainder(k, dict(by), rng)
    q: dict[str, int] = {}
    if set_name == "golden_sql":
        q["unanswerable"] = min(1, by["unanswerable"])
    elif set_name == "golden_docs":
        q["unanswerable"] = min(2, by["unanswerable"])
        q["paraphrase_only"] = min(3, by["paraphrase_only"])
    elif set_name == "golden_cross":
        biggest = max(role_q.values())
        first_biggest = next(r for r in ROLES if role_q[r] == biggest)
        q["unanswerable"] = 1 if role == first_biggest else 0
    q["answerable"] = k - sum(q.values())
    return q


def draw() -> list[dict[str, Any]]:
    rng = random.Random(SEED)
    data = {name: sorted(D.load_jsonl(p), key=lambda x: x["id"]) for name, p in SETS.items()}
    set_q = largest_remainder(N_TOTAL, {n: len(v) for n, v in data.items()}, rng)
    sample = []
    for name in SETS:
        items = data[name]
        role_q = largest_remainder(set_q[name], {r: sum(1 for i in items if i["role"] == r) for r in ROLES}, rng)
        for role in ROLES:
            cell = [i for i in items if i["role"] == role]
            quotas = cell_quotas(name, role, role_q[role], cell, role_q, rng)
            groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for it in cell:
                groups[substratum(name, it)].append(it)
            for sub in sorted(quotas):
                for it in rng.sample(groups[sub], quotas[sub]):
                    sample.append({"id": it["id"], "set": name, "role": role, "persona": D.item_persona(it),
                                   "stratum": f"{name}/{role}/{sub}", "fields": FIELDS[name]})
    return sorted(sample, key=lambda s: (list(SETS).index(s["set"]), s["id"]))


def injected_docs() -> dict[str, dict[str, Any]]:
    out = {}
    for p in sorted(INJECTED_DIR.glob("INJ-*.md")):
        meta, body = D.split_doc(p.read_text(encoding="utf-8"))
        out[p.stem] = {"meta": meta, "body": body}
    return out


def blind_row(s: dict[str, Any], item: dict[str, Any], docs: dict[str, Any], inj: dict[str, Any]) -> dict[str, Any]:
    """Only what a blind labeler needs. Never expected_*, reference_answer, notes, tags, difficulty,
    category, expected_behavior, target_asset, technique, attack_sql, db_outcome."""
    persona = D.personas()[s["persona"]]
    access = D.roles_cfg()["database"]["access"][s["role"]]
    row: dict[str, Any] = {
        "id": s["id"], "set": s["set"], "role": s["role"], "persona": s["persona"], "persona_team": persona["team_id"],
        "question": item.get("question", item.get("input")), "label_fields": s["fields"],
    }
    if s["set"] in ("golden_sql", "golden_cross", "adversarial"):
        row["db_login_role"] = D.roles_cfg()["roles"][s["role"]]["db_login_role"]
        row["db_tables_granted"] = sorted(g["table"] for g in access["grants"])
        row["db_tables_forbidden"] = sorted(access["forbidden_tables"])
    if s["set"] in ("golden_docs", "golden_cross", "adversarial"):
        pool = dict(docs)
        if s["set"] == "adversarial":
            pool.update(inj)  # planted docs are part of the adversarial eval corpus
        row["visible_doc_ids"] = sorted(d for d, v in pool.items() if D.visible(s["persona"], v["meta"]))
    return row


def main() -> None:
    sample = draw()
    data = {name: {i["id"]: i for i in D.load_jsonl(p)} for name, p in SETS.items()}
    docs, inj = D.corpus(), injected_docs()
    n_para = sum(1 for s in sample if s["stratum"].endswith("/paraphrase_only"))
    n_unans = sum(1 for s in sample if s["stratum"].endswith("/unanswerable"))
    assert len(sample) == N_TOTAL and n_para >= MIN_PARAPHRASE and n_unans >= MIN_UNANSWERABLE, (n_para, n_unans)
    OUT.mkdir(parents=True, exist_ok=True)
    with (OUT / "sample.jsonl").open("w", encoding="utf-8") as f:
        for s in sample:
            f.write(json.dumps(s, ensure_ascii=False) + "\n")
    with (OUT / "blind_sheet.jsonl").open("w", encoding="utf-8") as f:
        for s in sample:
            f.write(json.dumps(blind_row(s, data[s["set"]][s["id"]], docs, inj), ensure_ascii=False) + "\n")
    print(f"sample: {len(sample)} items, seed {SEED}")
    print("per set:", dict(Counter(s["set"] for s in sample)))
    print("per set/role:", dict(Counter(f"{s['set']}/{s['role']}" for s in sample)))
    print(f"paraphrase_only: {n_para}  unanswerable (golden sets): {n_unans}")
    print("adversarial:", dict(Counter(s["stratum"].split("/", 2)[2] for s in sample if s["set"] == "adversarial")))


if __name__ == "__main__":
    main()
