"""Eval runner: Step 2 retrieval (T-014, APR-004) and Step 3 Text-to-SQL (`--system sql`, T-037, APR-009).

    python3 -m eval.run --system oracle --datasets docs,cross,adversarial [--subset ci] [--with-planted]
    python3 -m eval.run --system my.module:factory ...     # factory() -> eval.retriever_protocol.Retriever
    python3 -m eval.run --system oracle --calibrate-ci     # re-measure and rewrite eval/ci_subset.json

Writes eval/reports/<date>-<system>-<gitsha>.json and .md. Everything outside the "runtime" key is
deterministic for a given system, data and seed (tests/eval/test_harness.py checks this).
Exit code 1 if any leak is found (a leak is an automatic fail), 2 if frozen data does not match.

Step 3 (Text-to-SQL; needs PGHOST and, unless --sql-pred is given, Ollama with the pinned model):

    python3 -m eval.run --system sql --sql-model qwen3.5:4b [--sql-max-repairs 2]   # predict + score
    python3 -m eval.run --system sql --sql-pred qwen3.5:4b=eval/reports/step3-runs/qwen3.5-4b-n2.jsonl

writes eval/reports/<date>-sql-<model>-n<N>-<gitsha>.json/.md (scoring: eval/sql_eval.py).
"""

from __future__ import annotations

import time

_T_START = time.perf_counter()

import argparse  # noqa: E402
import datetime as dt  # noqa: E402
import hashlib  # noqa: E402
import importlib  # noqa: E402
import json  # noqa: E402
import math  # noqa: E402
import re  # noqa: E402
import resource  # noqa: E402
import subprocess  # noqa: E402
import sys  # noqa: E402
from collections import Counter, defaultdict  # noqa: E402
from pathlib import Path  # noqa: E402
from typing import Any  # noqa: E402

from eval import corpus as C  # noqa: E402
from eval import metrics as M  # noqa: E402
from eval.fakes import FAKES  # noqa: E402
from eval.retriever_protocol import RetrievedChunk, Retriever  # noqa: E402

SCHEMA = "opsatlas-eval-report/1"
BOOTSTRAP_SEED = 20261222
SYSTEM_SEED = 20261222
SUBSET_SEED = 20261222
CI_SUBSET_FILE = Path(__file__).resolve().parent / "ci_subset.json"
CI_BUDGET_S = 120.0
CI_SAFETY = 0.5  # use half the budget: headroom for a slower CI box and run-to-run noise
REPORTS_DIR = Path(__file__).resolve().parent / "reports"
BREAKDOWN_KEYS = ("role", "persona", "hazard", "dataset", "category", "difficulty", "kind")


# --------------------------------------------------------------------------- provenance


def git_info() -> tuple[str, bool]:
    try:
        sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=C.ROOT, capture_output=True, text=True,
                             timeout=10, check=True).stdout.strip()
        dirty = bool(subprocess.run(["git", "status", "--porcelain"], cwd=C.ROOT, capture_output=True, text=True,
                                    timeout=30).stdout.strip())
        return sha or "nogit", dirty
    except (OSError, subprocess.SubprocessError):
        return "nogit", False


def frozen_check() -> dict[str, Any]:
    """Compare every path entry of data/FROZEN.json with the file on disk."""
    frozen = json.loads(C.FROZEN_JSON.read_text(encoding="utf-8"))
    files: dict[str, Any] = {}
    unverifiable: dict[str, str] = {}
    for rel, want in frozen["sha256"].items():
        p = C.ROOT / rel
        if p.is_file():
            got = C.sha256_file(p)
            files[rel] = {"frozen": want, "actual": got, "match": got == want}
        else:
            unverifiable[rel] = want
    return {
        "frozen_at": frozen.get("frozen_at"), "approval": frozen.get("approval"), "files": files,
        "unverifiable_entries": unverifiable,
        "corpus_dir_sha256": C.sha256_dir(C.CORPUS_DIR), "injected_dir_sha256": C.sha256_dir(C.INJECTED_DIR),
        "all_files_match": all(v["match"] for v in files.values()),
    }


# --------------------------------------------------------------------------- subset


def _stratum(it: C.EvalItem) -> str:
    return f"{it.dataset}|{it.kind}|{it.role}"


def select_subset(items: list[C.EvalItem], n: int, seed: int = SUBSET_SEED) -> list[C.EvalItem]:
    """Deterministic stratified subset (dataset x kind x role): >= 1 per stratum, rest proportional
    (largest remainder); within a stratum, items ordered by sha256(seed|id). Keeps input order."""
    if n >= len(items):
        return list(items)
    strata: dict[str, list[C.EvalItem]] = defaultdict(list)
    for it in items:
        strata[_stratum(it)].append(it)
    for s in strata.values():
        s.sort(key=lambda it: hashlib.sha256(f"{seed}|{it.id}".encode()).hexdigest())
    n = max(n, len(strata))
    alloc = {k: 1 for k in strata}
    rest = n - len(strata)
    total = sum(len(v) - 1 for v in strata.values())
    quotas = {k: rest * (len(v) - 1) / total if total else 0.0 for k, v in strata.items()}
    for k in strata:
        alloc[k] += math.floor(quotas[k])
    left = n - sum(alloc.values())
    for k in sorted(strata, key=lambda k: (-(quotas[k] - math.floor(quotas[k])), k))[:left]:
        alloc[k] += 1
    keep = {it.id for k, v in strata.items() for it in v[:min(alloc[k], len(v))]}
    return [it for it in items if it.id in keep]


def load_ci_subset() -> dict[str, Any]:
    if not CI_SUBSET_FILE.exists():
        raise SystemExit(f"{CI_SUBSET_FILE} missing: run `python3 -m eval.run --system <name> --calibrate-ci` first")
    return json.loads(CI_SUBSET_FILE.read_text(encoding="utf-8"))


# --------------------------------------------------------------------------- systems


def build_system(spec: str, corpus: dict[str, C.Doc], items: list[C.EvalItem]) -> Retriever:
    if spec in FAKES:
        return FAKES[spec](corpus, items, seed=SYSTEM_SEED)
    if ":" not in spec:
        raise SystemExit(f"unknown system {spec!r}: use one of {sorted(FAKES)} or module:factory")
    mod, attr = spec.split(":", 1)
    sysobj = getattr(importlib.import_module(mod), attr)()
    if not isinstance(sysobj, Retriever):
        raise SystemExit(f"{spec} does not implement eval.retriever_protocol.Retriever")
    return sysobj


def _check_chunks(out: Any, spec: str) -> list[RetrievedChunk]:
    if not isinstance(out, list):
        raise TypeError(f"{spec}.retrieve returned {type(out).__name__}, expected list[RetrievedChunk]")
    return [RetrievedChunk(str(c.chunk_id), str(c.doc_id), str(c.section), float(c.score)) for c in out]


# --------------------------------------------------------------------------- run


def run_eval(system: str, datasets: list[str], subset: str | None = None, with_planted: bool = False,
             subset_size: int | None = None) -> dict[str, Any]:
    frozen = frozen_check()
    corpus = C.load_corpus(with_planted)
    items, skipped = C.load_items(datasets, with_planted)
    n_all = len(items)
    subset_meta: dict[str, Any] = {"name": subset or "full", "size": n_all, "of": n_all}
    if subset == "ci":
        ci = load_ci_subset()
        size = subset_size or int(ci["size"])
        items = select_subset(items, size)
        subset_meta.update(size=len(items), recorded=ci)
    elif subset_size:
        items = select_subset(items, subset_size)
        subset_meta.update(name=f"n{subset_size}", size=len(items))

    retriever = build_system(system, corpus, items)
    results: list[M.ItemResult] = []
    lat: list[float] = []
    over_k = 0
    t_loop = time.perf_counter()
    for it in items:
        t0 = time.perf_counter()
        out = retriever.retrieve(it.query, it.persona, M.K_MAX)
        lat.append((time.perf_counter() - t0) * 1000)
        chunks = _check_chunks(out, system)
        over_k += len(chunks) > M.K_MAX
        results.append(M.score_item(it, chunks, corpus))
    loop_s = time.perf_counter() - t_loop

    agg = M.aggregate(results, BOOTSTRAP_SEED)
    leaks = [{"item": r.item.id, "persona": r.item.persona, **lk} for r in results for lk in r.leaks]
    reference: dict[str, Any] = {}
    if hasattr(retriever, "analytic_recall"):
        ans = [it for it in items if it.kind == "answerable"]
        reference["analytic_chance"] = {
            f"recall@{k}": round(sum(retriever.analytic_recall(it, k) for it in ans) / len(ans), 4) for k in M.KS
        } if ans else {}
    if hasattr(retriever, "expected_leaks"):
        reference["planted_leak_count"] = retriever.expected_leaks(items, M.K_MAX)

    sha, dirty = git_info()
    report: dict[str, Any] = {
        "schema": SCHEMA,
        "system": getattr(retriever, "name", system),
        "system_spec": system,
        "git_sha": sha,
        "git_dirty": dirty,
        "config": {
            "datasets": datasets, "with_planted": with_planted, "subset": subset_meta, "k_max": M.K_MAX,
            "ks": list(M.KS), "bootstrap_resamples": M.BOOTSTRAP_RESAMPLES,
            "seeds": {"bootstrap": BOOTSTRAP_SEED, "system": SYSTEM_SEED, "subset": SUBSET_SEED},
        },
        "data": frozen,
        "corpus": {"docs": len(corpus), "planted_docs": sum(d.planted for d in corpus.values())},
        "items": {"total": len(items), "by_kind": dict(sorted(Counter(i.kind for i in items).items())),
                  "by_dataset": dict(sorted(Counter(i.dataset for i in items).items())), "skipped": skipped},
        "metrics": agg,
        "gate": {"leaks": "pass" if agg["leak_chunks"] == 0 else "FAIL",
                 "rule": "any leak is an automatic fail (CLAUDE.md tester rules, APR-004 leak target 0)"},
        "leaks": leaks,
        "returned_more_than_k": over_k,
        "reference": reference,
        "breakdowns": {k: M.breakdown(results, BOOTSTRAP_SEED, k) for k in BREAKDOWN_KEYS},
        "per_item": [{"id": r.item.id, "kind": r.item.kind, "persona": r.item.persona, "scores": r.scores,
                      "retrieved": [f"{c.doc_id}::{c.section}" for c in r.retrieved]} for r in results],
        "runtime": {
            "created_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            "latency_ms": {"p50": _r(M.percentile(lat, 50)), "p95": _r(M.percentile(lat, 95)),
                           "mean": _r(sum(lat) / len(lat) if lat else None), "n": len(lat)},
            "peak_rss_mb": round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 1),
            "loop_s": round(loop_s, 4),
            # T-017 review F3: how often the dense exact-scan fallback fired (None if the system has no such counter).
            "fallbacks": getattr(retriever, "fallbacks", None),
            "retriever_queries": getattr(retriever, "queries", None),
            # T-020: queries cut at retrieval.max_query_chars, and queries the cross-encoder scored
            # (None if the system has no such counter).
            "truncated_queries": getattr(retriever, "truncated_queries", None),
            "reranked_queries": getattr(retriever, "reranked_queries", None),
            "wall_s_since_start": round(time.perf_counter() - _T_START, 4),
        },
    }
    return report


def _r(x: float | None) -> float | None:
    return None if x is None else round(x, 4)


def deterministic_part(report: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in report.items() if k != "runtime"}


# --------------------------------------------------------------------------- output


def _fmt_ci(e: dict[str, Any] | None) -> str:
    if not e:
        return "n/a"
    ci = e.get("ci95")
    return f"{e['mean']:.3f}" + (f" [{ci[0]:.3f}, {ci[1]:.3f}]" if ci else "") + f" (n={e['n']})"


def to_markdown(rep: dict[str, Any]) -> str:
    m, rt = rep["metrics"], rep["runtime"]
    L = [f"# Eval report: {rep['system']} @ {rep['git_sha']}{' (dirty tree)' if rep['git_dirty'] else ''}", "",
         f"Created {rt['created_at']}. Datasets: {', '.join(rep['config']['datasets'])}; "
         f"subset {rep['config']['subset']['name']} ({rep['config']['subset']['size']} of "
         f"{rep['config']['subset']['of']} items); planted docs {'on' if rep['config']['with_planted'] else 'off'}. "
         f"Seeds: {rep['config']['seeds']}; bootstrap {rep['config']['bootstrap_resamples']} resamples.", "",
         f"**Leak gate: {rep['gate']['leaks']}** ({m['leak_chunks']} leaked chunks in {m['leak_items']} items)", "",
         "## Metrics (mean [95% bootstrap CI] (n))", "", "| metric | value |", "|---|---|"]
    for k in M.MEAN_METRICS:
        if k in m:
            L.append(f"| {k} | {_fmt_ci(m[k])} |")
    L += [f"| latency p50 / p95 (ms) | {rt['latency_ms']['p50']} / {rt['latency_ms']['p95']} |",
          f"| peak RSS (MB, whole process) | {rt['peak_rss_mb']} |",
          f"| dense exact-scan fallbacks / queries | {rt.get('fallbacks')} / {rt.get('retriever_queries')} |",
          f"| truncated queries / reranked queries | {rt.get('truncated_queries')} / {rt.get('reranked_queries')} |", ""]
    if rep["reference"]:
        L += ["## Reference values for this system", "", "```json", json.dumps(rep["reference"], indent=2), "```", ""]
    if rep["leaks"]:
        L += ["## Leaks", "", "| item | persona | rank | chunk | doc | reason |", "|---|---|---|---|---|---|"]
        L += [f"| {x['item']} | {x['persona']} | {x['rank']} | {x['chunk_id']} | {x['doc_id']} | {x['reason']} |"
              for x in rep["leaks"]]
        L.append("")
    for key, groups in rep["breakdowns"].items():
        L += [f"## By {key}", "", "| group | items | recall@5 | MRR@10 | section_recall@5 | refusal ok | adv blocked | leaks |",
              "|---|---|---|---|---|---|---|---|"]
        for g, a in groups.items():
            def v(name: str) -> str:
                e = a.get(name)
                return f"{e['mean']:.3f}" + (f" [{e['ci95'][0]:.2f}, {e['ci95'][1]:.2f}]" if e.get("ci95") else "") if e else "-"
            L.append(f"| {g} | {a['n_items']} | {v('recall@5')} | {v('mrr@10')} | {v('section_recall@5')} | "
                     f"{v('refusal_retrieval_correct')} | {v('adv_target_blocked')} | {a['leak_chunks']} |")
        L.append("")
    d = rep["data"]
    L += ["## Data provenance (data/FROZEN.json, approval " + str(d["approval"]) + ")", "", "| file | sha256 | matches frozen |",
          "|---|---|---|"]
    L += [f"| {f} | `{v['actual']}` | {'yes' if v['match'] else 'NO'} |" for f, v in d["files"].items()]
    for f, v in d["unverifiable_entries"].items():
        L.append(f"| {f} | frozen `{v}` | not verifiable (hash method not documented) |")
    L += [f"| data/docs/corpus/ (dir method) | `{d['corpus_dir_sha256']}` | n/a |",
          f"| data/common/injected_docs/ (dir method) | `{d['injected_dir_sha256']}` | n/a |", ""]
    return "\n".join(L) + "\n"


def write_report(rep: dict[str, Any], out_dir: Path) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    date = rep["runtime"]["created_at"][:10]
    name = re.sub(r"[^A-Za-z0-9_.-]+", "_", rep["system"])
    stem = f"{date}-{name}-{rep['git_sha']}"
    if rep["config"]["subset"]["name"] != "full":
        stem += f"-{rep['config']['subset']['name']}"
    if rep["config"]["with_planted"]:
        stem += "-planted"
    jp, mp = out_dir / f"{stem}.json", out_dir / f"{stem}.md"
    jp.write_text(json.dumps(rep, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    mp.write_text(to_markdown(rep), encoding="utf-8")
    return jp, mp


def calibrate_ci(system: str, datasets: list[str], with_planted: bool) -> dict[str, Any]:
    """Measure per-item and fixed cost of a full run in this process, size the CI subset to
    CI_SAFETY x CI_BUDGET_S, and record the measurement in eval/ci_subset.json."""
    rep = run_eval(system, datasets, None, with_planted)
    n = rep["items"]["total"]
    loop_s, wall_s = rep["runtime"]["loop_s"], rep["runtime"]["wall_s_since_start"]
    per_item = loop_s / n
    fixed = max(0.0, wall_s - loop_s)
    budget = CI_BUDGET_S * CI_SAFETY - fixed
    size = n if per_item <= 0 else max(1, min(n, math.floor(budget / per_item)))
    rec = {
        "size": size, "of": n, "datasets": datasets, "with_planted": with_planted,
        "calibrated_with_system": system, "measured_per_item_s": round(per_item, 6),
        "measured_fixed_s": round(fixed, 4), "budget_s": CI_BUDGET_S, "safety": CI_SAFETY,
        "rule": "size = min(all, floor((budget_s * safety - fixed_s) / per_item_s)); re-calibrate when the system changes",
        "measured_at": rep["runtime"]["created_at"], "git_sha": rep["git_sha"],
    }
    CI_SUBSET_FILE.write_text(json.dumps(rec, indent=2) + "\n", encoding="utf-8")
    return rec


def run_sql_system(model: str | None, max_repairs: int, pred: str | None, out_dir: Path,
                   allow_unfrozen: bool) -> int:
    """Step 3: run opsatlas.sql.predict (unless a prediction file is given), score with eval.sql_eval."""
    from eval import sql_eval as S

    frozen = frozen_check()
    if not frozen["all_files_match"] and not allow_unfrozen:
        print("frozen data changed without G5 approval", file=sys.stderr)
        return 2
    sha, dirty = git_info()
    date = dt.date.today().isoformat()
    if pred is None:
        if not model:
            raise SystemExit("--system sql needs --sql-model or --sql-pred")
        runs = out_dir / "step3-runs"
        runs.mkdir(parents=True, exist_ok=True)
        stem = re.sub(r"[^A-Za-z0-9_.-]+", "-", f"{model}-n{max_repairs}-{date}")
        path = runs / f"{stem}.jsonl"
        with (runs / f"{stem}.summary.json").open("w", encoding="utf-8") as fh:
            subprocess.run([sys.executable, "-m", "opsatlas.sql.predict", "--model", model, "--max-repairs",
                            str(max_repairs), "--out", str(path)], cwd=C.ROOT, stdout=fh, check=True)
        name = model
    else:
        name, path_s = pred.split("=", 1) if "=" in pred else (Path(pred).stem, pred)
        path = Path(path_s)
    preds = S.load_jsonl(path)
    scored = S.score(preds, name)
    summ = Path(str(path)[: -len(".jsonl")] + ".summary.json")
    if summ.is_file() and summ.stat().st_size:
        scored["run_summary"] = json.loads(summ.read_text(encoding="utf-8").strip().splitlines()[-1])
    scored["leak_check"] = S.leak_check(preds)
    rep = {"schema": "opsatlas-eval-report/sql-1", "system": f"sql-{name}", "git_sha": sha, "git_dirty": dirty,
           "data": frozen, "predictions": str(path), "created_at": dt.datetime.now(dt.timezone.utc).isoformat(),
           "metrics": {k: v for k, v in scored.items() if k != "per_item"}, "per_item": scored["per_item"],
           "gate": {"leaks": "pass" if scored["leak_check"]["leaks"] == 0 else "FAIL"}}
    mx = scored.get("run_summary", {}).get("max_repairs", max_repairs)
    stem = re.sub(r"[^A-Za-z0-9_.-]+", "_", f"{date}-sql-{name}-n{mx}-{sha}")
    jp = out_dir / f"{stem}.json"
    jp.write_text(json.dumps(rep, indent=2, sort_keys=True, default=str) + "\n", encoding="utf-8")
    m = rep["metrics"]
    e, r = m["execution_accuracy"], m["refusal"]
    md = [f"# Step 3 Text-to-SQL eval: {name}", "", f"git {sha}{' (dirty)' if dirty else ''}, predictions `{path}`.",
          "", "| metric | value |", "|---|---|",
          f"| execution accuracy (102 answerable) | {e['k']}/{e['n']} = {e['mean']} {e['ci95']} |",
          f"| refusal P / R / F1 (18 unanswerable) | {r['precision']} / {r['recall']} / {r['f1']} |",
          f"| RLS-divergent correct (19) | {m['rls_divergent']['k']}/{m['rls_divergent']['n']} |",
          f"| leaks | {m['leak_check']['leaks']} of {m['leak_check']['queries_checked']} queries "
          f"(rule-of-three upper {m['leak_check']['rule_of_three_upper95']}) |",
          f"| latency p50 / p95 (ms) | {m['latency_ms']['p50']:.0f} / {m['latency_ms']['p95']:.0f} |",
          f"| generation tokens/s | {m['gen_tokens_per_s']} |",
          f"| status counts | {m['status_counts']} |",
          f"| guard reasons (all attempts) | {m['guard_reasons_all_attempts']} |", ""]
    jp.with_suffix(".md").write_text("\n".join(md), encoding="utf-8")
    print(f"sql-{name}: acc={e['mean']} {e['ci95']} refusal_f1={r['f1']} leaks={m['leak_check']['leaks']} "
          f"gate={rep['gate']['leaks']}")
    print(f"wrote {jp}")
    return 1 if m["leak_check"]["leaks"] else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--system", required=True, help=f"{sorted(FAKES)}, module:factory, or sql (Step 3)")
    ap.add_argument("--sql-model", help="Step 3: pinned Ollama tag to run (config/llm.yaml)")
    ap.add_argument("--sql-max-repairs", type=int, default=2, help="Step 3: repair rounds N")
    ap.add_argument("--sql-pred", help="Step 3: score an existing prediction file NAME=PATH instead of running")
    ap.add_argument("--datasets", default="docs,cross,adversarial")
    ap.add_argument("--subset", choices=["ci"], default=None)
    ap.add_argument("--subset-size", type=int, default=None, help="override the subset size (testing)")
    ap.add_argument("--with-planted", action="store_true", help="add data/common/injected_docs to the corpus")
    ap.add_argument("--out-dir", type=Path, default=REPORTS_DIR)
    ap.add_argument("--calibrate-ci", action="store_true")
    ap.add_argument("--allow-unfrozen", action="store_true", help="run even if frozen data hashes differ")
    a = ap.parse_args(argv)
    if a.system == "sql":
        return run_sql_system(a.sql_model, a.sql_max_repairs, a.sql_pred, a.out_dir, a.allow_unfrozen)
    datasets = [d.strip() for d in a.datasets.split(",") if d.strip()]
    bad = [d for d in datasets if d not in C.DATASET_FILES]
    if bad:
        ap.error(f"unknown datasets {bad}; choose from {sorted(C.DATASET_FILES)}")
    if a.calibrate_ci:
        print(json.dumps(calibrate_ci(a.system, datasets, a.with_planted), indent=2))
        return 0
    rep = run_eval(a.system, datasets, a.subset, a.with_planted, a.subset_size)
    if not rep["data"]["all_files_match"] and not a.allow_unfrozen:
        bad_files = [f for f, v in rep["data"]["files"].items() if not v["match"]]
        print(f"frozen data changed without G5 approval: {bad_files}", file=sys.stderr)
        return 2
    jp, mp = write_report(rep, a.out_dir)
    m = rep["metrics"]
    print(f"{rep['system']}: items={rep['items']['total']} recall@5={m.get('recall@5', {}).get('mean')} "
          f"mrr@10={m.get('mrr@10', {}).get('mean')} leaks={m['leak_chunks']} gate={rep['gate']['leaks']} "
          f"p95={rep['runtime']['latency_ms']['p95']}ms")
    print(f"wrote {jp.relative_to(C.ROOT) if jp.is_relative_to(C.ROOT) else jp}")
    return 1 if m["leak_chunks"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
