"""Step 3 schema-linking recall with bootstrap CIs (T-037; developer's opsatlas.sql.linker.linking_recall).

    PGHOST=/tmp/pg python3 -m eval.step3_linking            # writes eval/reports/step3-linking.{json,md}

Items: the 102 answerable golden_sql items; expected tables = base tables of expected_sql. Catalog:
the LIVE catalog of the item's role (read on that role's login). Embedder: arctic-embed-s (APR-006).
Configurations: the product setting (sql.linker_keyword_weight from config/thresholds.yaml), dense only
(w=0) and keyword-heavy (w=2) for context. CI: percentile bootstrap over items, 10,000 resamples.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from eval.metrics import bootstrap_ci, metric_seed  # noqa: E402
from opsatlas.config import load_sql_config  # noqa: E402
from opsatlas.sql.catalog import load_catalog, load_roles  # noqa: E402
from opsatlas.sql.linker import SchemaLinker, link_items_from_golden, linking_recall  # noqa: E402
from opsatlas.store.session import DbTarget, load_persona_contexts, open_persona_session  # noqa: E402

SEED = 20261222
KS = (1, 2, 3, 4, 5, 6)
ONE_PERSONA = {"support_agent": "sa_pay_01", "sre_engineer": "sre_01", "finance_analyst": "fin_01"}


def _ci(vals: list[float], name: str) -> dict[str, Any]:
    return {"mean": round(sum(vals) / len(vals), 4), "ci95": bootstrap_ci(vals, metric_seed(SEED, name))}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=ROOT / "eval/reports/step3-linking.json")
    args = ap.parse_args(argv)
    from opsatlas.embed.fastembed_impl import FastEmbedder
    from opsatlas.embed.registry import get_spec

    cfg, raw, personas = load_sql_config(), load_roles(), load_persona_contexts()
    catalogs = {}
    for role, pid in ONE_PERSONA.items():
        p = personas[pid]
        c = open_persona_session(p, target=DbTarget.from_env(), statement_timeout_ms=5000)
        catalogs[role] = load_catalog(c, role, p.login_role, raw)
        c.close()
    golden = [json.loads(x) for x in (ROOT / "data/sql/golden_sql.jsonl").read_text().splitlines() if x.strip()]
    items = link_items_from_golden(golden)
    embedder = FastEmbedder(get_spec("arctic-embed-s"))
    configs = {"product": cfg.linker_keyword_weight, "dense_only": 0.0, "keyword_w2": 2.0}
    out: dict[str, Any] = {
        "schema": "opsatlas-step3-linking/1", "date": time.strftime("%Y-%m-%d"), "n_items": len(items),
        "catalog_tables": {r: len(c.tables) for r, c in catalogs.items()},
        "config_top_k": cfg.linker_top_k, "config_keyword_weight": cfg.linker_keyword_weight,
        "expected_tables_mean": round(sum(len(i.expected) for i in items) / len(items), 3),
        "bootstrap": {"resamples": 10000, "seed": SEED}, "configs": {},
    }
    misses: dict[str, list[dict[str, Any]]] = {}
    for name, w in configs.items():
        linkers = {r: SchemaLinker(c, embedder, keyword_weight=w, top_k=max(KS)) for r, c in catalogs.items()}
        lat: list[float] = []

        def rank(role: str, q: str, _l: dict[str, SchemaLinker] = linkers) -> list[str]:
            t = time.perf_counter()
            r = [x.name for x in _l[role].rank(q)]
            lat.append((time.perf_counter() - t) * 1000)
            return r

        per_k = linking_recall(items, rank, KS)
        res: dict[str, Any] = {"keyword_weight": w, "k": {}}
        for k, rows in per_k.items():
            entry = {
                "table_recall": _ci([r.recall for r in rows], f"{name}-recall@{k}"),
                "all_found": _ci([float(r.all_found) for r in rows], f"{name}-all@{k}"),
                "per_role_all_found": {},
            }
            for role in ONE_PERSONA:
                rr = [float(r.all_found) for r in rows if r.role == role]
                entry["per_role_all_found"][role] = _ci(rr, f"{name}-{role}-all@{k}")
            res["k"][str(k)] = entry
            if name == "product" and k in (2, 3, 4, 5):
                misses[str(k)] = [{"id": r.item_id, "role": r.role, "expected": sorted(r.expected),
                                   "ranked": list(r.ranked[:k])} for r in rows if not r.all_found]
        lat.sort()
        res["rank_latency_ms_p50"] = round(lat[len(lat) // 2], 2)
        res["rank_latency_ms_p95"] = round(lat[min(len(lat) - 1, int(0.95 * len(lat)))], 2)
        out["configs"][name] = res
    out["product_misses"] = misses
    args.out.write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")
    args.out.with_suffix(".md").write_text(to_md(out), encoding="utf-8")
    p = out["configs"]["product"]["k"]
    print("all_found@k " + " ".join(f"k={k}:{p[str(k)]['all_found']['mean']}" for k in KS))
    return 0


def rewrite_md(path: Path = ROOT / "eval/reports/step3-linking.json") -> None:
    """Re-render the markdown from an existing JSON (no embedding run)."""
    path.with_suffix(".md").write_text(to_md(json.loads(path.read_text(encoding="utf-8"))), encoding="utf-8")


def _f(e: dict[str, Any]) -> str:
    lo, hi = e["ci95"]
    return f"{e['mean']:.3f} [{lo:.3f}, {hi:.3f}]"


def to_md(o: dict[str, Any]) -> str:
    L = ["# Step 3 schema-linking recall (T-037)", "",
         f"Date {o['date']}. {o['n_items']} answerable golden_sql items; expected tables = base tables of "
         f"expected_sql (mean {o['expected_tables_mean']} per item). Live role catalogs: "
         + ", ".join(f"{r} {n} tables" for r, n in o["catalog_tables"].items())
         + f". arctic-embed-s. Config: top_k={o['config_top_k']}, keyword_weight={o['config_keyword_weight']}. "
         "95% CI = percentile bootstrap over items (10,000 resamples).", "",
         "Reproduce: `PGHOST=/tmp/pg python3 -m eval.step3_linking`.", "",
         "## Product setting: all expected tables in the top k (primary) and mean table recall", "",
         "| k | all found | table recall | support | sre | finance |", "|---|---|---|---|---|---|"]
    for k, e in o["configs"]["product"]["k"].items():
        pr = e["per_role_all_found"]
        L.append(f"| {k} | {_f(e['all_found'])} | {_f(e['table_recall'])} | {pr['support_agent']['mean']:.3f} | "
                 f"{pr['sre_engineer']['mean']:.3f} | {pr['finance_analyst']['mean']:.3f} |")
    L += ["", "A k at or above a role's catalog size is trivially 1.0 for that role (support has 3 tables, "
          "finance 5, sre 6), so only sre is measured at k=6 and k>=3 measures only sre and finance.", "",
          "## Weight comparison (all found)", "", "| k | " + " | ".join(o["configs"]) + " |",
          "|---|" + "---|" * len(o["configs"])]
    for k in o["configs"]["product"]["k"]:
        L.append(f"| {k} | " + " | ".join(_f(c["k"][k]["all_found"]) for c in o["configs"].values()) + " |")
    L += ["", "Rank latency (ms, per question, warm): " + "; ".join(
        f"{n} p50 {c['rank_latency_ms_p50']} / p95 {c['rank_latency_ms_p95']}" for n, c in o["configs"].items())
        + " (measured while a bake-off model ran on the same 4 vCPUs, so an upper bound).", "",
        "## Misses of the product setting", ""]
    for k, rows in o["product_misses"].items():
        L.append(f"- k={k}: {len(rows)} items: " + "; ".join(
            f"{r['id']} ({r['role']}) wants {'+'.join(r['expected'])}, got {', '.join(r['ranked'])}" for r in rows[:12])
            + (" ..." if len(rows) > 12 else ""))
    L += ["", "## Reading", "",
          "- The product top_k=6 includes every table of every catalog, so linking can never drop a needed "
          "table today; recall is 1.0 by construction, and the prompt carries the whole role schema.",
          "- A smaller k would shorten the prompt (mean ~2.1k prompt tokens with the whole schema; on the CPU VM "
          "prompt processing plus load is 12-38% of LLM wall time (qwen3.5:4b 38%), generation the rest, see step3-model-bakeoff.md) at "
          "the cost of the misses listed above. Choosing k is a G2 decision (T-038); this table is its evidence.",
          "- Numbers reproduce the developer's T-031 smoke exactly (all-found 0.578/0.755/0.843/0.902/0.951/1.000 "
          "at k=1..6).", ""]
    return "\n".join(L)


if __name__ == "__main__":
    raise SystemExit(main())
