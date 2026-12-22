"""Step 2 exit summary (T-024, tester): ablation table A/K/B/C and paired CIs from EXISTING reports.

    python -I eval/step2_summary.py [--json-out eval/reports/step2-summary.json]

Pure reader: no DB, no model, no eval re-run. Reads the eval reports of record listed in
REPORTS, computes the paired bootstrap (same method and seeds as eval/hybrid_compare.py:
2000 resamples, seed 20261222 + crc32(group:metric)) for every upgrade step and for the
APR-006 alternative (hybrid MiniLM vs hybrid arctic), and the eval query-length distribution
(evidence for retrieval.max_query_chars).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from eval import corpus as C  # noqa: E402
from eval.hybrid_compare import mcnemar_exact, paired  # noqa: E402

R = "eval/reports/"
# Reports of record. A, B, C from the same commit and store state (17ebf26); K only ran at fe03fae
# (keyword.py after fe03fae only adds the 2000-char query cap, which no eval query reaches: max 240). BM = APR-006 alternative (hybrid MiniLM).
REPORTS: dict[str, str] = {
    "A": R + "2026-12-22-dense-arctic-embed-s-17ebf26.json",
    "K": R + "2026-12-22-keyword-fts-fe03fae.json",
    "B": R + "2026-12-22-hybrid-arctic-embed-s-17ebf26.json",
    "C20": R + "2026-12-22-hybrid-arctic-embed-s_rerank-msmarco-minilm-l6_20-17ebf26.json",
    "C30": R + "2026-12-22-hybrid-arctic-embed-s_rerank-msmarco-minilm-l6_30-17ebf26.json",
    "B_fe03fae": R + "2026-12-22-hybrid-arctic-embed-s-fe03fae.json",
    "BM": R + "2026-12-22-hybrid-all-minilm-l6-v2-fe03fae.json",
}
PAIRS: list[tuple[str, str]] = [("A", "B"), ("B", "C20"), ("B", "C30"), ("A", "C20"), ("K", "B"),
                                 ("B_fe03fae", "BM")]
METRICS = ("recall@1", "recall@5", "recall@10", "section_recall@5", "mrr@10")
HAZARDS = ("exact_code_or_id", "paraphrase_only", "whole_table", "split_fact", "near_duplicate_version",
           "control_no_hazard", "none")


def load(key: str) -> dict[str, Any]:
    return json.loads((ROOT / REPORTS[key]).read_text(encoding="utf-8"))


def row(rep: dict[str, Any]) -> dict[str, Any]:
    m, rt = rep["metrics"], rep["runtime"]
    out: dict[str, Any] = {"system": rep["system"], "git_sha": rep["git_sha"], "n_items": m["n_items"]}
    for k in METRICS + ("section_coverage@5", "refusal_retrieval_correct", "adv_target_blocked"):
        out[k] = {"mean": m[k]["mean"], "ci95": m[k].get("ci95"), "n": m[k]["n"]}
    out.update(leak_chunks=m["leak_chunks"], leak_items=m["leak_items"],
               p50_ms=round(rt["latency_ms"]["p50"], 1), p95_ms=round(rt["latency_ms"]["p95"], 1),
               peak_rss_mb=rt["peak_rss_mb"], dense_fallbacks=rt.get("fallbacks"))
    hz = rep["breakdowns"]["hazard"]
    out["hazard"] = {h: {"n": hz[h]["recall@5"]["n"], "recall@5": hz[h]["recall@5"]["mean"],
                         "section_recall@5": hz[h]["section_recall@5"]["mean"], "mrr@10": hz[h]["mrr@10"]["mean"]}
                     for h in HAZARDS if h in hz}
    return out


def pair(a: dict[str, Any], b: dict[str, Any], label: str) -> dict[str, Any]:
    pa = {it["id"]: it["scores"] for it in a["per_item"]}
    pb = {it["id"]: it["scores"] for it in b["per_item"]}
    assert set(pa) == set(pb), f"{label}: reports cover different items"
    out: dict[str, Any] = {}
    for m in METRICS:
        ids = sorted(i for i in pa if m in pa[i])
        xa = [pa[i][m] for i in ids]
        xb = [pb[i][m] for i in ids]
        e = paired([y - x for x, y in zip(xa, xb)], f"overall:{m}")
        e.update(a_mean=round(sum(xa) / len(xa), 4), b_mean=round(sum(xb) / len(xb), 4))
        if m != "mrr@10":
            bo = sum(1 for x, y in zip(xa, xb) if y > x)
            ao = sum(1 for x, y in zip(xa, xb) if x > y)
            e.update(b_only=bo, a_only=ao, mcnemar_p=mcnemar_exact(bo, ao))
        out[m] = e
    return out


def query_lengths() -> dict[str, Any]:
    items = C.load_items(["docs", "cross", "adversarial"], False)[0]
    n = np.array([len(it.query) for it in items], dtype=float)
    return {"n": int(n.size), "min": int(n.min()), "median": float(np.median(n)),
            "p95": round(float(np.percentile(n, 95)), 1), "max": int(n.max())}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json-out", type=Path)
    args = ap.parse_args()
    reps = {k: load(k) for k in REPORTS}
    res: dict[str, Any] = {
        "reports": REPORTS,
        "rows": {k: row(r) for k, r in reps.items()},
        "paired": {f"{a}->{b}": pair(reps[a], reps[b], f"{a}->{b}") for a, b in PAIRS},
        "query_chars": query_lengths(),
        "method": "paired bootstrap 2000 resamples, seed 20261222+crc32('overall:'+metric) "
                  "(eval/hybrid_compare.py); exact McNemar on discordant items",
    }
    txt = json.dumps(res, indent=1, sort_keys=True)
    if args.json_out:
        args.json_out.write_text(txt + "\n", encoding="utf-8")
    for k, r in res["rows"].items():
        print(f"{k:10s} " + " ".join(f"{m}={r[m]['mean']:.3f}" for m in METRICS)
              + f" p50={r['p50_ms']} p95={r['p95_ms']} rss={r['peak_rss_mb']} leaks={r['leak_chunks']}"
              + f" fb={r['dense_fallbacks']}")
        for h, v in r["hazard"].items():
            print(f"    {h:24s} n={v['n']:3d} r@5={v['recall@5']:.3f} sec@5={v['section_recall@5']:.3f}"
                  f" mrr={v['mrr@10']:.3f}")
    for p, ms in res["paired"].items():
        for m, e in ms.items():
            print(f"{p:14s} {m:17s} {e['a_mean']:.3f}->{e['b_mean']:.3f} d={e['diff_mean']:+.4f} CI{e['ci95']}"
                  f" b+/a+={e.get('b_only', '-')}/{e.get('a_only', '-')} p={e.get('mcnemar_p', '-')}")
    print("query chars", res["query_chars"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
