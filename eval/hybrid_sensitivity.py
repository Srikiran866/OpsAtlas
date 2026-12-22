"""Sensitivity of the hybrid retriever to retrieval.rrf_k and leg depths (T-019, tester).

    PGHOST=/tmp/pg python -m eval.hybrid_sensitivity --model arctic-embed-s \
        --json-out eval/reports/step2-hybrid-sensitivity.json

The settings in config/thresholds.yaml (retrieval.*) were picked on the eval set itself, so this
reports the full grid (rrf_k x symmetric depth) to show whether the chosen point sits on a plateau
(flat result, low overfitting risk) or on a peak. One retriever (one model load) is reused; only the
fusion constant and the per-leg depths change between runs. Each run is a full eval.run.run_eval.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from eval import run as R
from opsatlas.retrieval.hybrid import HybridRetriever, make_hybrid

RRF_KS = (10, 30, 60, 100)
DEPTHS = (20, 50, 100)
_CURRENT: HybridRetriever | None = None


def current() -> HybridRetriever:
    """Factory used as the eval.run system spec; returns the shared, re-parameterised retriever."""
    assert _CURRENT is not None
    return _CURRENT


def _summary(rep: dict[str, Any]) -> dict[str, Any]:
    m, hz = rep["metrics"], rep["breakdowns"]["hazard"]
    para = hz.get("paraphrase_only", {})
    code = hz.get("exact_code_or_id", {})
    return {
        "recall@5": m["recall@5"]["mean"], "section_recall@5": m["section_recall@5"]["mean"],
        "mrr@10": m["mrr@10"]["mean"], "leak_chunks": m["leak_chunks"],
        "paraphrase_only.section_recall@5": para.get("section_recall@5", {}).get("mean"),
        "exact_code_or_id.section_recall@5": code.get("section_recall@5", {}).get("mean"),
        "p95_ms": rep["runtime"]["latency_ms"]["p95"],
        "per_item": {it["id"]: it["scores"] for it in rep["per_item"]},
    }


def main() -> int:
    global _CURRENT
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="arctic-embed-s")
    ap.add_argument("--datasets", default="docs,cross,adversarial")
    ap.add_argument("--json-out", type=Path)
    a = ap.parse_args()
    _CURRENT = make_hybrid(a.model)
    # Run as __main__, the system spec must resolve to THIS module object (same _CURRENT).
    sys.modules.setdefault("eval.hybrid_sensitivity", sys.modules[__name__])
    out: dict[str, Any] = {"model": a.model, "datasets": a.datasets, "grid": {}}
    for k in RRF_KS:
        for d in DEPTHS:
            _CURRENT.rrf_k, _CURRENT.dense_candidates, _CURRENT.keyword_candidates = k, d, d
            rep = R.run_eval("eval.hybrid_sensitivity:current", a.datasets.split(","))
            s = _summary(rep)
            out["grid"][f"{k}/{d}/{d}"] = s
            print(f"rrf_k={k:>3} depth={d:>3}: r@5={s['recall@5']:.4f} sec@5={s['section_recall@5']:.4f} "
                  f"mrr={s['mrr@10']:.4f} para_sec@5={s['paraphrase_only.section_recall@5']} "
                  f"code_sec@5={s['exact_code_or_id.section_recall@5']} leaks={s['leak_chunks']}", flush=True)
    out["git_sha"], out["git_dirty"] = R.git_info()
    if a.json_out:
        a.json_out.write_text(json.dumps(out, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


class DenseAtDepth:
    """Dense arctic retriever that fetches ``depth`` rows and keeps the top k: the dense leg exactly
    as the hybrid runs it (at LIMIT 50 the planner picks Seq Scan + Sort, i.e. exact search, while
    at LIMIT 10 it uses HNSW). Isolates the exact-vs-HNSW part of the B - A difference."""

    def __init__(self, depth: int = 50) -> None:
        from opsatlas.retrieval.dense import arctic_embed_s

        self._r = arctic_embed_s()
        self.depth = depth
        self.name = f"dense-arctic-embed-s-depth{depth}"

    @property
    def fallbacks(self) -> int:
        return self._r.fallbacks

    @property
    def queries(self) -> int:
        return self._r.queries

    def retrieve(self, query: str, persona: str, k: int) -> list[Any]:
        return self._r.retrieve(query, persona, max(k, self.depth))[:k]

    def close(self) -> None:
        self._r.close()


def dense_arctic_depth50() -> DenseAtDepth:
    return DenseAtDepth(50)
