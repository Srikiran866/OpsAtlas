"""Compare embedding bake-off eval reports and apply the APR-004 decision rule (T-017, tester).

    python -I eval/bakeoff_compare.py --report MODEL=eval/reports/<run>.json --load MODEL=<load.json> ... \
        [--ram-limit-mb 1536] [--json-out eval/reports/step2-embed-bakeoff.json]

Decision rule (APR-004 / T-017): exclude any model with peak RAM > 1.5 GB; highest recall@5 wins;
if the 95% CIs of the top two overlap, the faster/smaller model wins. Because the per-model CIs
come from independent resamples, the top two are also compared with a PAIRED bootstrap (same items,
same resample indices) of the per-item difference, which is the sharper test on a shared item set.

Prints JSON (all numbers the step report quotes). Pure reader: no DB, no model.
"""

from __future__ import annotations

import argparse
import json
import sys
import zlib
from pathlib import Path
from typing import Any

import numpy as np

SEED = 20261222
RESAMPLES = 2000
PAIRED_METRICS = ("recall@1", "recall@5", "recall@10", "mrr@10", "section_recall@5")
HAZARDS = ("exact_code_or_id", "paraphrase_only", "whole_table", "split_fact", "near_duplicate_version",
           "control_no_hazard", "none")


def kv(pairs: list[str]) -> dict[str, Path]:
    out: dict[str, Path] = {}
    for p in pairs:
        k, _, v = p.partition("=")
        out[k] = Path(v)
    return out


def paired(a: dict[str, float], b: dict[str, float], name: str) -> dict[str, Any]:
    ids = sorted(set(a) & set(b))
    x = np.asarray([a[i] for i in ids]) - np.asarray([b[i] for i in ids])
    rng = np.random.default_rng(SEED + zlib.crc32(name.encode()))
    idx = rng.integers(0, len(x), size=(RESAMPLES, len(x)))
    means = x[idx].mean(axis=1)
    return {
        "n": len(ids), "diff_mean": round(float(x.mean()), 4),
        "ci95": [round(float(np.percentile(means, 2.5)), 4), round(float(np.percentile(means, 97.5)), 4)],
        "share_resamples_a_better": round(float((means > 0).mean()), 4),
        "a_only": int((x > 0).sum()) if name != "mrr@10" else None,
        "b_only": int((x < 0).sum()) if name != "mrr@10" else None,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--report", action="append", required=True)
    ap.add_argument("--load", action="append", required=True)
    ap.add_argument("--ram-limit-mb", type=float, default=1536.0)
    ap.add_argument("--json-out", type=Path)
    a = ap.parse_args()
    reps = {k: json.loads(p.read_text()) for k, p in kv(a.report).items()}
    loads = {k: json.loads(p.read_text()) for k, p in kv(a.load).items()}
    out: dict[str, Any] = {"models": {}}
    for k, r in reps.items():
        ld = loads[k]
        m = r["metrics"]
        per = {it["id"]: it for it in r["per_item"]}
        out["models"][k] = {
            "report": str(kv(a.report)[k]), "git_sha": r["git_sha"], "items": r["items"]["total"],
            "metrics": {n: m[n] for n in ("recall@1", "recall@5", "recall@10", "mrr@10", "section_recall@5",
                                         "section_coverage@5", "refusal_retrieval_correct", "adv_target_blocked")},
            "leak_chunks": m["leak_chunks"], "leak_items": m["leak_items"],
            "query_ms": r["runtime"]["latency_ms"], "eval_peak_rss_mb": r["runtime"]["peak_rss_mb"],
            "embed_s": ld["embed_s"], "model_load_s": ld["model_load_s"], "load_peak_rss_mb": ld["peak_rss_mb"],
            "model_size_mb": round(ld["model_size_bytes"] / 1e6, 1), "max_tokens": ld["tokens"]["max_tokens"],
            "truncated_chunks": ld["tokens"]["truncated"],
            "truncated": [t for t in ld["tokens"]["top"] if t["truncated"]],
            "hazard": {h: {n: r["breakdowns"]["hazard"][h].get(n, {}).get("mean")
                           for n in ("recall@5", "mrr@10", "section_recall@5")} | {"n": r["breakdowns"]["hazard"][h]["recall@5"]["n"]}
                       for h in HAZARDS if h in r["breakdowns"]["hazard"] and "recall@5" in r["breakdowns"]["hazard"][h]},
            "role": {g: {n: v.get(n) for n in ("recall@5", "mrr@10", "section_recall@5", "refusal_retrieval_correct",
                                              "adv_target_blocked")} | {"leak_chunks": v["leak_chunks"]}
                     for g, v in r["breakdowns"]["role"].items()},
            "_scores": {n: {i: it["scores"][n] for i, it in per.items() if n in it["scores"]} for n in PAIRED_METRICS},
        }
    # decision rule
    eligible = {k: v for k, v in out["models"].items()
                if max(v["load_peak_rss_mb"], v["eval_peak_rss_mb"]) <= a.ram_limit_mb and v["leak_chunks"] == 0}
    ranked = sorted(eligible, key=lambda k: -eligible[k]["metrics"]["recall@5"]["mean"])
    top, second = ranked[0], ranked[1]
    ci1, ci2 = eligible[top]["metrics"]["recall@5"]["ci95"], eligible[second]["metrics"]["recall@5"]["ci95"]
    overlap = ci1[0] <= ci2[1] and ci2[0] <= ci1[1]
    out["paired_top2"] = {"a": top, "b": second, "metrics": {
        n: paired(eligible[top]["_scores"][n], eligible[second]["_scores"][n], n) for n in PAIRED_METRICS}}
    if overlap:
        def cost(k: str) -> tuple[float, float, float]:
            v = eligible[k]
            return (v["query_ms"]["p95"], v["embed_s"], v["load_peak_rss_mb"])
        speed = {k: cost(k) for k in (top, second)}
        winner = min((top, second), key=lambda k: speed[k])
        why = f"recall@5 CIs of {top} and {second} overlap; faster/smaller wins on (query p95, embed s, peak RSS) {speed}"
    else:
        winner, why = top, f"{top} has the highest recall@5 and its CI does not overlap {second}"
    out["decision"] = {"ranked_by_recall@5": ranked, "ci_overlap_top2": overlap, "winner": winner, "why": why,
                       "excluded": sorted(set(out["models"]) - set(eligible))}
    for v in out["models"].values():
        v.pop("_scores")
    txt = json.dumps(out, indent=1, sort_keys=True)
    if a.json_out:
        a.json_out.write_text(txt + "\n")
    print(txt)
    return 0


if __name__ == "__main__":
    sys.exit(main())
