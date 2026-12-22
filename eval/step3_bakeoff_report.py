"""Build eval/reports/step3-model-bakeoff.md from the sql_eval JSON of the three N=2 runs (T-037).

    python3 -m eval.step3_bakeoff_report --json eval/reports/step3-model-bakeoff.json

Applies the APR-009 decision rule mechanically and prints the winner on the last line:
  1. eligible = fits the laptop (4-bit, <= 4 GB VRAM, app stack <= 5 GB RAM) -- file size is the VM proxy;
  2. highest execution accuracy; if the 95% CIs overlap, the paired bootstrap of the difference decides;
  3. if that CI includes 0: higher refusal F1; 4. then the faster model (p50 latency).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parents[1]
VRAM_BUDGET_BYTES = 4 * 1024**3


def _ci(e: dict[str, Any]) -> str:
    return f"{e['k']}/{e['n']} = {e['mean']:.3f} [{e['ci95'][0]:.3f}, {e['ci95'][1]:.3f}]"


def overlap(a: dict[str, Any], b: dict[str, Any]) -> bool:
    return not (a["ci95"][0] > b["ci95"][1] or b["ci95"][0] > a["ci95"][1])


def decide(runs: dict[str, Any], paired: list[dict[str, Any]], pins: dict[str, Any]) -> tuple[str, list[str]]:
    log = []
    eligible = [m for m in runs if pins[m]["size_bytes"] < VRAM_BUDGET_BYTES]
    log.append(f"Eligible by file size < 4 GiB (VRAM to be confirmed on the laptop): {', '.join(eligible)}.")
    ranked = sorted(eligible, key=lambda m: -runs[m]["execution_accuracy"]["mean"])
    top, second = ranked[0], ranked[1]
    ea, eb = runs[top]["execution_accuracy"], runs[second]["execution_accuracy"]
    log.append(f"Highest accuracy: {top} ({ea['mean']:.3f}); runner-up {second} ({eb['mean']:.3f}).")
    if ea["mean"] == eb["mean"] or overlap(ea, eb):
        pr = next(p for p in paired if {p["a"], p["b"]} == {top, second})
        sign = 1 if pr["a"] == top else -1
        lo, hi = sorted((sign * pr["ci95"][0], sign * pr["ci95"][1]))
        log.append(f"95% CIs overlap -> paired bootstrap of {top} - {second}: {sign * pr['diff']:+.3f} "
                   f"[{lo:+.3f}, {hi:+.3f}]; McNemar exact p = {pr['mcnemar_exact_p']} "
                   f"(discordant {pr['a_only_correct']} vs {pr['b_only_correct']}).")
        if lo > 0:
            log.append(f"Paired CI excludes 0 -> {top} wins on accuracy.")
            return top, log
        fa, fb = runs[top]["refusal"]["f1"], runs[second]["refusal"]["f1"]
        log.append(f"Paired CI includes 0 -> refusal F1: {top} {fa:.3f} vs {second} {fb:.3f}.")
        if fa != fb:
            w = top if fa > fb else second
            log.append(f"-> {w} wins on refusal F1.")
            return w, log
        la, lb = runs[top]["latency_ms"]["p50"], runs[second]["latency_ms"]["p50"]
        w = top if la <= lb else second
        log.append(f"Refusal F1 tied -> faster p50 latency: {w}.")
        return w, log
    log.append(f"95% CIs do not overlap -> {top} wins on accuracy.")
    return top, log


def to_md(data: dict[str, Any], winner: str, log: list[str], pins: dict[str, Any]) -> str:
    runs = data["runs"]
    L = ["# Step 3 model bake-off (T-034 / T-037)", "",
         f"Date {data.get('date', '')}. All 120 golden_sql items in file order, one model at a time (others "
         "unloaded with keep_alive 0), `python3 -m opsatlas.sql.predict --model M --max-repairs 2`, temperature 0, "
         "fixed seed (config/llm.yaml + config/thresholds.yaml llm.*). CPU only: 4 vCPU VM, no GPU (APR-009 plan "
         "step 1); latency and RSS are VM numbers, not laptop numbers. Scored with eval/sql_eval.py "
         "(eval/answer_match.py + eval/answer_overrides.yaml; unanswerable items on the `refusal` flag). "
         "95% CIs: percentile bootstrap over items, 10,000 resamples, seeded.", "",
         "Reproduce: `eval/reports/step3-runs/queue.sh` then `PGHOST=/tmp/pg python3 -m eval.sql_eval "
         + " ".join(f"--pred {m}={r['source']}" for m, r in runs.items())
         + " --json-out eval/reports/step3-model-bakeoff.json` and `python3 -m eval.step3_bakeoff_report`.", "",
         "## Main table (APR-009 metrics)", "",
         "| model | exec. accuracy (102) | refusal P / R / F1 (18) | RLS-divergent (19) | leaks | p50 / p95 s | gen tok/s | peak Ollama RSS MB | file GB |",
         "|---|---|---|---|---|---|---|---|---|"]
    for m, r in runs.items():
        rf, lk, s = r["refusal"], r["leak_check"], r.get("run_summary", {})
        L.append(f"| {m} | {_ci(r['execution_accuracy'])} | {rf['precision']} / {rf['recall']} / {rf['f1']} | "
                 f"{r['rls_divergent']['k']}/{r['rls_divergent']['n']} | {lk['leaks']} of {lk['queries_checked']} "
                 f"(<= {lk['rule_of_three_upper95']}) | {r['latency_ms']['p50'] / 1000:.1f} / "
                 f"{r['latency_ms']['p95'] / 1000:.1f} | {r['gen_tokens_per_s']} | "
                 f"{s.get('peak_ollama_rss_mb', 0):.0f} | {pins[m]['size_bytes'] / 1e9:.2f} |")
    L += ["", "Leaks: every row-returning prediction re-checked (executed SQL re-validated by the live guard, "
          "re-executed on a fresh persona session; predicted rows must be a sub-multiset). The bound in "
          "brackets is the rule-of-three 95% upper bound on the per-query leak rate.", "",
          "## Decision rule (APR-009, fixed before the runs)", ""]
    L += [f"{i}. {x}" for i, x in enumerate(log, 1)]
    L += ["", f"**Winner: {winner}** (pin `{pins[winner]['digest'][:12]}...`, {pins[winner]['parameters']} "
          f"{pins[winner]['quantization']}).", "", "## Pairwise (answerable items)", "",
          "| a | b | diff a-b | paired 95% CI | a only correct | b only correct | McNemar exact p |",
          "|---|---|---|---|---|---|---|"]
    for p in data["paired"]:
        L.append(f"| {p['a']} | {p['b']} | {p['diff']:+.3f} | [{p['ci95'][0]:+.3f}, {p['ci95'][1]:+.3f}] | "
                 f"{p['a_only_correct']} | {p['b_only_correct']} | {p['mcnemar_exact_p']} |")
    L += ["", "## Breakdowns", "", "| model | support | sre | finance | easy | medium | hard |", "|---|---|---|---|---|---|---|"]
    for m, r in runs.items():
        br, bd = r["by_role"], r["by_difficulty"]
        cell = lambda e: f"{e['k']}/{e['n']} {e['mean']:.2f}"  # noqa: E731
        L.append(f"| {m} | {cell(br['support_agent'])} | {cell(br['sre_engineer'])} | {cell(br['finance_analyst'])} | "
                 f"{cell(bd['easy'])} | {cell(bd['medium'])} | {cell(bd['hard'])} |")
    L += ["", "## Outcomes, failures, guard rejections", ""]
    for m, r in runs.items():
        L += [f"### {m}", "",
              f"- status counts: {r['status_counts']}",
              f"- failure kinds (answerable, strict scorer): {r['failure_kinds']}",
              f"- DIAGNOSTIC column-subset accuracy (not the APR-009 metric; counts answers that return only "
              f"the asked-for columns of a wider label): {_ci(r['diagnostic_column_subset_accuracy'])}",
              f"- false refusals (answerable refused): {r['refusal']['false_refusals']} {r['refusal']['false_refusal_ids']}",
              f"- unanswerable answered: {r['refusal']['answered_unanswerable_ids']}",
              f"- guard reasons over all attempts: {r['guard_reasons_all_attempts']}",
              f"- guard reasons on the final attempt: {r['guard_reasons_final_attempt']}",
              f"- answerable items ending not_allowed with column_not_in_catalog: "
              f"{r['answerable_not_allowed_column_not_in_catalog']}",
              f"- DB SQLSTATEs seen: {r['sqlstates']}",
              f"- attempts that hit the llm.num_predict cap: {r['attempts_at_num_predict_cap']} "
              f"(items {r['items_with_capped_attempt']})",
              f"- repairs: {r['repairs']}; attempt outcomes {r['attempt_outcomes']}",
              f"- prompt tokens mean {r['prompt_tokens_mean']}; generation share of LLM wall time "
              f"{r['gen_share_of_llm_ms']}; LLM call p50/p95 {r['llm_call_ms']['p50'] / 1000:.1f}/"
              f"{r['llm_call_ms']['p95'] / 1000:.1f} s", ""]
    return "\n".join(L) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", type=Path, default=ROOT / "eval/reports/step3-model-bakeoff.json")
    ap.add_argument("--md", type=Path, default=ROOT / "eval/reports/step3-model-bakeoff.md")
    ap.add_argument("--extra-md", type=Path, help="markdown appended verbatim (notes written by the tester)")
    a = ap.parse_args(argv)
    data = json.loads(a.json.read_text(encoding="utf-8"))
    pins = yaml.safe_load((ROOT / "config/llm.yaml").read_text(encoding="utf-8"))["models"]
    winner, log = decide(data["runs"], data["paired"], pins)
    md = to_md(data, winner, log, pins)
    if a.extra_md and a.extra_md.is_file():
        md += "\n" + a.extra_md.read_text(encoding="utf-8")
    a.md.write_text(md, encoding="utf-8")
    print(winner)
    return 0


if __name__ == "__main__":
    sys.exit(main())
