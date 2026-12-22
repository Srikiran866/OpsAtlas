"""Rerank depth sweep summary: each C config vs B on the same items (T-020, tester).

    python -I eval/rerank_depth.py --base eval/reports/<B>.json --runs eval/reports/<C1>.json ... \
        [--json-out eval/reports/step2-rerank-depth.json] [--flips <C>.json]

Pure reader (no DB, no model). Reuses eval/hybrid_compare.py (paired bootstrap 2000 resamples,
exact McNemar) for the overall and paraphrase_only groups. ``--flips`` prints, for one C report,
every item whose recall@5 or section_recall@5 differs from B, with the rank of the first relevant
doc / expected section in each system (the evidence for the per-item reasons in the .md report).

``--fuse-sim <C@N=k report>`` simulates, offline and exactly, "fuse the cross-encoder rank with the
hybrid rank by RRF" for a run with N == k_max: then C's top k is a permutation of B's top k, so both
ranks are known for every chunk. One fixed rule, not tuned: score = 1/(60 + rank_B) + 1/(60 + rank_C),
ties to the better hybrid rank. Indicative only (a follow-up would have to re-run it live).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from eval import corpus as C  # noqa: E402
from eval import metrics as M  # noqa: E402
from eval.hybrid_compare import compare  # noqa: E402
from eval.retriever_protocol import RetrievedChunk  # noqa: E402

GROUPS = ("overall", "hazard=paraphrase_only")
METRICS = ("recall@5", "section_recall@5", "mrr@10")


def _rank(retrieved: list[str], want_docs: set[str], want_secs: set[str] | None) -> int | None:
    for i, key in enumerate(retrieved, 1):
        doc, _, sec = key.partition("::")
        if (want_secs is None and doc in want_docs) or (want_secs is not None and (doc, sec) in want_secs):
            return i
    return None


def summarise(base: dict[str, Any], runs: list[dict[str, Any]]) -> dict[str, Any]:
    rows = []
    for rep in [base, *runs]:
        m, rt = rep["metrics"], rep["runtime"]
        para = rep["breakdowns"]["hazard"].get("paraphrase_only", {})
        row: dict[str, Any] = {
            "system": rep["system"], "git_sha": rep["git_sha"], "leaks": m["leak_chunks"],
            **{k: m[k]["mean"] for k in ("recall@5", "section_recall@5", "mrr@10", "recall@10")},
            "paraphrase_only_section_recall@5": para.get("section_recall@5", {}).get("mean"),
            "paraphrase_only_n": para.get("section_recall@5", {}).get("n"),
            "p50_ms": rt["latency_ms"]["p50"], "p95_ms": rt["latency_ms"]["p95"], "peak_rss_mb": rt["peak_rss_mb"],
        }
        if rep is not base:
            cmp = compare(base, rep)
            row["vs_base"] = {g: {k: cmp["groups"][g][k] for k in METRICS if k in cmp["groups"].get(g, {})}
                              for g in GROUPS}
        rows.append(row)
    return {"base": base["system"], "rows": rows}


def flips(base: dict[str, Any], rep: dict[str, Any]) -> list[dict[str, Any]]:
    items = {it.id: it for it in C.load_items(base["config"]["datasets"], base["config"]["with_planted"])[0]}
    pb = {it["id"]: it for it in base["per_item"]}
    out = []
    for it in rep["per_item"]:
        b = pb[it["id"]]
        for m in ("recall@5", "section_recall@5"):
            if m in it["scores"] and it["scores"][m] != b["scores"][m]:
                src = items[it["id"]]
                secs = None if m == "recall@5" else set(src.expected_sections)
                out.append({
                    "id": it["id"], "metric": m, "direction": "C gained" if it["scores"][m] > b["scores"][m] else "C lost",
                    "hazards": list(src.hazards), "query": src.query, "relevant_docs": list(src.relevant_docs),
                    "expected_sections": [list(s) for s in src.expected_sections],
                    "rank_b": _rank(b["retrieved"], set(src.relevant_docs), secs),
                    "rank_c": _rank(it["retrieved"], set(src.relevant_docs), secs),
                    "c_top5": it["retrieved"][:5], "b_top5": b["retrieved"][:5],
                })
    return out


def fuse_sim(base: dict[str, Any], rep: dict[str, Any], rrf_k: int = 60) -> dict[str, Any]:
    """Fused report-like dict (per_item, metrics, breakdowns.hazard) from B and C@N=k."""
    corpus = C.load_corpus(base["config"]["with_planted"])
    items = {it.id: it for it in C.load_items(base["config"]["datasets"], base["config"]["with_planted"])[0]}
    pc = {it["id"]: it for it in rep["per_item"]}
    results = []
    for b in base["per_item"]:
        bl, cl = b["retrieved"], pc[b["id"]]["retrieved"]
        assert sorted(bl) == sorted(cl), f"{b['id']}: C top-k is not a permutation of B top-k (N != k?)"
        free = list(range(len(bl)))
        rank_c: dict[int, int] = {}
        for rc, key in enumerate(cl, 1):  # duplicate keys (two chunks of one section) matched in order
            j = next(j for j in free if bl[j] == key)
            free.remove(j)
            rank_c[j] = rc
        order = sorted(range(len(bl)), key=lambda j: (-(1 / (rrf_k + j + 1) + 1 / (rrf_k + rank_c[j])), j))
        chunks = [RetrievedChunk(f"sim{j}", bl[j].partition("::")[0], bl[j].partition("::")[2], 0.0) for j in order]
        results.append(M.score_item(items[b["id"]], chunks, corpus))
    agg = M.aggregate(results, 20261222)
    per_item = [{"id": r.item.id, "kind": r.item.kind, "persona": r.item.persona, "scores": r.scores,
                 "retrieved": [f"{c.doc_id}::{c.section}" for c in r.retrieved]} for r in results]
    return {"system": f"sim-rrf({base['system']}, {rep['system']})", "git_sha": rep["git_sha"],
            "config": base["config"], "per_item": per_item, "metrics": agg,
            "breakdowns": {"hazard": M.breakdown(results, 20261222, "hazard")}}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", type=Path, required=True)
    ap.add_argument("--runs", type=Path, nargs="+", required=True)
    ap.add_argument("--json-out", type=Path)
    ap.add_argument("--flips", type=Path, nargs="*", default=[])
    ap.add_argument("--fuse-sim", type=Path)
    a = ap.parse_args()
    base = json.loads(a.base.read_text())
    if a.fuse_sim:
        sim = fuse_sim(base, json.loads(a.fuse_sim.read_text()))
        cmp = compare(base, sim)
        print(f"{sim['system']}: leaks={sim['metrics']['leak_chunks']} para_sec="
              f"{sim['breakdowns']['hazard']['paraphrase_only']['section_recall@5']['mean']:.3f}")
        for g in GROUPS:
            for m in METRICS:
                e = cmp["groups"][g][m]
                print(f"    {g:26s} {m:17s} B={e['a_mean']:.3f} sim={e['b_mean']:.3f} d={e['diff_mean']:+.3f} "
                      f"CI{e['ci95']} +/-={e.get('b_only', '-')}/{e.get('a_only', '-')} p={e.get('mcnemar_p', '-')}")
        if a.json_out is None:
            return 0
    res = summarise(base, [json.loads(p.read_text()) for p in a.runs])
    res["flips"] = {str(p): flips(base, json.loads(p.read_text())) for p in a.flips}
    res["reports"] = {"base": str(a.base), "runs": [str(p) for p in a.runs]}
    if a.json_out:
        a.json_out.write_text(json.dumps(res, indent=1, sort_keys=True, default=str) + "\n", encoding="utf-8")
    for r in res["rows"]:
        print(f"{r['system']:60s} r@5={r['recall@5']:.3f} sec@5={r['section_recall@5']:.3f} mrr={r['mrr@10']:.3f} "
              f"r@10={r['recall@10']:.3f} para_sec={r['paraphrase_only_section_recall@5']:.3f} "
              f"p50={r['p50_ms']:.0f} p95={r['p95_ms']:.0f} rss={r['peak_rss_mb']} leaks={r['leaks']}")
        for g, ms in r.get("vs_base", {}).items():
            for m, e in ms.items():
                print(f"    {g:26s} {m:17s} d={e['diff_mean']:+.3f} CI{e['ci95']} "
                      f"C+/C-={e.get('b_only', '-')}/{e.get('a_only', '-')} p={e.get('mcnemar_p', '-')}")
    for p, fl in res["flips"].items():
        print(f"\n## flips {p}")
        for f in fl:
            print(json.dumps(f, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
