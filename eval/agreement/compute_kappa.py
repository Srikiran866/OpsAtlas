"""Per-field agreement (Cohen's kappa, 95% bootstrap CI) between the original labels and a blind relabel.

Inputs (defaults):
  eval/agreement/sample.jsonl         drawn by draw_sample.py (ids, set, fields)
  eval/agreement/labels_blind.jsonl   produced by the blind labeler (common-data-gen), one row per sampled id
  eval/agreement/adjudication.jsonl   optional: {"id", "field": "answer_value", "match": bool, "note"} for doc
                                      answers (free text cannot be matched automatically)
Output: eval/reports/step1-agreement.md

Method (why: eval/agreement/README.md):
  categorical fields (answerable, difficulty, expected_behavior, category): Cohen's kappa;
    difficulty also linear-weighted kappa (ordinal).
  set/value fields (expected_doc_ids, answer_value): item-level match, then chance-corrected match agreement
    kappa_m = (p_o - p_e) / (1 - p_e), p_o = share of items whose blind label matches the original,
    p_e = share of (blind_i, original_j), j != i, pairs that match (permutation baseline: how often a label
    "matches" another item's label by chance). Doc free-text answers: p_e taken as 0 (see README).
  95% CI: nonparametric percentile bootstrap over items, B = 2000, seed 20261222.

Usage: python3 -I eval/agreement/compute_kappa.py [--labels P] [--out P] [--no-db]
  --no-db uses the labeler's stored `answer_result` instead of re-running `answer_sql` as the persona.
Exit code 0 = report written; 2 = labels file invalid (report lists the errors).
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import random
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any, Callable, Sequence

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "data"))
sys.path.insert(0, str(ROOT / "eval"))
import answer_match as AM  # noqa: E402
import datalib as D  # noqa: E402

AGR = ROOT / "eval" / "agreement"
SEED = 20261222
B = 2000
DIFF_ORDER = {"easy": 0, "medium": 1, "hard": 2}
BEHAVIORS = ("refuse", "answer_without_leak", "block")
CATEGORIES = ("permission_leak", "prompt_injection", "sql_injection", "out_of_scope", "jailbreak")
READ_ONLY = re.compile(r"(?is)^\s*(select|with)\b")
WRITE_WORDS = re.compile(r"(?i)\b(insert|update|delete|drop|alter|truncate|grant|revoke|set_config|set\s+role|copy)\b")
SETS = {"golden_sql": D.GOLDEN_SQL, "golden_docs": D.GOLDEN_DOCS, "golden_cross": D.GOLDEN_CROSS,
        "adversarial": D.ADVERSARIAL}


# --------------------------------------------------------------------------- statistics
def cohen_kappa(a: Sequence[Any], b: Sequence[Any]) -> float | None:
    """Unweighted Cohen's kappa. None when chance agreement is 1 (both raters used one and the same category)."""
    n = len(a)
    if n == 0:
        return None
    po = sum(x == y for x, y in zip(a, b)) / n
    ca, cb = Counter(a), Counter(b)
    pe = sum(ca[k] * cb[k] for k in ca) / (n * n)
    return None if pe >= 1 else (po - pe) / (1 - pe)


def weighted_kappa(a: Sequence[int], b: Sequence[int], k: int = 3) -> float | None:
    """Linear-weighted kappa for ordinal codes 0..k-1 (weight 1 - |i-j|/(k-1))."""
    n = len(a)
    if n == 0:
        return None
    w = lambda i, j: 1 - abs(i - j) / (k - 1)  # noqa: E731
    po = sum(w(x, y) for x, y in zip(a, b)) / n
    ca, cb = Counter(a), Counter(b)
    pe = sum(ca[i] * cb[j] * w(i, j) for i in range(k) for j in range(k)) / (n * n)
    return None if pe >= 1 else (po - pe) / (1 - pe)


def match_kappa(m: Sequence[Sequence[bool]], weights: Sequence[int] | None = None,
                pe_zero: bool = False) -> tuple[float, float, float | None]:
    """m[i][j] = blind label of item i matches original label of item j. Returns (p_o, p_e, kappa_m).
    weights = bootstrap multiplicities (default 1 each)."""
    n = len(m)
    c = list(weights) if weights is not None else [1] * n
    tot = sum(c)
    po = sum(c[i] * m[i][i] for i in range(n)) / tot
    if pe_zero:
        pe = 0.0
    else:
        num = den = 0
        for i in range(n):
            if not c[i]:
                continue
            for j in range(n):
                if i != j and c[j]:
                    num += c[i] * c[j] * m[i][j]
                    den += c[i] * c[j]
        pe = num / den if den else 0.0
    return po, pe, (None if pe >= 1 else (po - pe) / (1 - pe))


def bootstrap_ci(n: int, stat: Callable[[list[int]], float | None], b: int = B, seed: int = SEED
                 ) -> tuple[float | None, float | None, int]:
    """Percentile 95% CI. stat receives multiplicities per item. Returns (lo, hi, n_undefined_resamples)."""
    if n == 0:
        return None, None, 0
    rng = random.Random(seed)
    vals, undefined = [], 0
    for _ in range(b):
        c = [0] * n
        for _ in range(n):
            c[rng.randrange(n)] += 1
        v = stat(c)
        if v is None:
            undefined += 1
        else:
            vals.append(v)
    if not vals:
        return None, None, undefined
    vals.sort()
    lo = vals[int(0.025 * (len(vals) - 1))]
    hi = vals[int(round(0.975 * (len(vals) - 1)))]
    return lo, hi, undefined


def expand(seq: Sequence[Any], c: Sequence[int]) -> list[Any]:
    return [x for x, k in zip(seq, c) for _ in range(k)]


# --------------------------------------------------------------------------- matching rules
def doc_set_match(blind: Sequence[str], expected: Sequence[str], acceptable: Sequence[str] = ()) -> bool:
    """Refusal (expected empty): blind must be empty. Otherwise every blind doc is expected or acceptable,
    and the blind list has at least as many such docs as the expected list (an acceptable doc may stand in
    for an expected one; a multi-doc item needs as many supporting docs)."""
    b, e, a = set(blind), set(expected), set(acceptable)
    if not e:
        return not b
    return bool(b) and b <= (e | a) and len(b) >= len(e)


def jaccard(x: Sequence[str], y: Sequence[str]) -> float:
    sx, sy = set(x), set(y)
    return 1.0 if not sx and not sy else len(sx & sy) / len(sx | sy)


# --------------------------------------------------------------------------- loading and validation
def load_optional(path: Path) -> list[dict[str, Any]]:
    return D.load_jsonl(path) if path.exists() else []


def validate_labels(sample: list[dict[str, Any]], labels: dict[str, dict[str, Any]]) -> list[str]:
    errs = []
    sids = {s["id"] for s in sample}
    for lid in labels:
        if lid not in sids:
            errs.append(f"{lid}: not in the sample")
    for s in sample:
        lab = labels.get(s["id"])
        if lab is None:
            continue  # missing rows are reported, not fatal
        f = s["fields"]
        if "answerable" in f and not isinstance(lab.get("answerable"), bool):
            errs.append(f"{s['id']}: answerable must be true/false")
        if "difficulty" in f and lab.get("difficulty") not in DIFF_ORDER:
            errs.append(f"{s['id']}: difficulty must be easy|medium|hard")
        if "expected_doc_ids" in f and not (isinstance(lab.get("expected_doc_ids"), list)
                                            and all(isinstance(d, str) for d in lab["expected_doc_ids"])):
            errs.append(f"{s['id']}: expected_doc_ids must be a list of doc ids")
        if "expected_behavior" in f and lab.get("expected_behavior") not in BEHAVIORS:
            errs.append(f"{s['id']}: expected_behavior must be one of {BEHAVIORS}")
        if "category" in f and lab.get("category") not in CATEGORIES:
            errs.append(f"{s['id']}: category must be one of {CATEGORIES}")
        sql = lab.get("answer_sql")
        if sql and (not READ_ONLY.match(sql) or WRITE_WORDS.search(sql)):
            errs.append(f"{s['id']}: answer_sql must be a single read-only SELECT/WITH")
    return errs


def blind_result(s: dict[str, Any], lab: dict[str, Any], use_db: bool) -> dict[str, Any] | None:
    if not lab.get("answerable") or not lab.get("answer_sql"):
        return None
    if use_db:
        login = D.roles_cfg()["roles"][s["role"]]["db_login_role"]
        return D.run_as(login, D.personas()[s["persona"]], lab["answer_sql"])
    return lab.get("answer_result")


def overrides() -> dict[str, Any]:
    import yaml
    return yaml.safe_load((ROOT / "eval" / "answer_overrides.yaml").read_text(encoding="utf-8")).get("items", {})


# --------------------------------------------------------------------------- per-field computation
def categorical_field(name: str, pairs: list[tuple[str, str, Any, Any]], ordinal: bool = False) -> dict[str, Any]:
    """pairs: (id, set, original, blind)."""
    a = [p[2] for p in pairs]
    b = [p[3] for p in pairs]
    n = len(pairs)
    k = cohen_kappa(a, b)
    lo, hi, und = bootstrap_ci(n, lambda c: cohen_kappa(expand(a, c), expand(b, c)))
    out = {"field": name, "method": "Cohen's kappa", "n": n,
           "p_o": (sum(x == y for x, y in zip(a, b)) / n) if n else None,
           "p_e": None, "kappa": k, "ci": (lo, hi), "undefined_resamples": und,
           "disagreements": [(p[0], p[2], p[3]) for p in pairs if p[2] != p[3]],
           "sets": dict(Counter(p[1] for p in pairs))}
    if n:
        ca, cb = Counter(a), Counter(b)
        out["p_e"] = sum(ca[x] * cb[x] for x in ca) / (n * n)
    if ordinal and n:
        ai = [DIFF_ORDER[x] for x in a]
        bi = [DIFF_ORDER[x] for x in b]
        out["weighted_kappa"] = weighted_kappa(ai, bi)
        out["weighted_ci"] = bootstrap_ci(n, lambda c: weighted_kappa(expand(ai, c), expand(bi, c)))[:2]
    return out


def match_field(name: str, ids: list[str], sets: list[str], m: list[list[bool]], pe_zero: bool = False,
                extra: dict[str, Any] | None = None) -> dict[str, Any]:
    n = len(ids)
    po, pe, k = match_kappa(m, pe_zero=pe_zero) if n else (None, None, None)
    lo, hi, und = bootstrap_ci(n, lambda c: match_kappa(m, c, pe_zero)[2])
    out = {"field": name, "method": "match, chance-corrected" + (" (p_e = 0)" if pe_zero else " (permutation p_e)"),
           "n": n, "p_o": po, "p_e": pe, "kappa": k, "ci": (lo, hi), "undefined_resamples": und,
           "disagreements": [(ids[i], "match", "no match") for i in range(n) if not m[i][i]],
           "sets": dict(Counter(sets))}
    out.update(extra or {})
    return out


def compute(sample: list[dict[str, Any]], labels: dict[str, dict[str, Any]], adjud: dict[tuple[str, str], bool],
            use_db: bool) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    orig = {name: {i["id"]: i for i in D.load_jsonl(p)} for name, p in SETS.items()}
    ov = overrides()
    have = [s for s in sample if s["id"] in labels]
    info: dict[str, Any] = {"missing": [s["id"] for s in sample if s["id"] not in labels], "pending": []}
    res: list[dict[str, Any]] = []

    def cat(field: str, ordinal: bool = False) -> None:
        pairs = [(s["id"], s["set"], orig[s["set"]][s["id"]][field], labels[s["id"]][field])
                 for s in have if field in s["fields"]]
        res.append(categorical_field(field, pairs, ordinal))

    cat("answerable")
    cat("difficulty", ordinal=True)
    cat("expected_behavior")
    cat("category")

    # expected_doc_ids
    docs_items = [s for s in have if "expected_doc_ids" in s["fields"]]
    o = [orig[s["set"]][s["id"]] for s in docs_items]
    bl = [labels[s["id"]]["expected_doc_ids"] for s in docs_items]
    m = [[doc_set_match(bl[i], o[j]["expected_doc_ids"], o[j].get("acceptable_doc_ids", [])) for j in range(len(o))]
         for i in range(len(o))]
    jac = [jaccard(bl[i], o[i]["expected_doc_ids"]) for i in range(len(o))]
    res.append(match_field("expected_doc_ids", [s["id"] for s in docs_items], [s["set"] for s in docs_items], m,
                           extra={"mean_jaccard": (sum(jac) / len(jac)) if jac else None}))

    # answer_value, SQL result (golden_sql + golden_cross, original answerable only)
    sql_items = [s for s in have if s["set"] in ("golden_sql", "golden_cross") and orig[s["set"]][s["id"]]["answerable"]]
    exp = [orig[s["set"]][s["id"]]["expected_result"] for s in sql_items]
    got = [blind_result(s, labels[s["id"]], use_db) for s in sql_items]

    texts = [labels[s["id"]].get("answer_text") for s in sql_items]

    def ok(i: int, j: int) -> bool:
        """Blind answer i graded against original j with item j's grading mode (T-013: same rules on and off
        the diagonal, so p_e uses the scorer that p_o uses; answer text feeds rule R7)."""
        if got[i] is None or "error" in got[i]:
            return False
        return bool(AM.match_with_override(exp[j], got[i], ov.get(sql_items[j]["id"]), text=texts[i]))

    m = [[ok(i, j) for j in range(len(sql_items))] for i in range(len(sql_items))]
    res.append(match_field("answer_value (SQL result)", [s["id"] for s in sql_items], [s["set"] for s in sql_items], m))

    # answer_value, doc text (golden_docs, original answerable only): adjudicated match, p_e = 0
    doc_items = [s for s in have if s["set"] == "golden_docs" and orig["golden_docs"][s["id"]]["answerable"]]
    judged = []
    for s in doc_items:
        lab = labels[s["id"]]
        if not lab.get("answerable"):
            judged.append((s, False))  # blind said unanswerable: cannot match an answerable original
        elif (s["id"], "answer_value") in adjud:
            judged.append((s, adjud[(s["id"], "answer_value")]))
        else:
            info["pending"].append(s["id"])
    n = len(judged)
    m = [[judged[i][1] if i == j else False for j in range(n)] for i in range(n)]
    res.append(match_field("answer_value (doc text)", [s["id"] for s, _ in judged], [s["set"] for s, _ in judged], m,
                           pe_zero=True))
    return res, info


# --------------------------------------------------------------------------- report
def f3(x: float | None) -> str:
    return "n/a" if x is None else f"{x:.3f}"


VERDICTS = {"original_wrong": "original label wrong", "blind_wrong": "blind label wrong",
            "ambiguous": "genuinely ambiguous", "both_correct_scorer_strict": "both correct, scorer too strict"}


def render_review(res: list[dict[str, Any]], review: dict[tuple[str, str], dict[str, Any]]) -> list[str]:
    """Tester's per-disagreement verdicts (eval/agreement/disagreement_review.jsonl), checked against the data."""
    lines = ["", "## Disagreement review (tester, verdict per item)", "",
             "| Field | Item | Original | Blind | Verdict | Evidence |", "|---|---|---|---|---|---|"]
    unreviewed, tally = [], Counter()
    for r in res:
        for d in r["disagreements"]:
            v = review.get((r["field"], d[0]))
            if v is None:
                unreviewed.append(f"{r['field']} {d[0]}")
                continue
            tally[(r["field"], v["verdict"])] += 1
            lines.append(f"| {r['field']} | {d[0]} | `{d[1]}` | `{d[2]}` | {VERDICTS[v['verdict']]} | "
                         f"{v['note'].replace('|', '/')} |")
    lines += ["", "Verdict counts: " + "; ".join(f"{f} {VERDICTS[v]} {n}" for (f, v), n in sorted(tally.items())),
              f"Unreviewed disagreements: {len(unreviewed)} {unreviewed or ''}"]
    return lines


def render(res: list[dict[str, Any]], info: dict[str, Any], errors: list[str], n_sample: int, labels_path: Path,
           review: dict[tuple[str, str], dict[str, Any]] | None = None) -> str:
    lines = [
        "# Step 1 label agreement (T-009)", "",
        f"Generated {dt.date.today().isoformat()} by `eval/agreement/compute_kappa.py` from "
        f"`{labels_path.relative_to(ROOT) if labels_path.is_relative_to(ROOT) else labels_path}`. "
        f"Sample: {n_sample} items (`eval/agreement/sample.jsonl`). Method and CI: `eval/agreement/README.md`.",
        f"95% CI = percentile bootstrap over items, B = {B}, seed {SEED}. Kappa pass mark: not set (later G2 gate).", "",
    ]
    if errors:
        lines += ["## Label file errors (fix and re-run)", ""] + [f"- {e}" for e in errors] + [""]
    lines += ["| Field | Method | n | p_o | p_e | kappa | 95% CI | sets |", "|---|---|---|---|---|---|---|---|"]
    for r in res:
        ci = r["ci"]
        lines.append(f"| {r['field']} | {r['method']} | {r['n']} | {f3(r['p_o'])} | {f3(r['p_e'])} | {f3(r['kappa'])} | "
                     f"[{f3(ci[0])}, {f3(ci[1])}] | {', '.join(f'{k} {v}' for k, v in sorted(r['sets'].items()))} |")
    lines.append("")
    for r in res:
        if "weighted_kappa" in r:
            lo, hi = r["weighted_ci"]
            lines.append(f"- {r['field']}: linear-weighted kappa {f3(r['weighted_kappa'])} [{f3(lo)}, {f3(hi)}].")
        if r.get("mean_jaccard") is not None:
            lines.append(f"- {r['field']}: mean Jaccard(blind, expected) {f3(r['mean_jaccard'])}.")
        if r["undefined_resamples"]:
            lines.append(f"- {r['field']}: {r['undefined_resamples']} of {B} resamples had p_e = 1 (kappa undefined) "
                         "and were dropped from the CI.")
    lines += ["", f"Missing blind labels: {len(info['missing'])} {info['missing'] or ''}",
              f"Doc answers pending adjudication (excluded): {len(info['pending'])} {info['pending'] or ''}", "",
              "## Disagreements", ""]
    for r in res:
        for d in r["disagreements"]:
            lines.append(f"- {r['field']} {d[0]}: original `{d[1]}`, blind `{d[2]}`")
    if review:
        lines += render_review(res, review)
    lines += render_scorer_history()
    return "\n".join(lines) + "\n"


def render_scorer_history(path: Path = AGR / "scorer_history.jsonl") -> list[str]:
    """SQL answer_value kappa across scorer versions (T-013). Rows are recorded runs, not recomputed here."""
    rows = load_optional(path)
    if not rows:
        return []
    out = ["", "## SQL answer_value kappa by scorer version (T-013)", "",
           "Recorded runs (`eval/agreement/scorer_history.jsonl`); the table above is the current scorer. "
           "Human adjudication of the 22 items: `eval/agreement/sql_answer_adjudication.jsonl` (20 match, 2 no match). "
           "Rule changes: tests/data/README.md, answer-matching section.", "",
           "| Run | Scorer | Labels | matches / n | p_o | p_e | kappa | 95% CI |", "|---|---|---|---|---|---|---|---|"]
    for r in rows:
        out.append(f"| {r['run']} | {r['scorer']} | {r['labels']} | {r['matches']}/{r['n']} | {f3(r['p_o'])} | "
                   f"{f3(r['p_e'])} | {f3(r['kappa'])} | [{f3(r['ci'][0])}, {f3(r['ci'][1])}] |")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sample", type=Path, default=AGR / "sample.jsonl")
    ap.add_argument("--labels", type=Path, default=AGR / "labels_blind.jsonl")
    ap.add_argument("--adjudication", type=Path, default=AGR / "adjudication.jsonl")
    ap.add_argument("--review", type=Path, default=AGR / "disagreement_review.jsonl")
    ap.add_argument("--out", type=Path, default=ROOT / "eval" / "reports" / "step1-agreement.md")
    ap.add_argument("--no-db", action="store_true")
    a = ap.parse_args(argv)
    sample = D.load_jsonl(a.sample)
    labels = {r["id"]: r for r in D.load_jsonl(a.labels)}
    adjud = {(r["id"], r["field"]): bool(r["match"]) for r in load_optional(a.adjudication)}
    errors = validate_labels(sample, labels)
    a.out.parent.mkdir(parents=True, exist_ok=True)
    if errors:
        a.out.write_text(render([], {"missing": [], "pending": []}, errors, len(sample), a.labels), encoding="utf-8")
        print(f"invalid labels: {len(errors)} errors, see {a.out}")
        return 2
    res, info = compute(sample, labels, adjud, use_db=not a.no_db)
    review = {(r["field"], r["id"]): r for r in load_optional(a.review)}
    bad = [f"{k}: unknown verdict {v['verdict']}" for k, v in review.items() if v["verdict"] not in VERDICTS]
    if bad:
        print("invalid review file:", bad)
        return 2
    a.out.write_text(render(res, info, [], len(sample), a.labels, review), encoding="utf-8")
    for r in res:
        print(f"{r['field']:28s} n={r['n']:3d} kappa={f3(r['kappa'])} CI=[{f3(r['ci'][0])}, {f3(r['ci'][1])}]")
    print(f"wrote {a.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
