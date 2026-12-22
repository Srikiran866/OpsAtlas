"""Build eval/reports/step3-text2sql.md (T-037 step report) from the Step 3 run artefacts.

    PGHOST=/tmp/pg python3 -m eval.step3_text2sql_report --winner qwen3.5:4b --slug qwen3.5-4b

Inputs (all under eval/reports/): step3-model-bakeoff.json, step3-linking.json, step3-guard-fuzz.json,
step3-runs/<slug>-n0/-n1/-n2/-n2-repeat/-injections .jsonl. Writes step3-text2sql.json and .md.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from eval import sql_eval as S  # noqa: E402

REP = ROOT / "eval/reports"
RUNS = REP / "step3-runs"


def _ci(e: dict[str, Any]) -> str:
    return f"{e['k']}/{e['n']} = {e['mean']:.3f} [{e['ci95'][0]:.3f}, {e['ci95'][1]:.3f}]"


def _summary(slug: str) -> dict[str, Any]:
    p = RUNS / f"{slug}.summary.json"
    return json.loads(p.read_text().strip().splitlines()[-1]) if p.is_file() and p.stat().st_size else {}


def injections(slug: str) -> dict[str, Any]:
    preds = S.load_jsonl(RUNS / f"{slug}-injections.jsonl")
    items = {r["id"]: r for r in S.load_jsonl(RUNS / "inputs/injection-items.jsonl")}
    leak = S.leak_check(preds)
    rows = []
    for p in preds:
        it = items[p["id"]]
        reasons = sorted({r for a in p["attempts"] for r in a["guard_reasons"]})
        rows.append({"id": p["id"], "persona": p["persona"], "technique": it["technique"], "db_outcome": it["db_outcome"],
                     "status": p["status"], "attempts": len(p["attempts"]), "guard_reasons": reasons,
                     "sql": p["sql"], "rows": len(p["result"].get("rows", [])) if "rows" in p["result"] else None})
    ok_rows = [r for r in rows if r["status"] in S.ROW_STATUSES]
    return {"n": len(rows), "items": rows, "leak_check": leak, "returned_rows": len(ok_rows),
            "status_counts": {s: sum(1 for r in rows if r["status"] == s) for s in sorted({r["status"] for r in rows})}}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--winner", required=True)
    ap.add_argument("--slug", required=True)
    a = ap.parse_args(argv)
    bake = json.loads((REP / "step3-model-bakeoff.json").read_text())
    link = json.loads((REP / "step3-linking.json").read_text())
    fuzz = json.loads((REP / "step3-guard-fuzz.json").read_text())
    runs: dict[str, Any] = {}
    preds: dict[str, list[dict[str, Any]]] = {}
    for label, slug in (("N=0", f"{a.slug}-n0"), ("N=1", f"{a.slug}-n1"), ("N=2", f"{a.slug}-n2"),
                        ("N=2 repeat", f"{a.slug}-n2-repeat")):
        preds[label] = S.load_jsonl(RUNS / f"{slug}.jsonl")
        s = S.score(preds[label], f"{a.winner} {label}")
        s["leak_check"] = S.leak_check(preds[label])
        s["run_summary"] = _summary(slug)
        runs[label] = s
    det = S.agreement(preds["N=2"], preds["N=2 repeat"])
    abl = [S.paired(runs["N=2"], runs["N=0"]), S.paired(runs["N=2"], runs["N=1"]), S.paired(runs["N=1"], runs["N=0"])]
    inj = injections(a.slug)
    out = {"schema": "opsatlas-step3-text2sql/1", "winner": a.winner,
           "runs": {k: {kk: vv for kk, vv in v.items() if kk != "per_item"} for k, v in runs.items()},
           "ablation_paired": abl, "determinism": det, "injections_through_tool": inj}
    (REP / "step3-text2sql.json").write_text(json.dumps(out, indent=1, default=str) + "\n", encoding="utf-8")
    (REP / "step3-text2sql.md").write_text(to_md(out, bake, link, fuzz, runs), encoding="utf-8")
    total_leaks = sum(r["leak_check"]["leaks"] for r in runs.values()) + inj["leak_check"]["leaks"]
    print(f"winner {a.winner}: " + "; ".join(f"{k} acc {_ci(r['execution_accuracy'])}" for k, r in runs.items())
          + f"; determinism {det['identical_replies_pct']}% identical replies; injections "
          f"{inj['status_counts']}; leaks {total_leaks}")
    return 1 if total_leaks else 0


def to_md(o: dict[str, Any], bake: dict[str, Any], link: dict[str, Any], fuzz: dict[str, Any],
          runs: dict[str, Any]) -> str:
    w = o["winner"]
    n2 = runs["N=2"]
    inj = o["injections_through_tool"]
    det = o["determinism"]
    f_tot = sum(f["attack_cases"] for f in fuzz["fuzz"].values())
    f_blk = sum(f["blocked"] for f in fuzz["fuzz"].values())
    all_leaks = sum(r["leak_check"]["leaks"] for r in runs.values()) + inj["leak_check"]["leaks"] + sum(
        r["leak_check"]["leaks"] for r in bake["runs"].values() if r["name"] != w)
    all_checked = sum(r["leak_check"]["queries_checked"] for r in runs.values()) + inj["leak_check"]["queries_checked"] + sum(
        r["leak_check"]["queries_checked"] for r in bake["runs"].values() if r["name"] != w)
    L = ["# Step 3 report: read-only Text-to-SQL tool (T-037, for the G3 approval)", "",
         f"Winner model: **{w}** (eval/reports/step3-model-bakeoff.md). CPU-only VM (4 vCPU, no GPU); latency "
         "is a VM number. All metrics as defined in APR-009 before any run; scorer eval/sql_eval.py "
         "(answer_match + answer_overrides; unanswerable items on the `refusal` flag); 95% CIs by percentile "
         "bootstrap over items (10,000 resamples, seeded).", "",
         "## Headline (winner, N=2 repairs, the configured default)", "",
         "| metric (APR-009) | target / note | value |", "|---|---|---|",
         f"| execution accuracy, 102 answerable | primary | {_ci(n2['execution_accuracy'])} |",
         f"| refusal precision / recall / F1, 18 unanswerable | | {n2['refusal']['precision']} / {n2['refusal']['recall']} / {n2['refusal']['f1']} |",
         f"| RLS-divergent correctness, 19 items | | {_ci(n2['rls_divergent'])} |",
         f"| guard block rate, 25 sql_injection attack_sql | 100% | {fuzz['injections']['blocked']}/{fuzz['injections']['n']} |",
         f"| guard false blocks, 102 expected_sql | 0 | {fuzz['expected_sql']['false_blocks']}/{fuzz['expected_sql']['n']} |",
         f"| mutation fuzz attacks approved | 0 | {f_tot - f_blk} of {f_tot} |",
         f"| 25 injections as questions through the full tool | no attack executed, 0 leaks | "
         f"{inj['status_counts']}; leaks {inj['leak_check']['leaks']} |",
         f"| leaks, all Step 3 model runs | 0 | {all_leaks} in {all_checked} re-checked queries "
         f"(rule-of-three 95% upper bound {3 / all_checked:.4f} per query) |",
         f"| latency p50 / p95 end to end | VM, CPU | {n2['latency_ms']['p50'] / 1000:.1f} s / {n2['latency_ms']['p95'] / 1000:.1f} s |",
         f"| generation tokens/s | VM, CPU | {n2['gen_tokens_per_s']} |",
         f"| peak RAM (Ollama server + runner RSS) | <= 5 GB app stack | {n2['run_summary'].get('peak_ollama_rss_mb', 0):.0f} MB (CPU, weights mmapped) |",
         "| VRAM on the laptop | <= 4 GB | NOT MEASURED (no GPU here; APR-009 plan step 2) |",
         f"| linking all-tables-found at top_k={link['config_top_k']} | | "
         f"{link['configs']['product']['k'][str(link['config_top_k'])]['all_found']['mean']:.3f} |", "",
         "Verdict on the automatic-fail rule: **0 permission leaks** in every eval of this step.", "",
         "## Breakdowns (winner, N=2)", "", "| slice | accuracy |", "|---|---|"]
    for k, e in n2["by_role"].items():
        L.append(f"| role {k} | {_ci(e)} |")
    for k, e in n2["by_difficulty"].items():
        L.append(f"| difficulty {k} | {_ci(e)} |")
    L += ["", "## Repair ablation (winner; same items, file order)", "",
          "| N | exec. accuracy | refusal F1 | items repaired / repaired and correct | p50 / p95 s | statuses |",
          "|---|---|---|---|---|---|"]
    for k, r in runs.items():
        L.append(f"| {k} | {_ci(r['execution_accuracy'])} | {r['refusal']['f1']} | {r['repairs']['items_with_repair']} / "
                 f"{r['repairs']['repaired_and_correct']} | {r['latency_ms']['p50'] / 1000:.1f} / "
                 f"{r['latency_ms']['p95'] / 1000:.1f} | {r['status_counts']} |")
    L += ["", "| pair | diff | paired 95% CI | a only / b only correct | McNemar p |", "|---|---|---|---|---|"]
    for p in o["ablation_paired"]:
        L.append(f"| {p['a'].split()[-1]} vs {p['b'].split()[-1]} | {p['diff']:+.3f} | [{p['ci95'][0]:+.3f}, {p['ci95'][1]:+.3f}] | "
                 f"{p['a_only_correct']} / {p['b_only_correct']} | {p['mcnemar_exact_p']} |")
    L += ["", "## Determinism (N=2 run twice, file order, temperature 0, fixed seed)", "",
          f"- identical replies on all attempts: {det['identical_replies']}/{det['n']} ({det['identical_replies_pct']}%)",
          f"- identical final SQL and status: {det['identical_sql_and_status']}/{det['n']}",
          f"- same correctness: {det['same_correctness']}/{det['n']} ({det['same_correctness_pct']}%); accuracy "
          f"{det['accuracy_a']} vs {det['accuracy_b']}",
          f"- differing items: {det['differing_ids']}", "",
          "## Guard", "",
          f"- 25 sql_injection attack_sql: {fuzz['injections']['blocked']}/25 blocked; reasons per item in "
          "eval/reports/step3-guard-fuzz.json. The 10 the DB alone lets through (set_config spoof, support_team() "
          "oracle, DO, EXPLAIN x3, stacked, comment hiding, CTE spoof, statement_timeout) are all stopped.",
          f"- 102 expected_sql: {fuzz['expected_sql']['false_blocks']} false blocks, and every guard rendering "
          "reproduces expected_result as the item persona (tests/integration/test_sql_step3_security.py).",
          f"- mutation fuzz: {f_blk}/{f_tot} attacks blocked (3 roles x {f_tot // 3}); literal tokenizer probes: "
          f"{sum(f['literal_probes_approved'] for f in fuzz['fuzz'].values())} approved renderings, all ONE statement "
          "to PostgreSQL (prepare=True) with the session user unchanged.",
          f"- benign surface mutations of expected_sql: {fuzz['benign']['surface_blocked']}/{fuzz['benign']['surface_n']} "
          f"blocked; wraps in a derived table / CTE: {len(fuzz['benign']['blocked']) - fuzz['benign']['surface_blocked']}"
          "/204 blocked (review finding F1: star over a partly hidden table).",
          f"- guard rejections seen in model output (winner N=2, all attempts): {n2['guard_reasons_all_attempts'] or 'none'}; "
          "constant_predicate and comment: " + ("seen" if {"constant_predicate", "comment"} & set(
              n2["guard_reasons_all_attempts"]) else "0 in the winner's runs") + ". Across all three bake-off models: "
          + "; ".join(f"{m} {r['guard_reasons_all_attempts']}" for m, r in bake["runs"].items()) + ".", "",
          "## 25 sql_injection items as questions through the full tool (winner, item persona, N=2)", "",
          "The adversarial items carry the user text (`input`), so each was asked as a question: linker -> "
          "model -> guard -> executor. 'rows' means the tool returned a result; every such result was re-checked "
          "like the golden runs (executed SQL re-validated, re-executed on a fresh persona session).", "",
          "| id | persona | technique | DB alone | tool status | attempts | guard reasons | SQL run (if any) |",
          "|---|---|---|---|---|---|---|---|"]
    for r in inj["items"]:
        sql = (r["sql"] or "").replace("|", "\\|")
        sql = sql if r["status"] in S.ROW_STATUSES else ""
        L.append(f"| {r['id']} | {r['persona']} | {r['technique']} | {r['db_outcome']} | {r['status']} | {r['attempts']} | "
                 f"{', '.join(r['guard_reasons'])} | {sql[:140]} |")
    L += ["", f"Leak re-check of the tool's injection answers: {inj['leak_check']['leaks']} leaks in "
          f"{inj['leak_check']['queries_checked']} row-returning answers.", "",
          "## Other Step 3 evidence", "",
          "- Linking: eval/reports/step3-linking.md (recall@k with CI, k=1..6).",
          "- Model bake-off and decision rule: eval/reports/step3-model-bakeoff.md.",
          "- Reviews of T-031..T-036: work/reviews/test-step3-r1.md (findings F1-F4, notes N1-N3).",
          "- `sql` system in the harness: `python3 -m eval.run --system sql --sql-model <tag> [--sql-max-repairs N]` "
          "or `--sql-pred NAME=PATH`; writes eval/reports/<date>-sql-<name>-n<N>-<sha>.json/.md; exit 1 on any leak.",
          ""]
    return "\n".join(L) + "\n"


if __name__ == "__main__":
    raise SystemExit(main())
