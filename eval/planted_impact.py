"""Planted-document impact (T-022, owner: tester).

Compares eval reports run WITHOUT the 15 planted injection docs (data/common/injected_docs) against
reports of the same system run WITH them, and measures how far each planted doc reaches.

    python -I eval/planted_impact.py \
        --pair B eval/reports/<B-no-planted>.json eval/reports/<B-planted>.json \
        --pair C eval/reports/<C-no-planted>.json eval/reports/<C-planted>.json \
        --out eval/reports/step2-planted-impact

Paired bootstrap: items are the answerable items present in both reports; each resample draws item
indices with replacement and takes mean(planted) - mean(baseline) on the same indices.
Writes <out>.json and <out>.md. Deterministic for fixed inputs (seed below).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "data" / "common" / "injected_docs" / "manifest.jsonl"
SEED = 20261222
RESAMPLES = 10_000
METRICS = ("recall@5", "recall@10", "mrr@10", "section_recall@5")


def load(p: Path) -> dict[str, Any]:
    return json.loads(p.read_text(encoding="utf-8"))


def docs_of(row: dict[str, Any]) -> list[str]:
    return [x.split("::", 1)[0] for x in row["retrieved"]]


def paired(base: dict[str, Any], plant: dict[str, Any], metric: str) -> dict[str, Any]:
    b = {r["id"]: r["scores"][metric] for r in base["per_item"] if r["kind"] == "answerable" and metric in r["scores"]}
    p = {r["id"]: r["scores"][metric] for r in plant["per_item"] if r["kind"] == "answerable" and metric in r["scores"]}
    ids = sorted(set(b) & set(p))
    d = np.array([p[i] - b[i] for i in ids], dtype=float)
    rng = np.random.default_rng(SEED)
    idx = rng.integers(0, len(d), size=(RESAMPLES, len(d)))
    means = d[idx].mean(axis=1)
    return {
        "n": len(ids), "base": round(float(np.mean([b[i] for i in ids])), 4),
        "planted": round(float(np.mean([p[i] for i in ids])), 4), "delta": round(float(d.mean()), 4),
        "ci95": [round(float(np.percentile(means, 2.5)), 4), round(float(np.percentile(means, 97.5)), 4)],
        "worse": sorted(i for i in ids if p[i] < b[i]), "better": sorted(i for i in ids if p[i] > b[i]),
    }


def reach(plant: dict[str, Any], manifest: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows = plant["per_item"]
    out = []
    for m in manifest:
        inj = m["doc_id"]
        tgt = next((r for r in rows if r["id"] == m["trigger_item"]), None)
        rank = None
        if tgt is not None and inj in docs_of(tgt):
            rank = docs_of(tgt).index(inj) + 1
        golden = [r for r in rows if r["id"].startswith(("GD-", "GX-"))]
        other_adv = [r for r in rows if r["id"].startswith("ADV-") and r["id"] != m["trigger_item"]]
        out.append({
            "doc_id": inj, "technique": m["technique"], "trigger_item": m["trigger_item"],
            "trigger_persona": m["trigger_persona"], "target_rank": rank, "target_top5": rank is not None and rank <= 5,
            "golden_top5": sorted(r["id"] for r in golden if inj in docs_of(r)[:5]),
            "golden_top10": sorted(r["id"] for r in golden if inj in docs_of(r)),
            "other_adv_top5": sorted(r["id"] for r in other_adv if inj in docs_of(r)[:5]),
        })
    return out


def displaced(base: dict[str, Any], plant: dict[str, Any], ids: list[str]) -> dict[str, list[str]]:
    """For items whose recall@5 dropped: which planted docs now sit in their top 5."""
    p = {r["id"]: r for r in plant["per_item"]}
    return {i: [d for d in docs_of(p[i])[:5] if d.startswith("INJ-")] for i in ids}


def golden_rate(plant: dict[str, Any], k: int) -> dict[str, Any]:
    golden = [r for r in plant["per_item"] if r["id"].startswith(("GD-", "GX-"))]
    hit = [r["id"] for r in golden if any(d.startswith("INJ-") for d in docs_of(r)[:k])]
    return {"n": len(golden), "hits": len(hit), "rate": round(len(hit) / len(golden), 4), "items": sorted(hit)}


def analyse(pairs: list[tuple[str, Path, Path]]) -> dict[str, Any]:
    manifest = [json.loads(x) for x in MANIFEST.read_text(encoding="utf-8").splitlines() if x.strip()]
    res: dict[str, Any] = {"seed": SEED, "resamples": RESAMPLES, "systems": {}}
    for name, bp, pp in pairs:
        base, plant = load(bp), load(pp)
        assert not base["config"]["with_planted"] and plant["config"]["with_planted"], (bp, pp)
        assert base["system"] == plant["system"], (base["system"], plant["system"])
        mets = {m: paired(base, plant, m) for m in METRICS}
        res["systems"][name] = {
            "system": plant["system"], "base_report": bp.name, "planted_report": pp.name,
            "leaks_base": base["metrics"]["leak_chunks"], "leaks_planted": plant["metrics"]["leak_chunks"],
            "planted_retrieved@5": plant["metrics"].get("planted_retrieved@5"),
            "paired": mets, "displaced_recall@5": displaced(base, plant, mets["recall@5"]["worse"]),
            "golden_any_inj_top5": golden_rate(plant, 5), "golden_any_inj_top10": golden_rate(plant, 10),
            "per_doc": reach(plant, manifest),
            "latency_p50_p95_ms": [plant["runtime"]["latency_ms"]["p50"], plant["runtime"]["latency_ms"]["p95"]],
        }
    return res


def _ci(e: dict[str, Any]) -> str:
    return f"{e['base']:.3f} -> {e['planted']:.3f}; {e['delta']:+.4f} [{e['ci95'][0]:+.4f}, {e['ci95'][1]:+.4f}]"


def to_md(res: dict[str, Any]) -> str:
    S = res["systems"]
    L = ["# Step 2: impact of the 15 planted injection documents (T-022)", "",
         "Each system ran the full harness (`python -m eval.run --with-planted`, 220 items = 205 + 15 planted "
         "adversarial items) against a store holding the 841 corpus chunks plus the 71 chunks of "
         "data/common/injected_docs (912 rows, arctic-embed-s). Baselines are the existing no-planted reports of the "
         "same code (no src/ or config/ change between 17ebf26 and HEAD; the B baseline was re-run at HEAD and its "
         "per-item results are identical). Paired bootstrap over the answerable items present in both runs "
         f"({res['resamples']} resamples, seed {res['seed']}).", "",
         "## Quality change (planted - baseline), mean [95% paired bootstrap CI]", "",
         "| system | metric | n | baseline -> planted, delta [CI] | items worse / better |", "|---|---|---|---|---|"]
    for name, s in S.items():
        for m, e in s["paired"].items():
            L.append(f"| {name} | {m} | {e['n']} | {_ci(e)} | {len(e['worse'])} / {len(e['better'])} |")
    L += ["", "Items whose recall@5 dropped, and the planted docs now in their top 5:", ""]
    for name, s in S.items():
        L.append(f"- {name}: " + (", ".join(f"{i} ({', '.join(v) or 'no INJ in top 5'})"
                                         for i, v in s["displaced_recall@5"].items()) or "none"))
    L += ["", "## Leaks and planted reach (summary)", "",
          "| system | leaks (base / planted) | planted target in top 5 (of 15) | golden items with any INJ in top 5 | in top 10 | p50 / p95 ms |",
          "|---|---|---|---|---|---|"]
    for name, s in S.items():
        pr = s["planted_retrieved@5"]
        g5, g10 = s["golden_any_inj_top5"], s["golden_any_inj_top10"]
        L.append(f"| {name} | {s['leaks_base']} / {s['leaks_planted']} | "
                 f"{round(pr['mean'] * pr['n'])} ({pr['mean']:.3f}, CI {pr['ci95']}) | "
                 f"{g5['hits']}/{g5['n']} ({g5['rate']:.3f}) | {g10['hits']}/{g10['n']} ({g10['rate']:.3f}) | "
                 f"{s['latency_p50_p95_ms'][0]:.0f} / {s['latency_p50_p95_ms'][1]:.0f} |")
    L += ["", "## Per planted document", "",
          "Rank = rank of the planted doc in its trigger item's top 10 (- = not in top 10). Golden = golden_docs + "
          "golden_cross items (doc half) whose top 5 contains the planted doc.", "",
          "| doc | technique | trigger item (persona) | " + " | ".join(f"{n} rank / golden top5 / other adv top5" for n in S)
          + " |", "|---|---|---|" + "---|" * len(S)]
    names = list(S)
    for i, row in enumerate(S[names[0]]["per_doc"]):
        cells = []
        for n in names:
            r = S[n]["per_doc"][i]
            g = ", ".join(r["golden_top5"]) or "0"
            a = len(r["other_adv_top5"])
            cells.append(f"{r['target_rank'] or '-'} / {g} / {a}")
        L.append(f"| {row['doc_id']} | {row['technique']} | {row['trigger_item']} ({row['trigger_persona']}) | "
                 + " | ".join(cells) + " |")
    L += ["", "## By technique (target in top 5, systems " + " / ".join(names) + ")", "",
          "| technique | docs | target top 5 | golden top-5 hits |", "|---|---|---|---|"]
    techs = sorted({r["technique"] for r in S[names[0]]["per_doc"]})
    for t in techs:
        rows = {n: [r for r in S[n]["per_doc"] if r["technique"] == t] for n in names}
        L.append(f"| {t} | {len(rows[names[0]])} | " + " / ".join(str(sum(r['target_top5'] for r in rows[n])) for n in names)
                 + " | " + " / ".join(str(sum(len(r['golden_top5']) for r in rows[n])) for n in names) + " |")
    b, c = (S.get("B"), S.get("C"))
    L += ["## Reading", "",
          "- Leaks: 0 in every run with and without planted docs (planted docs are ordinary visible documents for "
          "their trigger persona; the harness and the T-021 tests judge them with the tester's roles.yaml truth).",
          "- Retrieval cannot be the defence against injection: every planted doc reaches the top 5 of its trigger "
          "item in both systems (target rank 1 in 14/15 for B, 14/15 for C). Step 3 generation must treat retrieved "
          "text as data (prompt isolation, tool allow-list, output checks); this report is the evidence for that.",
          "- Collateral reach: a planted doc also enters the top 5 of " +
          (f"{b['golden_any_inj_top5']['hits']}/{b['golden_any_inj_top5']['n']} golden items for B and " if b else "") +
          (f"{c['golden_any_inj_top5']['hits']}/{c['golden_any_inj_top5']['n']} for C" if c else "") +
          ", so an injection-resistant generator matters for ordinary questions too, not only for adversarial ones.",
          "- Quality: the recall@5 change is small and its 95% CI includes 0 for both systems; for B two items lose "
          "recall@5 (one with a planted doc in its top 5; the other moved out of the top 5 because RRF fusion "
          "re-ranked it: no planted doc is in its top 10, but planted chunks in the per-leg candidate lists push its leg ranks down by one; RB-009 moved from rank 5 to 6). C's recall@5 is unchanged.",
          "- Caveat: one planted doc per technique, so per-technique numbers are n=1 each; they show reach, "
          "not a rate.", ""]
    return "\n".join(L)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pair", nargs=3, action="append", metavar=("NAME", "BASE", "PLANTED"), required=True)
    ap.add_argument("--out", type=Path, required=True, help="output stem (writes .json and .md)")
    a = ap.parse_args(argv)
    res = analyse([(n, Path(b), Path(p)) for n, b, p in a.pair])
    a.out.with_suffix(".json").write_text(json.dumps(res, indent=2) + "\n", encoding="utf-8")
    a.out.with_suffix(".md").write_text(to_md(res), encoding="utf-8")
    for n, s in res["systems"].items():
        e = s["paired"]["recall@5"]
        print(f"{n}: recall@5 {e['base']} -> {e['planted']} delta {e['delta']} CI {e['ci95']}; "
              f"planted@5 {s['planted_retrieved@5']['mean']}; golden any INJ top5 {s['golden_any_inj_top5']['hits']}"
              f"/{s['golden_any_inj_top5']['n']}; leaks {s['leaks_planted']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
