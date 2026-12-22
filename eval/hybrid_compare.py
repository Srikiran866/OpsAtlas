"""Paired comparison of two eval reports on the same items: B - A (T-019, tester).

    python -I eval/hybrid_compare.py --a eval/reports/<A>.json --b eval/reports/<B>.json \
        [--json-out eval/reports/step2-hybrid-compare.json]

Paired bootstrap (same resample indices for both systems) of the per-item difference B - A,
2000 resamples, seed fixed per metric/group, overall and per hazard. Also an exact two-sided sign
test (McNemar exact) on the discordant items of each binary metric, and the list of items that
flipped. Pure reader: no DB, no model.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import zlib
from pathlib import Path
from typing import Any

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from eval import corpus as C  # noqa: E402

SEED = 20261222
RESAMPLES = 2000
METRICS = ("recall@5", "section_recall@5", "mrr@10")


def paired(diff: list[float], name: str) -> dict[str, Any]:
    x = np.asarray(diff, dtype=float)
    rng = np.random.default_rng(SEED + zlib.crc32(name.encode()))
    idx = rng.integers(0, len(x), size=(RESAMPLES, len(x)))
    means = x[idx].mean(axis=1)
    lo, hi = float(np.percentile(means, 2.5)), float(np.percentile(means, 97.5))
    return {"n": len(x), "diff_mean": round(float(x.mean()), 4), "ci95": [round(lo, 4), round(hi, 4)],
            "excludes_0": bool(lo > 0 or hi < 0), "share_resamples_b_better": round(float((means > 0).mean()), 4)}


def mcnemar_exact(b_only: int, a_only: int) -> float:
    n = b_only + a_only
    if n == 0:
        return 1.0
    m = min(b_only, a_only)
    p = sum(math.comb(n, i) for i in range(m + 1)) / 2**n
    return round(min(1.0, 2 * p), 4)


def compare(a: dict[str, Any], b: dict[str, Any]) -> dict[str, Any]:
    pa = {it["id"]: it for it in a["per_item"]}
    pb = {it["id"]: it for it in b["per_item"]}
    assert set(pa) == set(pb), "reports cover different items"
    items = {it.id: it for it in C.load_items(a["config"]["datasets"], a["config"]["with_planted"])[0]}
    groups: dict[str, list[str]] = {"overall": sorted(pa)}
    for i in sorted(pa):  # an item counts in each of its hazards (same rule as metrics.breakdown)
        for h in items[i].hazards:
            groups.setdefault(f"hazard={h}", []).append(i)
    out: dict[str, Any] = {"a": a["system"], "b": b["system"], "a_sha": a["git_sha"], "b_sha": b["git_sha"],
                           "leaks": {"a": a["metrics"]["leak_chunks"], "b": b["metrics"]["leak_chunks"]},
                           "groups": {}, "flips": {}}
    for g, ids in groups.items():
        gout: dict[str, Any] = {}
        for m in METRICS:
            ids_m = [i for i in ids if m in pa[i]["scores"]]
            if not ids_m:
                continue
            xa = [pa[i]["scores"][m] for i in ids_m]
            xb = [pb[i]["scores"][m] for i in ids_m]
            e = paired([y - x for x, y in zip(xa, xb)], f"{g}:{m}")
            e.update(a_mean=round(sum(xa) / len(xa), 4), b_mean=round(sum(xb) / len(xb), 4))
            if m != "mrr@10":
                bo = [i for i in ids_m if pb[i]["scores"][m] > pa[i]["scores"][m]]
                ao = [i for i in ids_m if pa[i]["scores"][m] > pb[i]["scores"][m]]
                e.update(b_only=len(bo), a_only=len(ao), mcnemar_p=mcnemar_exact(len(bo), len(ao)))
                if g == "overall" or g.startswith("hazard=paraphrase") or g.startswith("hazard=exact"):
                    out["flips"][f"{g}:{m}"] = [
                        {"id": i, "direction": "B gained" if i in bo else "B lost", "query": items[i].query,
                         "persona": items[i].persona, "expected_sections": items[i].expected_sections,
                         "a_top5": pa[i]["retrieved"][:5], "b_top5": pb[i]["retrieved"][:5]}
                        for i in bo + ao]
            gout[m] = e
        out["groups"][g] = gout
    return out


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--a", type=Path, required=True)
    ap.add_argument("--b", type=Path, required=True)
    ap.add_argument("--json-out", type=Path)
    args = ap.parse_args()
    res = compare(json.loads(args.a.read_text()), json.loads(args.b.read_text()))
    res["a_report"], res["b_report"] = str(args.a), str(args.b)
    txt = json.dumps(res, indent=1, sort_keys=True, default=str)
    if args.json_out:
        args.json_out.write_text(txt + "\n", encoding="utf-8")
    for g, ms in res["groups"].items():
        for m, e in ms.items():
            print(f"{g:40s} {m:18s} n={e['n']:3d} A={e['a_mean']:.3f} B={e['b_mean']:.3f} "
                  f"B-A={e['diff_mean']:+.3f} CI{e['ci95']} b_only={e.get('b_only', '-')} "
                  f"a_only={e.get('a_only', '-')} p={e.get('mcnemar_p', '-')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
