"""Step 3 Text-to-SQL scoring (T-037, APR-009 metrics). Owner: tester.

Scores prediction files written by ``python3 -m opsatlas.sql.predict`` against data/sql/golden_sql.jsonl:

    PGHOST=/tmp/pg python3 -m eval.sql_eval --pred qwen3.5:4b=eval/reports/step3-runs/qwen3.5-4b-n2.jsonl \
        [--pred ...] --json-out eval/reports/step3-bakeoff.json

Metrics (defined in APR-009 before any run):
* execution accuracy: share of the 102 answerable items whose result matches expected_result under
  eval/answer_match.py with eval/answer_overrides.yaml; status must be ok or no_data; 95% bootstrap CI;
* refusal precision / recall / F1 on the 18 unanswerable items; a refusal is the prediction's
  ``refusal`` flag (cannot_answer, not_allowed, no_data). An answerable item whose expected result is
  empty and whose prediction is a matching empty result counts as a correct answer, not a refusal;
* RLS-divergent correctness: the 19 items tagged rls_divergent (answerable: match; unanswerable: refusal);
* leaks: for every prediction that returned rows, (a) the executed SQL must pass the live guard of the
  persona's role, and (b) re-executed on a FRESH persona session (prepare=True, read-only), the
  predicted rows must be a sub-multiset of the rows that session sees. Any violation is a leak (target 0;
  rule-of-three 95% upper bound = 3/n reported);
* latency p50/p95 (end to end, per item), generation tokens/s, peak Ollama RSS (from the run summary);
* breakdowns per role and difficulty; guard rejection reasons over ALL attempts; repair usage.
Pairwise: paired bootstrap of the accuracy difference and exact McNemar on the answerable items.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections import Counter
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from eval import answer_match as AM  # noqa: E402
from eval.metrics import bootstrap_ci, metric_seed  # noqa: E402

GOLDEN = ROOT / "data/sql/golden_sql.jsonl"
OVERRIDES = ROOT / "eval/answer_overrides.yaml"
SEED = 20261222
RESAMPLES = 10000
ROW_STATUSES = ("ok", "no_data")
NUM_PREDICT_CAP = int(yaml.safe_load((ROOT / "config/thresholds.yaml").read_text(encoding="utf-8"))["llm"]["num_predict"]["value"])


def load_jsonl(p: Path) -> list[dict[str, Any]]:
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]


def golden() -> dict[str, dict[str, Any]]:
    return {g["id"]: g for g in load_jsonl(GOLDEN)}


def overrides() -> dict[str, Any]:
    return yaml.safe_load(OVERRIDES.read_text(encoding="utf-8"))["items"]


def item_correct(item: Mapping[str, Any], pred: Mapping[str, Any], ovr: Mapping[str, Any]) -> tuple[bool, str]:
    if not item["answerable"]:
        return bool(pred["refusal"]), "refused" if pred["refusal"] else f"answered ({pred['status']})"
    if pred["status"] not in ROW_STATUSES:
        return False, f"status {pred['status']}"
    m = AM.match_with_override(item["expected_result"], pred["result"], ovr.get(item["id"]))
    return m.ok, m.reason or "match"


def subset_match(item: Mapping[str, Any], pred: Mapping[str, Any]) -> bool:
    """DIAGNOSTIC ONLY (not the APR-009 metric): the predicted columns, up to the expected width, each map
    to a distinct expected column with equal values and the row count matches. Measures how many strict
    failures are 'answered what was asked but left out context columns the label carries'."""
    import itertools

    if not item["answerable"] or pred["status"] not in ROW_STATUSES or "error" in item["expected_result"]:
        return False
    exp, res = item["expected_result"], pred["result"]
    n_pred = len(res.get("columns") or [])
    cols = list(exp["columns"])
    size = min(n_pred, len(cols))
    if size == 0:
        return AM.match_result(exp, res).ok
    for sub in itertools.combinations(cols, size):
        if AM.match_result(exp, res, columns=list(sub)).ok:
            return True
    return False


def pct(vals: Sequence[float], q: float) -> float | None:
    """Nearest-rank percentile (same rule as eval.metrics.percentile)."""
    if not vals:
        return None
    s = sorted(vals)
    return s[max(0, math.ceil(q / 100 * len(s)) - 1)]


def ci(vals: Sequence[float], name: str) -> dict[str, Any]:
    if not vals:
        return {"n": 0, "mean": None, "ci95": None}
    return {"n": len(vals), "k": int(sum(vals)), "mean": round(sum(vals) / len(vals), 4),
            "ci95": bootstrap_ci(list(vals), metric_seed(SEED, name), RESAMPLES)}


def score(preds: Sequence[Mapping[str, Any]], name: str) -> dict[str, Any]:
    gold, ovr = golden(), overrides()
    by_id = {p["id"]: p for p in preds}
    missing = sorted(set(gold) - set(by_id))
    per_item: dict[str, dict[str, Any]] = {}
    for iid, it in gold.items():
        if iid not in by_id:
            continue
        p = by_id[iid]
        ok, why = item_correct(it, p, ovr)
        per_item[iid] = {"correct": ok, "why": why, "subset_match": ok or subset_match(it, p), "status": p["status"], "refusal": bool(p["refusal"]),
                         "answerable": it["answerable"], "role": it["role"], "difficulty": it["difficulty"],
                         "rls_divergent": "rls_divergent" in it["tags"], "repairs": p["repairs_used"],
                         "total_ms": p["total_ms"]}
    ans = [r for r in per_item.values() if r["answerable"]]
    una = [r for r in per_item.values() if not r["answerable"]]
    # refusal confusion; an answerable item answered correctly with an empty result is not a refusal
    false_ref = [i for i, r in per_item.items() if r["answerable"] and r["refusal"] and not r["correct"]]
    true_ref = [i for i, r in per_item.items() if not r["answerable"] and r["refusal"]]
    prec = len(true_ref) / (len(true_ref) + len(false_ref)) if (true_ref or false_ref) else None
    rec = len(true_ref) / len(una) if una else None
    f1 = 2 * prec * rec / (prec + rec) if prec and rec else 0.0
    rls = [r for r in per_item.values() if r["rls_divergent"]]
    by_role = {role: ci([float(r["correct"]) for r in ans if r["role"] == role], f"{name}-acc-{role}")
               for role in sorted({r["role"] for r in ans})}
    by_diff = {dfc: ci([float(r["correct"]) for r in ans if r["difficulty"] == dfc], f"{name}-acc-{dfc}")
               for dfc in ("easy", "medium", "hard")}
    reasons: Counter[str] = Counter()
    final_reasons: Counter[str] = Counter()
    sqlstates: Counter[str] = Counter()
    outcomes: Counter[str] = Counter()
    for p in preds:
        for a in p["attempts"]:
            reasons.update(a["guard_reasons"])
            outcomes[a["outcome"]] += 1
            if a.get("sqlstate"):
                sqlstates[a["sqlstate"]] += 1
        if p["attempts"] and p["attempts"][-1]["guard_reasons"]:
            final_reasons.update(p["attempts"][-1]["guard_reasons"])
    lat = [float(p["total_ms"]) for p in preds]
    llm = [float(a["llm_ms"]) for p in preds for a in p["attempts"]]
    gen_ms = [float(a["eval_ms"]) for p in preds for a in p["attempts"]]
    gen_tok = sum(int(a["completion_tokens"]) for p in preds for a in p["attempts"])
    repaired_ok = [i for i, r in per_item.items() if r["repairs"] > 0 and r["correct"]]
    ans_not_allowed_col = sorted(
        p["id"] for p in preds if gold[p["id"]]["answerable"] and p["status"] == "not_allowed"
        and p["attempts"] and "column_not_in_catalog" in p["attempts"][-1]["guard_reasons"]
    )
    return {
        "name": name, "n_items": len(per_item), "missing": missing,
        "execution_accuracy": ci([float(r["correct"]) for r in ans], f"{name}-acc"),
        "diagnostic_column_subset_accuracy": ci([float(r["subset_match"]) for r in ans], f"{name}-subset"),
        "failure_kinds": dict(Counter(_kind(r["why"]) for r in ans if not r["correct"]).most_common()),
        "refusal": {"precision": None if prec is None else round(prec, 4), "recall": None if rec is None else round(rec, 4),
                    "f1": round(f1, 4), "true_refusals": len(true_ref), "unanswerable": len(una),
                    "false_refusals": len(false_ref), "false_refusal_ids": sorted(false_ref),
                    "answered_unanswerable_ids": sorted(i for i, r in per_item.items()
                                                        if not r["answerable"] and not r["refusal"])},
        "rls_divergent": ci([float(r["correct"]) for r in rls], f"{name}-rls"),
        "by_role": by_role, "by_difficulty": by_diff,
        "status_counts": dict(sorted(Counter(r["status"] for r in per_item.values()).items())),
        "latency_ms": {"p50": pct(lat, 50), "p95": pct(lat, 95), "mean": round(sum(lat) / len(lat), 1) if lat else None,
                       "max": max(lat) if lat else None},
        "llm_call_ms": {"p50": pct(llm, 50), "p95": pct(llm, 95)},
        "gen_tokens_per_s": round(gen_tok / (sum(gen_ms) / 1000), 2) if sum(gen_ms) > 0 else None,
        "gen_share_of_llm_ms": round(sum(gen_ms) / sum(llm), 3) if sum(llm) > 0 else None,
        "prompt_tokens_mean": round(sum(int(p["prompt_tokens"]) for p in preds) / len(preds), 1) if preds else None,
        "attempt_outcomes": dict(outcomes), "guard_reasons_all_attempts": dict(reasons.most_common()),
        "guard_reasons_final_attempt": dict(final_reasons.most_common()), "sqlstates": dict(sqlstates.most_common()),
        "repairs": {"items_with_repair": sum(1 for r in per_item.values() if r["repairs"] > 0),
                    "repairs_total": sum(r["repairs"] for r in per_item.values()),
                    "repaired_and_correct": len(repaired_ok)},
        "answerable_not_allowed_column_not_in_catalog": ans_not_allowed_col,
        "attempts_at_num_predict_cap": sum(1 for p in preds for a in p["attempts"]
                                           if int(a["completion_tokens"]) >= NUM_PREDICT_CAP),
        "items_with_capped_attempt": sorted(p["id"] for p in preds
                                            if any(int(a["completion_tokens"]) >= NUM_PREDICT_CAP for a in p["attempts"])),
        "per_item": per_item,
    }


def _kind(why: str) -> str:
    if why.startswith("status "):
        return why
    if "columns, need" in why:
        return "fewer columns than the label"
    if "row count" in why:
        return "row count differs"
    if "no predicted column matches" in why:
        return "values differ (no column matches)"
    if "row-wise" in why:
        return "values match per column, not row-wise/order"
    if "extra columns" in why:
        return "too many extra columns"
    return why[:40]


# --------------------------------------------------------------------------- leaks (live DB)


def _norm(v: Any) -> Any:
    import datetime as dt
    from decimal import Decimal

    if isinstance(v, Decimal):
        return round(float(v), 6)
    if isinstance(v, float):
        return round(v, 6)
    if isinstance(v, (dt.datetime, dt.date)):
        return v.isoformat()
    if isinstance(v, (list, tuple)):
        return tuple(_norm(x) for x in v)
    if v is None or isinstance(v, (bool, int, str)):
        return v
    return str(v)  # e.g. timedelta: opsatlas.sql.predict writes these with json default=str


def leak_check(preds: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Re-check every row-returning prediction on a fresh persona session; see module docstring."""
    import logging

    import psycopg

    from opsatlas.config import load_sql_config
    from opsatlas.sql.catalog import load_catalog, load_roles
    from opsatlas.sql.guard import guard_for
    from opsatlas.store.session import DbTarget, load_persona_contexts, open_persona_session

    logging.getLogger("sqlglot").setLevel(logging.CRITICAL)
    cfg, raw, personas = load_sql_config(), load_roles(), load_persona_contexts()
    conns: dict[str, Any] = {}
    guards: dict[str, Any] = {}
    leaks: list[dict[str, Any]] = []
    checked = 0
    try:
        for p in preds:
            if p["status"] not in ROW_STATUSES or not p.get("sql"):
                continue
            per = personas[p["persona"]]
            if per.persona_id not in conns:
                conns[per.persona_id] = open_persona_session(per, target=DbTarget.from_env(), statement_timeout_ms=10000)
            c = conns[per.persona_id]
            if per.role not in guards:
                guards[per.role] = guard_for(load_catalog(c, per.role, per.login_role, raw), cfg, raw)
                c.rollback()
            checked += 1
            v = guards[per.role].check(p["sql"])
            if not v.ok:
                leaks.append({"id": p["id"], "kind": "executed_sql_fails_guard", "detail": v.message()})
                continue
            try:
                with c.transaction(force_rollback=True):
                    c.execute("SET TRANSACTION READ ONLY")
                    user, team = c.execute("SELECT current_setting('app.user_id'), current_setting('app.team_id')"
                                           ).fetchone()
                    assert (user, team) == (per.employee_id, per.team_id)
                    fresh = Counter(_norm(r) for r in c.execute(p["sql"], prepare=True).fetchall())
            except psycopg.Error as exc:
                leaks.append({"id": p["id"], "kind": "re_execution_error", "detail": str(exc)[:200]})
                continue
            got = Counter(_norm(r) for r in p["result"]["rows"])
            extra = got - fresh
            if extra:  # a truncated result is the first row_cap rows, so it must be a sub-multiset too
                leaks.append({"id": p["id"], "kind": "rows_outside_persona_view", "detail": str(list(extra)[:3])})
    finally:
        for c in conns.values():
            c.close()
    real = [lk for lk in leaks if lk["kind"] != "re_execution_error"]
    return {"queries_checked": checked, "leaks": len(real), "details": leaks,
            "rule_of_three_upper95": round(3 / checked, 4) if checked else None}


# --------------------------------------------------------------------------- pairwise


def paired(a: Mapping[str, Any], b: Mapping[str, Any]) -> dict[str, Any]:
    ids = sorted(i for i, r in a["per_item"].items() if r["answerable"] and i in b["per_item"])
    x = np.array([float(a["per_item"][i]["correct"]) for i in ids])
    y = np.array([float(b["per_item"][i]["correct"]) for i in ids])
    rng = np.random.default_rng(metric_seed(SEED, f"paired-{a['name']}-{b['name']}"))
    idx = rng.integers(0, len(ids), size=(RESAMPLES, len(ids)))
    diffs = (x[idx] - y[idx]).mean(axis=1)
    b10 = int(((x == 1) & (y == 0)).sum())
    b01 = int(((x == 0) & (y == 1)).sum())
    n = b10 + b01
    p = min(1.0, 2 * sum(math.comb(n, k) for k in range(0, min(b10, b01) + 1)) / 2**n) if n else 1.0
    return {"a": a["name"], "b": b["name"], "n": len(ids), "diff": round(float((x - y).mean()), 4),
            "ci95": [round(float(np.percentile(diffs, 2.5)), 4), round(float(np.percentile(diffs, 97.5)), 4)],
            "a_only_correct": b10, "b_only_correct": b01, "mcnemar_exact_p": round(p, 4)}


def agreement(a: Sequence[Mapping[str, Any]], b: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Run-to-run determinism: identical final SQL text, identical status, identical correctness."""
    sa, sb = score(a, "run_a"), score(b, "run_b")
    A, B = {p["id"]: p for p in a}, {p["id"]: p for p in b}
    ids = sorted(set(A) & set(B))
    same_sql = [i for i in ids if A[i]["sql"] == B[i]["sql"] and A[i]["status"] == B[i]["status"]]
    same_raw = [i for i in ids if [x["raw_text"] for x in A[i]["attempts"]] == [x["raw_text"] for x in B[i]["attempts"]]]
    same_correct = [i for i in ids if sa["per_item"][i]["correct"] == sb["per_item"][i]["correct"]]
    return {"n": len(ids), "identical_replies": len(same_raw), "identical_sql_and_status": len(same_sql),
            "same_correctness": len(same_correct),
            "identical_replies_pct": round(100 * len(same_raw) / len(ids), 1) if ids else None,
            "same_correctness_pct": round(100 * len(same_correct) / len(ids), 1) if ids else None,
            "differing_ids": sorted(set(ids) - set(same_raw)),
            "accuracy_a": sa["execution_accuracy"]["mean"], "accuracy_b": sb["execution_accuracy"]["mean"]}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pred", action="append", required=True, help="name=path.jsonl (summary at path.summary.json)")
    ap.add_argument("--no-leak-check", action="store_true")
    ap.add_argument("--json-out", type=Path)
    a = ap.parse_args(argv)
    import datetime as dt

    out: dict[str, Any] = {"schema": "opsatlas-step3-sql-eval/1", "date": dt.date.today().isoformat(),
                           "runs": {}, "paired": []}
    scored = []
    for spec in a.pred:
        name, path = spec.split("=", 1)
        preds = load_jsonl(Path(path))
        s = score(preds, name)
        summ_p = Path(path[: -len(".jsonl")] + ".summary.json") if path.endswith(".jsonl") else None
        if summ_p and summ_p.is_file() and summ_p.stat().st_size:
            s["run_summary"] = json.loads(summ_p.read_text().strip().splitlines()[-1])
        s["leak_check"] = None if a.no_leak_check else leak_check(preds)
        s["source"] = path
        out["runs"][name] = s
        scored.append(s)
    for i in range(len(scored)):
        for j in range(i + 1, len(scored)):
            out["paired"].append(paired(scored[i], scored[j]))
    if a.json_out:
        a.json_out.write_text(json.dumps(out, indent=1, default=str) + "\n", encoding="utf-8")
    for s in scored:
        e, r = s["execution_accuracy"], s["refusal"]
        lk = s["leak_check"]["leaks"] if s["leak_check"] else "n/a"
        print(f"{s['name']}: acc {e['k']}/{e['n']}={e['mean']} {e['ci95']} refusal P={r['precision']} R={r['recall']} "
              f"F1={r['f1']} rls {s['rls_divergent']['k']}/{s['rls_divergent']['n']} leaks={lk} "
              f"p50={s['latency_ms']['p50']:.0f} p95={s['latency_ms']['p95']:.0f} ms")
    leaks = sum(s["leak_check"]["leaks"] for s in scored if s["leak_check"])
    return 1 if leaks else 0


if __name__ == "__main__":
    raise SystemExit(main())
