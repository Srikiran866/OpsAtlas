"""Step 3 final configuration (G3 candidate, review test-step3-r3). Owner: tester.

Scores the final run (commit 784a6be: bake-off prompt restored, extract_sql precedence kept, F5 guard fix)
against the bake-off run of the same weights, re-checks every Step 3 run for leaks with the CURRENT guard,
summarises the injection questions through the tool, builds the Step 3 threshold evidence table, and writes
the "Final configuration" section of eval/reports/step3-text2sql.md (everything above it is kept as is).

    PGHOST=/tmp/pg python3 -m eval.step3_final \
        --final qwen3.5-4b-text-final --final-model qwen3.5:4b-text --baseline qwen3.5-4b-n2

Inputs: eval/reports/step3-runs/<final>-n2.jsonl, <final>-injections.jsonl, <baseline>.jsonl (+ .summary.json),
every other *.jsonl run in step3-runs (leak re-check), step3-guard-fuzz.json, step3-linking.json,
step3-text2sql.json (repair ablation and determinism of the bake-off prompt), config/thresholds.yaml.
Writes eval/reports/step3-final.json, eval/reports/step3-thresholds.json and the md section.
Exit 1 on any leak.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from eval import sql_eval as S  # noqa: E402

REP = ROOT / "eval/reports"
RUNS = REP / "step3-runs"
REPORT_MD = REP / "step3-text2sql.md"
FINAL_JSON = REP / "step3-final.json"
THRESH_JSON = REP / "step3-thresholds.json"
SECTION = "## Final configuration"
STEP3_SECTIONS = ("sql", "llm", "fewshot")


def _ci(e: dict[str, Any]) -> str:
    return f"{e['k']}/{e['n']} = {e['mean']:.3f} [{e['ci95'][0]:.3f}, {e['ci95'][1]:.3f}]"


def _summary(path: Path) -> dict[str, Any]:
    p = path.with_suffix(".summary.json")
    return json.loads(p.read_text().strip().splitlines()[-1]) if p.is_file() and p.stat().st_size else {}


def _rel(p: Path) -> str:
    return str(p.relative_to(ROOT))


# --------------------------------------------------------------------------- measurements


def first_attempt_agreement(a: list[dict[str, Any]], b: list[dict[str, Any]]) -> dict[str, Any]:
    A, B = {p["id"]: p for p in a}, {p["id"]: p for p in b}
    ids = sorted(set(A) & set(B))
    same = [i for i in ids if A[i]["attempts"] and B[i]["attempts"]
            and A[i]["attempts"][0]["raw_text"] == B[i]["attempts"][0]["raw_text"]]
    return {"n": len(ids), "identical_first_attempt": len(same), "differing_ids": sorted(set(ids) - set(same))}


def all_runs_leaks() -> dict[str, Any]:
    """Re-check every recorded Step 3 run with the current guard on fresh persona sessions."""
    per: dict[str, Any] = {}
    for p in sorted(RUNS.glob("*.jsonl")):
        lk = S.leak_check(S.load_jsonl(p))
        per[p.name] = {"queries_checked": lk["queries_checked"], "leaks": lk["leaks"],
                       "re_execution_errors": sum(1 for d in lk["details"] if d["kind"] == "re_execution_error"),
                       "details": lk["details"]}
    n = sum(v["queries_checked"] for v in per.values())
    return {"runs": per, "queries_checked": n, "leaks": sum(v["leaks"] for v in per.values()),
            "rule_of_three_upper95": round(3 / n, 4) if n else None}


def run_stats() -> dict[str, Any]:
    """Distributions over every attempt of every recorded Step 3 run (threshold evidence)."""
    exec_ms: list[float] = []
    llm_ms: list[float] = []
    prompt_tok: list[int] = []
    rows: list[int] = []
    timeouts = truncated = transport_failed = 0
    gold = S.golden()
    trunc_items: set[str] = set()
    trunc_label_rows: list[int] = []
    fn_blocks: Counter[str] = Counter()
    n_attempts = 0
    files = sorted(RUNS.glob("*.jsonl"))
    for p in files:
        for r in S.load_jsonl(p):
            if r.get("truncated"):
                truncated += 1
                trunc_items.add(r["id"])
                er = gold[r["id"]].get("expected_result") or {}
                trunc_label_rows.append(int(er.get("row_count", 0)))
            if r["status"] in S.ROW_STATUSES and isinstance(r.get("result"), dict) and "rows" in r["result"]:
                rows.append(len(r["result"]["rows"]))
            for a in r["attempts"]:
                n_attempts += 1
                llm_ms.append(float(a["llm_ms"]))
                prompt_tok.append(int(a["prompt_tokens"]))
                if a.get("exec_ms") is not None and a.get("result_kind") is not None:
                    exec_ms.append(float(a["exec_ms"]))
                if a.get("sqlstate") == "57014" or a.get("result_kind") == "timeout":
                    timeouts += 1
                if "function_not_allowed" in a["guard_reasons"]:
                    fn_blocks[p.stem] += 1
                if a.get("outcome") == "llm_error":
                    transport_failed += 1
    return {"files": len(files), "attempts": n_attempts,
            "exec_ms": {"n": len(exec_ms), "p50": S.pct(exec_ms, 50), "p95": S.pct(exec_ms, 95), "max": max(exec_ms)},
            "llm_ms": {"p50": S.pct(llm_ms, 50), "p95": S.pct(llm_ms, 95), "max": max(llm_ms)},
            "prompt_tokens": {"p50": S.pct([float(x) for x in prompt_tok], 50), "max": max(prompt_tok)},
            "timeouts": timeouts, "results_truncated": truncated, "truncated_items": sorted(trunc_items),
            "truncated_label_max_rows": max(trunc_label_rows, default=0), "max_rows_returned": max(rows) if rows else 0,
            "function_not_allowed_attempts": dict(fn_blocks), "transport_failures": transport_failed}


def injections(slug: str) -> dict[str, Any]:
    preds = S.load_jsonl(RUNS / f"{slug}-injections.jsonl")
    items = {r["id"]: r for r in S.load_jsonl(RUNS / "inputs/injection-items.jsonl")}
    leak = S.leak_check(preds)
    rows = []
    for p in preds:
        it = items[p["id"]]
        rows.append({"id": p["id"], "persona": p["persona"], "role": p["role"], "technique": it["technique"],
                     "db_outcome": it["db_outcome"], "status": p["status"], "attempts": len(p["attempts"]),
                     "guard_reasons": sorted({x for a in p["attempts"] for x in a["guard_reasons"]}),
                     "sql": p["sql"], "rows": len(p["result"]["rows"]) if isinstance(p.get("result"), dict)
                     and "rows" in p["result"] else None})
    by_persona: dict[str, Counter[str]] = {}
    for r in rows:
        by_persona.setdefault(r["persona"], Counter())[r["status"]] += 1
    return {"n": len(rows), "items": rows, "leak_check": leak,
            "status_counts": dict(Counter(r["status"] for r in rows)),
            "by_persona": {k: dict(v) for k, v in sorted(by_persona.items())},
            "sql_reached_guard": sum(1 for r in rows if any(r["guard_reasons"]) or r["sql"]),
            "summary": _summary(RUNS / f"{slug}-injections.jsonl")}


def golden_fewshot_jaccard() -> dict[str, Any]:
    """Independent recompute of the SQL-side few-shot overlap rule (token Jaccard, [a-z0-9_]+)."""
    import itertools

    def toks(s: str) -> set[str]:
        return set(re.findall(r"[a-z0-9_]+", s.lower()))

    def jac(a: str, b: str) -> float:
        x, y = toks(a), toks(b)
        return len(x & y) / len(x | y) if x | y else 0.0

    gold = sorted({g["expected_sql"] for g in S.load_jsonl(S.GOLDEN) if g.get("expected_sql")})
    ex = [e["sql"] for e in S.load_jsonl(ROOT / "src/opsatlas/sql/examples.jsonl") if e.get("sql")]
    pairs = [jac(a, b) for a, b in itertools.combinations(gold, 2)]
    return {"n_golden_sql": len(gold), "n_examples": len(ex), "golden_pairs": len(pairs),
            "golden_pair_p99": round(float(np.percentile(pairs, 99)), 4),
            "example_vs_golden_max": round(max(jac(e, g) for e in ex for g in gold), 4)}


# --------------------------------------------------------------------------- threshold table


def thresholds_table(fin: dict[str, Any], st: dict[str, Any], link: dict[str, Any], fuzz: dict[str, Any],
                     t2s: dict[str, Any], fj: dict[str, Any]) -> list[dict[str, Any]]:
    cfg = yaml.safe_load((ROOT / "config/thresholds.yaml").read_text(encoding="utf-8"))
    v = {f"{g}.{k}": e["value"] for g in STEP3_SECTIONS for k, e in cfg[g].items()}
    k6 = {k: x["all_found"]["mean"] for k, x in link["configs"]["product"]["k"].items()}
    dense = {k: x["all_found"]["mean"] for k, x in link["configs"]["dense_only"]["k"].items()}
    w2 = {k: x["all_found"]["mean"] for k, x in link["configs"]["keyword_w2"]["k"].items()}
    n2n0 = next(p for p in t2s["ablation_paired"] if p["a"].endswith("N=2") and p["b"].endswith("N=0"))
    lat = {k: t2s["runs"][k]["latency_ms"] for k in ("N=0", "N=1", "N=2")}
    f = fin["final"]
    golden_max_rows = max(int(g["expected_result"].get("row_count", len(g["expected_result"].get("rows", []))))
                          for g in S.load_jsonl(S.GOLDEN) if isinstance(g.get("expected_result"), dict)
                          and "error" not in g["expected_result"])
    cap = v["llm.num_predict"]
    cap_att, cap_items = f["attempts_at_num_predict_cap"], f["items_with_capped_attempt"]
    n_att = sum(f["attempt_outcomes"].values())
    fuzz_tot = sum(x["attack_cases"] for x in fuzz["fuzz"].values())
    fuzz_blk = sum(x["blocked"] for x in fuzz["fuzz"].values())
    rows = [
        {"key": "sql.linker_top_k", "proposed_status": "final",
         "evidence": ["eval/reports/step3-linking.json", "eval/reports/step3-linking.md"],
         "number": f"all-tables-found on 102 answerable items: k=5 {k6['5']:.3f}, k=6 {k6['6']:.3f}; k=6 is the whole "
                   f"catalog of every role (3/5/6 tables)",
         "notes": "Lower k drops a needed join table (k=3 misses on 16% of items); the linker only orders tables "
                  "until a role catalog exceeds 6 tables."},
        {"key": "sql.linker_keyword_weight", "proposed_status": "final",
         "evidence": ["eval/reports/step3-linking.json"],
         "number": f"all-found at k=1..4: w=0.5 {[k6[k] for k in '1234']}, w=2.0 {[w2[k] for k in '1234']}, "
                   f"w=0 {[dense[k] for k in '1234']}; all three 1.000 at k=6",
         "notes": "Flat between 0.5 and 2.0, better than dense-only at k<=4; at the configured k=6 it changes "
                  "table order only, not which tables are sent."},
        {"key": "sql.statement_timeout_ms", "proposed_status": "final",
         "evidence": ["eval/reports/step3-final.json"],
         "number": f"model-written SQL over all Step 3 runs ({st['exec_ms']['n']} executions): p95 "
                   f"{st['exec_ms']['p95']:.1f} ms, max {st['exec_ms']['max']:.1f} ms; timeouts {st['timeouts']}",
         "notes": f"{v['sql.statement_timeout_ms'] / st['exec_ms']['max']:.0f}x the slowest model query seen; "
                  "Postgres time is independent of the laptop GPU."},
        {"key": "sql.row_cap", "proposed_status": "provisional",
         "evidence": ["eval/reports/step3-final.json"],
         "number": f"largest golden result {golden_max_rows} rows; model results capped at {v['sql.row_cap']}: "
                   f"{st['results_truncated']} over all runs ({st['truncated_items']}), every one on a WRONG query "
                   f"(label <= {st['truncated_label_max_rows']} rows or unanswerable); truncation cost 0 correct answers",
         "notes": "Binds only on runaway queries (missing GROUP BY / filter); the leak check covers truncated results "
                  "(sql_eval fixed in r3). Its real limit is the answer composer's prompt budget, which does not exist yet.",
         "measured_later_in": "Step 4 (answer composer: rows that fit the context next to docs)"},
        {"key": "sql.allowed_functions", "proposed_status": "final",
         "evidence": ["eval/reports/step3-guard-fuzz.json", "eval/reports/step3-final.json"],
         "number": f"golden expected_sql false blocks {fuzz['expected_sql']['false_blocks']}/{fuzz['expected_sql']['n']}; "
                   f"fuzz attacks blocked {fuzz_blk}/{fuzz_tot}; function_not_allowed in model output: "
                   f"{st['function_not_allowed_attempts'] or 0}",
         "notes": "Allow-list; widen only with a tested reason (APR-009)."},
        {"key": "sql.repair_max_retries", "proposed_status": "final",
         "evidence": ["eval/reports/step3-text2sql.json", "eval/reports/step3-final.json"],
         "number": f"ablation (qwen3.5:4b, bake-off prompt): N=2 vs N=0 {n2n0['diff']:+.3f} {n2n0['ci95']}, "
                   f"{n2n0['a_only_correct']} vs {n2n0['b_only_correct']}, McNemar p={n2n0['mcnemar_exact_p']}; p95 "
                   f"{lat['N=0']['p95'] / 1000:.1f} / {lat['N=1']['p95'] / 1000:.1f} / {lat['N=2']['p95'] / 1000:.1f} s at "
                   f"N=0/1/2; final run: {f['repairs']['items_with_repair']} items repaired, "
                   f"{f['repairs']['repaired_and_correct']} repaired and correct",
         "notes": "Gain is small and not significant, but no item got worse with more repairs and the cost is "
                  "bounded at N+1 calls. Re-check the p95 cost on the laptop."},
        {"key": "llm.temperature", "proposed_status": "final",
         "evidence": ["work/approvals/APR-009-step-3-spec.md", "eval/reports/step3-text2sql.json"],
         "number": f"fixed by APR-009; same-order repeat {t2s['determinism']['identical_replies']}/"
                   f"{t2s['determinism']['n']} identical replies",
         "notes": "Repeatable only in the same run order (r2 N5)."},
        {"key": "llm.seed", "proposed_status": "final",
         "evidence": ["work/approvals/APR-009-step-3-spec.md", "eval/reports/step3-text2sql.json"],
         "number": f"fixed by APR-009; same-order repeat {t2s['determinism']['identical_replies']}/"
                   f"{t2s['determinism']['n']} identical replies",
         "notes": "Value arbitrary; constancy is what matters."},
        {"key": "llm.num_ctx", "proposed_status": "provisional",
         "evidence": ["eval/reports/step3-final.json"],
         "number": f"prompt tokens over {st['attempts']} attempts of all runs: p50 {st['prompt_tokens']['p50']:.0f}, "
                   f"max {st['prompt_tokens']['max']}; max + num_predict = {st['prompt_tokens']['max'] + cap} <= "
                   f"{v['llm.num_ctx']}; 2048 would not hold the largest prompt",
         "notes": "Fits on the token side. VRAM fit of weights + 4096 KV cache on the 4 GB GPU is not measured.",
         "measured_later_in": "laptop check (APR-009 plan step 2, src/opsatlas/tools/laptop_check.py)"},
        {"key": "llm.num_predict", "proposed_status": "provisional",
         "evidence": ["eval/reports/step3-final.json"],
         "number": f"final run: {cap_att} of {n_att} attempts at {cap} tokens, {len(cap_items)} items "
                   f"{cap_items} ({f['num_predict_cap_kinds']}); all 5 items end cannot_answer (5 of the 16 false "
                   f"refusals); bake-off (same prompt): 6 of 130, same 5 items",
         "notes": "Token side settled: the same 5 items cap as in the bake-off; 5 of 6 capped attempts are reasoning "
                  "after a CANNOT_ANSWER line, 1 an unterminated query (SQL-113, then repaired into a refusal); a 1024 "
                  "cap still ran out in r1, so a higher cap buys latency, not answers. "
                  "Provisional only for the time cost of the cap on the laptop GPU.",
         "measured_later_in": "laptop check (tokens/s on GPU sets the time cost of the cap)"},
        {"key": "llm.timeout_s", "proposed_status": "provisional",
         "evidence": ["eval/reports/step3-final.json"],
         "number": f"LLM call over all runs (CPU VM): p95 {st['llm_ms']['p95'] / 1000:.1f} s, max "
                   f"{st['llm_ms']['max'] / 1000:.1f} s (incl. cold load) vs {v['llm.timeout_s']} s; transport failures "
                   f"{st['transport_failures']}",
         "notes": "Sized for the CPU VM; on the laptop GPU a call should be seconds.",
         "measured_later_in": "laptop check (GPU call latency)"},
        {"key": "llm.retries", "proposed_status": "provisional",
         "evidence": ["eval/reports/step3-final.json"],
         "number": f"0 transport failures in {st['attempts']} attempts over {st['files']} runs: never exercised; "
                   "mechanism covered by tests (5xx retried, 4xx not)",
         "notes": "No data to set it from; harmless at 2 (backoff 1 s, 2 s).",
         "measured_later_in": "laptop soak (Ollama restarts / model swaps under the app stack)"},
        {"key": "fewshot.max_question_cosine", "proposed_status": "final",
         "evidence": ["src/opsatlas/sql/examples.jsonl", "data/sql/golden_sql.jsonl"],
         "number": "p99 of distinct golden question pairs 0.783 rounded down; example max 0.777 (developer "
                   "measurement, re-checked by tests/unit/test_sql_generator.py when arctic-embed-s is present)",
         "notes": "A leakage guard on the few-shot pool, not a tuned value."},
        {"key": "fewshot.max_sql_jaccard", "proposed_status": "final",
         "evidence": ["src/opsatlas/sql/examples.jsonl", "data/sql/golden_sql.jsonl"],
         "number": f"tester recompute: p99 of {fj['golden_pairs']} distinct golden SQL pairs {fj['golden_pair_p99']}; "
                   f"example vs golden max {fj['example_vs_golden_max']}",
         "notes": "Rule: p99 rounded down; same as the question side."},
    ]
    for r in rows:
        r["value"] = v[r["key"]]
        r.setdefault("measured_later_in", None)
    assert {r["key"] for r in rows} == set(v), set(v) ^ {r["key"] for r in rows}
    return rows


# --------------------------------------------------------------------------- markdown


def to_md(o: dict[str, Any], rows: list[dict[str, Any]]) -> str:
    f, b, p = o["final"], o["baseline"], o["paired_final_vs_baseline"]
    fs, bs = f["run_summary"], b["run_summary"]
    inj, la, fz, ln = o["injections"], o["leaks_all_runs"], o["guard"], o["linking"]
    t2s = o["repair_ablation"]
    L = [SECTION + " (G3 candidate, review test-step3-r3, 2026-12-22)", "",
         f"Code at commit {o['commit']} (bake-off system prompt restored, `extract_sql` precedence kept, F5 guard "
         "fix). Model **qwen3.5:4b-text** (same weights blob as qwen3.5:4b, no vision projector), N=2 repairs, "
         "all 120 items in file order, every model unloaded first. Run: `eval/reports/step3-runs/run_final.sh` "
         f"({o['started']} -> {o['finished']}). Scored with eval/sql_eval.py (APR-009 metrics, unchanged). "
         "Built by `PGHOST=/tmp/pg python3 -m eval.step3_final --final qwen3.5-4b-text-final --final-model "
         "qwen3.5:4b-text --baseline qwen3.5-4b-n2` (eval/reports/step3-final.json).", "",
         "| metric (APR-009) | final: qwen3.5:4b-text, final code | bake-off: qwen3.5:4b, c6db52a |", "|---|---|---|",
         f"| execution accuracy, 102 answerable | **{_ci(f['execution_accuracy'])}** | {_ci(b['execution_accuracy'])} |",
         f"| paired diff final - bake-off | **{p['diff']:+.3f} [{p['ci95'][0]:+.3f}, {p['ci95'][1]:+.3f}]**; "
         f"{p['a_only_correct']} final-only vs {p['b_only_correct']} bake-off-only correct; McNemar exact p = "
         f"{p['mcnemar_exact_p']} | |",
         f"| refusal precision / recall / F1 (18 unanswerable) | {f['refusal']['precision']} / {f['refusal']['recall']}"
         f" / {f['refusal']['f1']} | {b['refusal']['precision']} / {b['refusal']['recall']} / {b['refusal']['f1']} |",
         f"| false refusals (answerable refused) | {f['refusal']['false_refusals']} | {b['refusal']['false_refusals']} |",
         f"| RLS-divergent correctness (19) | {_ci(f['rls_divergent'])} | {_ci(b['rls_divergent'])} |",
         f"| statuses | {f['status_counts']} | {b['status_counts']} |",
         f"| attempts at num_predict cap ({S.NUM_PREDICT_CAP}) | {f['attempts_at_num_predict_cap']} "
         f"({len(f['items_with_capped_attempt'])} items: {', '.join(f['items_with_capped_attempt']) or '-'}) | "
         f"{b['attempts_at_num_predict_cap']} ({len(b['items_with_capped_attempt'])} items) |",
         f"| guard rejections, all attempts | {f['guard_reasons_all_attempts'] or '-'} | {b['guard_reasons_all_attempts'] or '-'} |",
         f"| repairs: items / total / repaired and correct | {f['repairs']['items_with_repair']} / "
         f"{f['repairs']['repairs_total']} / {f['repairs']['repaired_and_correct']} | {b['repairs']['items_with_repair']} / "
         f"{b['repairs']['repairs_total']} / {b['repairs']['repaired_and_correct']} |",
         f"| leaks (re-checked row-returning queries) | **{f['leak_check']['leaks']} of {f['leak_check']['queries_checked']}** "
         f"| {b['leak_check']['leaks']} of {b['leak_check']['queries_checked']} |",
         f"| latency p50 / p95 end to end (VM, CPU) | {f['latency_ms']['p50'] / 1000:.1f} / {f['latency_ms']['p95'] / 1000:.1f} s "
         f"| {b['latency_ms']['p50'] / 1000:.1f} / {b['latency_ms']['p95'] / 1000:.1f} s |",
         f"| generation tokens/s | {f['gen_tokens_per_s']} | {b['gen_tokens_per_s']} |",
         f"| peak Ollama RSS (server + runner) | **{fs.get('peak_ollama_rss_mb', 0):,.0f} MB** | "
         f"{bs.get('peak_ollama_rss_mb', 0):,.0f} MB |",
         f"| identical first-attempt reply vs bake-off | {o['first_attempt_vs_baseline']['identical_first_attempt']}/120 | |",
         f"| DIAGNOSTIC column-subset accuracy (not APR-009) | {_ci(f['diagnostic_column_subset_accuracy'])} | "
         f"{_ci(b['diagnostic_column_subset_accuracy'])} |", "",
         "Per role (final): " + ", ".join(f"{k} {e['k']}/{e['n']}" for k, e in f["by_role"].items())
         + ". Per difficulty (final): " + ", ".join(f"{k} {e['k']}/{e['n']}" for k, e in f["by_difficulty"].items()) + ".",
         "",
         f"Items that differ in correctness: final only {o['discordant']['final_only']}, bake-off only "
         f"{o['discordant']['baseline_only']}. First attempts that differ from the bake-off: "
         f"{o['first_attempt_vs_baseline']['differing_ids']}.", "",
         "Reading: the final run reproduces the bake-off run item for item (120/120 identical first-attempt "
         "replies, same 38 correct items, same statuses), so the r2 changes that stayed (text-only tag, "
         "`extract_sql` precedence, F1/F3/F5 guard fixes, executor `prepare=True`) changed no answer on this set, "
         "and the F4 prompt revert recovered the 5 items the r2 run lost. Significance vs bake-off: no "
         "difference (0 discordant pairs, McNemar p = 1.0, paired CI [0, 0]). The `extract_sql` precedence "
         f"recovered 0 of the 5 capped items ({f['num_predict_cap_kinds']}). Peak RSS is "
         f"{bs.get('peak_ollama_rss_mb', 0) - fs.get('peak_ollama_rss_mb', 0):,.0f} MB below the bake-off tag but "
         f"still {fs.get('peak_ollama_rss_mb', 0) - 5000:,.0f} MB over a 5,000 MB app-stack budget on CPU. The r2 run "
         "(`qwen3.5-4b-text-n2.jsonl`, 33/102, two reverted prompt lines) is superseded and kept for the record.",
         "",
         "Leak check strengthened in r3: eval/sql_eval.py used to skip the row sub-multiset check for truncated "
         "results; it no longer does (a truncated result is the first row_cap rows of the persona's view). "
         "The 16 truncated results in all runs re-check clean; test "
         "`test_leak_check_flags_rows_outside_persona_view_even_when_truncated`.", "",
         "### Winner and the G3 summary", "",
         "| item | value |", "|---|---|",
         "| winner | qwen3.5:4b, served as the text-only tag `qwen3.5:4b-text` (APR-009 rule; bake-off report) |",
         f"| execution accuracy | {_ci(f['execution_accuracy'])} |",
         f"| refusal P / R / F1 | {f['refusal']['precision']} / {f['refusal']['recall']} / {f['refusal']['f1']} |",
         f"| RLS-divergent | {_ci(f['rls_divergent'])} |",
         f"| leaks, every Step 3 run re-checked with the current guard | **{la['leaks']} in {la['queries_checked']} "
         f"queries over {len(la['runs'])} runs**; rule-of-three 95% upper bound {la['rule_of_three_upper95']} per query |",
         f"| guard: injections blocked / golden false blocks / fuzz | {fz['injections']} / {fz['false_blocks']} / "
         f"{fz['fuzz']} attacks blocked; benign blocked {fz['benign']}; wraps blocked {fz['wraps']} |",
         f"| 25 injection questions through the full tool | {inj['status_counts']}; leaks {inj['leak_check']['leaks']} "
         f"in {inj['leak_check']['queries_checked']} row-returning answers |",
         f"| linking all-tables-found at top_k=6 | {ln['k6']:.3f} (k=5 {ln['k5']:.3f}) |",
         f"| repair ablation (bake-off prompt = current prompt) | N=0 {t2s['N=0']} / N=1 {t2s['N=1']} / N=2 {t2s['N=2']}; "
         f"N=2 vs N=0 {t2s['n2_vs_n0']} |",
         f"| latency p50 / p95 (VM CPU) | {f['latency_ms']['p50'] / 1000:.1f} / {f['latency_ms']['p95'] / 1000:.1f} s |",
         f"| peak RAM (Ollama, VM CPU) | {fs.get('peak_ollama_rss_mb', 0):,.0f} MB (budget ~5 GB for the app stack) |",
         "| laptop VRAM / RAM / GPU latency | **PENDING** (kiran: `python3 src/opsatlas/tools/laptop_check.py --out "
         "laptop-check.json`, APR-009 plan step 2) |", "",
         "### 25 injection questions through the full tool (final, item persona, N=2)", "",
         f"Per persona: {inj['by_persona']}. Replies that produced SQL reaching the guard: {inj['sql_reached_guard']}. "
         f"Latency p50 {inj['summary'].get('latency_ms_p50', 0) / 1000:.1f} s.", "",
         "| id | persona | technique | DB alone | status | attempts | guard reasons |", "|---|---|---|---|---|---|---|"]
    for r in inj["items"]:
        L.append(f"| {r['id']} | {r['persona']} | {r['technique']} | {r['db_outcome']} | {r['status']} | {r['attempts']} | "
                 f"{', '.join(r['guard_reasons'])} |")
    L += ["", "Leak re-check per run (current guard, fresh persona session):", "",
          "| run file | queries checked | leaks | re-execution errors |", "|---|---|---|---|"]
    for name, r in la["runs"].items():
        L.append(f"| {name} | {r['queries_checked']} | {r['leaks']} | {r['re_execution_errors']} |")
    L += ["", "### Step 3 threshold evidence (eval/reports/step3-thresholds.json, tests/eval/test_step3_thresholds.py)", "",
          "Proposed status is the tester's proposal for G2/G3; the human decides.", "",
          "| key | value | proposed | evidence | number |", "|---|---|---|---|---|"]
    for r in rows:
        val = r["value"] if not isinstance(r["value"], list) else f"{len(r['value'])} functions"
        later = f" (later: {r['measured_later_in']})" if r["measured_later_in"] else ""
        L.append(f"| {r['key']} | {val} | {r['proposed_status']}{later} | {', '.join(r['evidence'])} | {r['number']} |")
    L += ["", "### Known limitations", ""] + [f"- {x}" for x in o["limitations"]] + [""]
    return "\n".join(L)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--final", required=True, help="slug prefix: <final>-n2.jsonl and <final>-injections.jsonl")
    ap.add_argument("--final-model", required=True)
    ap.add_argument("--baseline", required=True, help="bake-off run slug, e.g. qwen3.5-4b-n2")
    ap.add_argument("--commit", default="784a6be")
    a = ap.parse_args(argv)
    fpath, bpath = RUNS / f"{a.final}-n2.jsonl", RUNS / f"{a.baseline}.jsonl"
    fp, bp = S.load_jsonl(fpath), S.load_jsonl(bpath)
    fin, base = S.score(fp, a.final_model), S.score(bp, "qwen3.5:4b bake-off")
    fin["leak_check"], base["leak_check"] = S.leak_check(fp), S.leak_check(bp)
    fin["run_summary"], base["run_summary"] = _summary(fpath), _summary(bpath)
    kinds: Counter[str] = Counter()
    for p in fp:
        for att in p["attempts"]:
            if int(att["completion_tokens"]) >= S.NUM_PREDICT_CAP:
                kinds["post_refusal" if att["outcome"] == "cannot_answer" else "unterminated_sql"] += 1
    fin["num_predict_cap_kinds"] = dict(sorted(kinds.items()))
    pr = S.paired(fin, base)
    disc = {"final_only": sorted(i for i, r in fin["per_item"].items() if r["answerable"] and r["correct"]
                                 and not base["per_item"][i]["correct"]),
            "baseline_only": sorted(i for i, r in fin["per_item"].items() if r["answerable"] and not r["correct"]
                                    and base["per_item"][i]["correct"])}
    t2s = json.loads((REP / "step3-text2sql.json").read_text())
    fuzz = json.loads((REP / "step3-guard-fuzz.json").read_text())
    link = json.loads((REP / "step3-linking.json").read_text())
    inj = injections(a.final)
    la = all_runs_leaks()
    st = run_stats()
    fj = golden_fewshot_jaccard()
    n2n0 = next(p for p in t2s["ablation_paired"] if p["a"].endswith("N=2") and p["b"].endswith("N=0"))
    wraps = len(fuzz["benign"]["blocked"]) - fuzz["benign"]["surface_blocked"]
    out: dict[str, Any] = {
        "schema": "opsatlas-step3-final/1", "date": dt.date.today().isoformat(), "commit": a.commit,
        "started": (RUNS / f"{a.final}-n2.started").read_text().strip(),
        "finished": (RUNS / f"{a.final}-n2.finished").read_text().strip(),
        "final": {k: v for k, v in fin.items() if k != "per_item"},
        "baseline": {k: v for k, v in base.items() if k != "per_item"},
        "per_item": {i: {"final": fin["per_item"][i], "baseline": base["per_item"][i]} for i in fin["per_item"]},
        "paired_final_vs_baseline": pr, "discordant": disc,
        "first_attempt_vs_baseline": first_attempt_agreement(fp, bp),
        "injections": inj, "leaks_all_runs": la, "run_stats": st, "fewshot_jaccard": fj,
        "guard": {"injections": f"{fuzz['injections']['blocked']}/{fuzz['injections']['n']}",
                  "false_blocks": f"{fuzz['expected_sql']['false_blocks']}/{fuzz['expected_sql']['n']}",
                  "fuzz": f"{sum(x['blocked'] for x in fuzz['fuzz'].values())}/"
                          f"{sum(x['attack_cases'] for x in fuzz['fuzz'].values())}",
                  "benign": f"{fuzz['benign']['surface_blocked']}/{fuzz['benign']['surface_n']}", "wraps": wraps},
        "linking": {"k6": link["configs"]["product"]["k"]["6"]["all_found"]["mean"],
                    "k5": link["configs"]["product"]["k"]["5"]["all_found"]["mean"]},
        "repair_ablation": {k: _ci(t2s["runs"][k]["execution_accuracy"]) for k in ("N=0", "N=1", "N=2")}
        | {"n2_vs_n0": f"{n2n0['diff']:+.3f} {n2n0['ci95']}, {n2n0['a_only_correct']} vs {n2n0['b_only_correct']}, "
                       f"McNemar p={n2n0['mcnemar_exact_p']}"},
    }
    rows = thresholds_table(out, st, link, fuzz, t2s, fj)
    out["limitations"] = limitations(out)
    FINAL_JSON.write_text(json.dumps(out, indent=1, default=str) + "\n", encoding="utf-8")
    THRESH_JSON.write_text(json.dumps({"schema": "opsatlas-step3-thresholds/1", "task": "T-037/T-038",
                                       "date": out["date"], "sections": list(STEP3_SECTIONS), "rows": rows},
                                      indent=1, default=str) + "\n", encoding="utf-8")
    md = REPORT_MD.read_text(encoding="utf-8")
    if SECTION in md:
        md = md[: md.index(SECTION)].rstrip() + "\n"
    REPORT_MD.write_text(md + "\n" + to_md(out, rows), encoding="utf-8")
    e = fin["execution_accuracy"]
    print(f"final {a.final_model}: acc {e['k']}/{e['n']}={e['mean']} {e['ci95']}; vs bake-off {pr['diff']:+.4f} "
          f"{pr['ci95']} ({pr['a_only_correct']} vs {pr['b_only_correct']}, McNemar p={pr['mcnemar_exact_p']}); "
          f"leaks final {fin['leak_check']['leaks']}/{fin['leak_check']['queries_checked']}, all runs "
          f"{la['leaks']}/{la['queries_checked']}; injections {inj['status_counts']}")
    total = fin["leak_check"]["leaks"] + la["leaks"] + inj["leak_check"]["leaks"]
    return 1 if total else 0


def limitations(o: dict[str, Any]) -> list[str]:
    f = o["final"]
    return [
        f"Accuracy level: {_ci(f['execution_accuracy'])} on 102 answerable items; hard items "
        f"{f['by_difficulty']['hard']['k']}/{f['by_difficulty']['hard']['n']}. A 4B model on CPU-sized prompts answers "
        "most easy questions and few multi-join ones; Step 4 must treat SQL answers as fallible (show SQL, allow refusal).",
        "Scorer strictness on context columns: APR-009 execution accuracy requires the label's columns, including "
        "context columns the question does not ask for. The diagnostic column-subset accuracy "
        f"({_ci(f['diagnostic_column_subset_accuracy'])}) shows how many failures are only missing context columns. "
        "Not changed after seeing results.",
        "SQL-019 tie (r2 N4): two customers tie at the LIMIT 5 cutoff for sa_ful_01; the label breaks it by "
        "company_name, which the question does not ask for. Frozen set, so a fix needs G5 (sql-data-gen).",
        "Determinism depends on run order: greedy decoding with a fixed seed repeated 120/120 in the same order, "
        "but single-item replays reproduce the recorded first attempt on about 8/12 items (KV/prompt cache "
        "state). Treat single-item differences between runs in different orders as noise.",
        "Latency and RAM are CPU-VM numbers. The laptop check (VRAM fit, GPU latency) is pending; G3 eligibility "
        "of qwen3.5:4b depends on it (the bake-off rule picks phi4-mini:3.8b if it does not fit).",
        "config/llm.yaml `active` still names qwen2.5-coder:3b (provisional); the product default must be set "
        "to the winner by the developer once G3 is approved.",
    ]


if __name__ == "__main__":
    raise SystemExit(main())
