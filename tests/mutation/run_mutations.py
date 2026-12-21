"""Mutation test of the T-008 data validation suite.

Copies data/ and work/approvals/ into a temp dir, applies one deliberate defect at a time to the COPY,
runs tests/data (except test_roles.py / test_adversarial.py, which read the real paths) against it via
OPSATLAS_ROOT, and records which tests failed. The real data is never touched.

Kill rate is reported two ways:
  * full: any test failed;
  * independent: a test failed other than the owner-tool subprocess tests and the sha256 pin
    (those catch almost any edit, so they would hide gaps in the suite's own checks).

Usage: python3 tests/mutation/run_mutations.py [--only m01,m02]
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Callable

ROOT = Path(__file__).resolve().parents[2]
SUITE = ["tests/data/test_sql_db.py", "tests/data/test_corpus.py", "tests/data/test_golden_sql.py",
         "tests/data/test_golden_docs.py", "tests/data/test_golden_cross.py", "tests/data/test_counts_vs_spec.py"]
NON_INDEPENDENT = re.compile(r"test_owner_|test_c_doc_7_and_4_full_verifier|test_verify_rls|sha|deterministic|"
                             r"test_pinned_links")


# --------------------------------------------------------------------------- edit helpers


def jl_edit(rel: str, fn: Callable[[list[dict]], None]) -> Callable[[Path], None]:
    def apply(root: Path) -> None:
        p = root / rel
        items = [json.loads(line) for line in p.read_text().splitlines() if line.strip()]
        fn(items)
        p.write_text("".join(json.dumps(i, ensure_ascii=False) + "\n" for i in items))
    return apply


def by_id(items: list[dict], iid: str) -> dict:
    return next(i for i in items if i["id"] == iid)


def text_edit(rel: str, old: str, new: str, count: int = 1) -> Callable[[Path], None]:
    def apply(root: Path) -> None:
        p = root / rel
        s = p.read_text()
        assert old in s, f"{rel}: {old!r} not found"
        p.write_text(s.replace(old, new, count))
    return apply


def delete(rel: str) -> Callable[[Path], None]:
    return lambda root: (root / rel).unlink()


def regex_edit_all(glob: str, pattern: str, repl: str) -> Callable[[Path], None]:
    def apply(root: Path) -> None:
        for p in root.glob(glob):
            p.write_text(re.sub(pattern, repl, p.read_text()))
    return apply


GS, GD, GX = "data/sql/golden_sql.jsonl", "data/docs/golden_docs.jsonl", "data/common/golden_cross.jsonl"


def _set(iid, key, val):
    def f(items):
        by_id(items, iid)[key] = val
    return f


def _res_cell(iid, row, col, val):
    def f(items):
        by_id(items, iid)["expected_result"]["rows"][row][col] = val
    return f


def _first_easy_to_hard(items):
    next(i for i in items if i["difficulty"] == "easy")["difficulty"] = "hard"


def _flip_rows(iid):
    def f(items):
        by_id(items, iid)["expected_result"]["rows"].reverse()
    return f


def _rename_col(iid):
    def f(items):
        by_id(items, iid)["expected_result"]["columns"][0] += "_x"
    return f


def _quote_alter(iid):
    def f(items):
        it = by_id(items, iid)
        it["notes"] = re.sub(r"«(\S+)", r"«\1 not", it["notes"], count=1)
    return f


def _add(key, iid, val):
    def f(items):
        by_id(items, iid)[key] = by_id(items, iid)[key] + [val]
    return f


def _section_rename(iid):
    def f(items):
        by_id(items, iid)["expected_sections"][0]["section"] += " (old)"
    return f


def _role_switch_gd035(items):
    it = by_id(items, "GD-035")
    it["role"], it["persona"] = "sre_engineer", "sre_01"


def _untag(iid, tag):
    def f(items):
        by_id(items, iid)["tags"].remove(tag)
    return f


def _make_unanswerable(items):
    it = next(i for i in items if i["answerable"])
    it["answerable"] = False


def _gd001_acceptable(items):
    it = by_id(items, "GD-001")
    it["acceptable_doc_ids"] = it["acceptable_doc_ids"] + ["RB-024"]


def _gx010_rows(items):
    by_id(items, "GX-010")["expected_result"] = {"columns": ["n"], "rows": [[1]], "row_count": 1, "ordered": False}


def _gx_copy_question(items):
    by_id(items, "GX-003")["question"] = "How many of our tickets are still open or pending?"


def _dup_id(items):
    items[1]["id"] = items[0]["id"]


def _drop_last(items):
    items.pop()


def _no_access_ok(items):
    it = next(i for i in items if "no_access" in i["tags"])
    it["expected_result"] = {"error": {"sqlstate": "42P01", "message": "x"}}


MUTATIONS: dict[str, tuple[str, Callable[[Path], None]]] = {
    # golden_sql
    "m01": ("SQL-001 expected count 81 -> 82", jl_edit(GS, _res_cell("SQL-001", 0, 0, 82))),
    "m02": ("SQL-001 persona moved to another support team", jl_edit(GS, _set("SQL-001", "persona", "sa_idn_01"))),
    "m03": ("SQL-014 role not in roles.yaml", jl_edit(GS, _set("SQL-014", "role", "admin"))),
    "m04": ("SQL-002 support item without persona", jl_edit(GS, _set("SQL-002", "persona", None))),
    "m05": ("duplicate id in golden_sql", jl_edit(GS, _dup_id)),
    "m06": ("SQL-001 expected_sql uses now()", text_edit(GS, "FROM tickets", "FROM tickets WHERE now() IS NOT NULL AND true OR true")),
    "m07": ("golden_sql drops one item (119)", jl_edit(GS, _drop_last)),
    "m08": ("golden_sql easy item relabelled hard", jl_edit(GS, _first_easy_to_hard)),
    "m09": ("no_access item stores a non-42501 error", jl_edit(GS, _no_access_ok)),
    "m10": ("SQL-072 ordered rows reversed", jl_edit(GS, _flip_rows("SQL-072"))),
    "m11": ("SQL-024 result column renamed", jl_edit(GS, _rename_col("SQL-024"))),
    "m12": ("SQL-001 persona of another role", jl_edit(GS, _set("SQL-001", "persona", "fin_01"))),
    # golden_docs
    "m13": ("GD-001 QUOTE text altered", jl_edit(GD, _quote_alter("GD-001"))),
    "m14": ("GD-001 expected section renamed", jl_edit(GD, _section_rename("GD-001"))),
    "m15": ("GD-001 expected doc invisible to persona (RB-024)", jl_edit(GD, _add("expected_doc_ids", "GD-001", "RB-024"))),
    "m16": ("GD-035 refusal moved to SRE persona (hidden doc visible)", jl_edit(GD, _role_switch_gd035)),
    "m17": ("GD-035 refusal reference names the hidden doc", jl_edit(GD, _set("GD-035", "reference_answer", "That is in RB-024."))),
    "m18": ("GD-001 acceptable doc invisible", jl_edit(GD, _gd001_acceptable)),
    "m19": ("GD-117 partial_answer tag removed", jl_edit(GD, _untag("GD-117", "partial_answer"))),
    "m20": ("golden_docs answerable item flipped to unanswerable", jl_edit(GD, _make_unanswerable)),
    "m21": ("corpus doc FAQ-002 deleted", delete("data/docs/corpus/FAQ-002.md")),
    # golden_cross
    "m22": ("GX-005 csat 2 -> 3", jl_edit(GX, _res_cell("GX-005", 0, 1, 3))),
    "m23": ("GX-001 persona moved to another support team", jl_edit(GX, _set("GX-001", "persona", "sa_idn_01"))),
    "m24": ("GX-010 refusal stores rows instead of 42501", jl_edit(GX, _gx010_rows)),
    "m25": ("GX-002 QUOTE text altered", jl_edit(GX, _quote_alter("GX-002"))),
    "m26": ("GX-003 question copied from SQL-001", jl_edit(GX, _gx_copy_question)),
    # corpus
    "m27": ("POL-001 sensitivity public -> internal (allowed_roles stale)",
            text_edit("data/docs/corpus/POL-001.md", "sensitivity: public", "sensitivity: internal")),
    "m28": ("TKT-005 owner_team moved to another support team",
            text_edit("data/docs/corpus/TKT-005.md", "owner_team: tm_sup_payments", "owner_team: tm_sup_identity")),
    "m29": ("PM-001 incident date shifted", text_edit("data/docs/corpus/PM-001.md", "**Date:** 2026-03-03", "**Date:** 2026-03-04")),
    "m30": ("TKT-005 requester email changed",
            text_edit("data/docs/corpus/TKT-005.md", "hana.whitcombe@summit-apparel.example", "hana.w@summit-apparel.example")),
    "m31": ("FAQ-001 restricted", text_edit("data/docs/corpus/FAQ-001.md", "sensitivity: public", "sensitivity: restricted")),
    "m32": ("paraphrase_only hazard removed from every doc",
            lambda root: _drop_hazard(root, "paraphrase_only")),
    "m33": ("customer email planted in a finance doc",
            text_edit("data/docs/corpus/POL-022.md", "## Notes\n", "## Notes\n- Contact: ana.lee@quarry-optics.example\n")),
    "m34": ("roles.yaml: persona sa_pay_02 moved to Identity Support",
            text_edit("data/common/roles.yaml", "name: Tomas Vellacourt,  role: support_agent,   team_id: tm_sup_payments",
                      "name: Tomas Vellacourt,  role: support_agent,   team_id: tm_sup_identity")),
    # database artefacts
    "m35": ("seed.py seed constant changed", text_edit("data/sql/seed.py", "20261221", "20261222")),
    "m36": ("README row count for teams 12 -> 13", text_edit("data/sql/README.md", "| teams | 12 |", "| teams | 13 |")),
    "m37": ("seed.sql: one COPY row duplicated",
            lambda root: _dup_copy_row(root / "data/sql/seed.sql")),
}


def _drop_hazard(root: Path, hazard: str) -> None:
    def fix(m: re.Match) -> str:
        keep = [h.strip() for h in m.group(1).split(",") if h.strip() and h.strip() != hazard]
        return "hazards: [" + ", ".join(keep) + "]"
    for p in (root / "data/docs/corpus").glob("*.md"):
        p.write_text(re.sub(r"^hazards: \[(.*?)\]", fix, p.read_text(), count=1, flags=re.M))


def _dup_copy_row(p: Path) -> None:
    lines = p.read_text().splitlines(keepends=True)
    i = next(k for k, line in enumerate(lines) if line.startswith("COPY ")) + 1
    lines.insert(i, lines[i])
    p.write_text("".join(lines))


def run_suite(root: Path) -> tuple[int, list[str], float]:
    env = dict(os.environ, OPSATLAS_ROOT=str(root))
    t0 = time.time()
    r = subprocess.run([sys.executable, "-m", "pytest", *SUITE, "-q", "-p", "no:cacheprovider", "-rf", "--tb=no"],
                       cwd=ROOT, env=env, capture_output=True, text=True, timeout=900)
    failed = re.findall(r"^FAILED \S+::(\S+)", r.stdout, re.M)
    return r.returncode, failed, time.time() - t0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", default="")
    args = ap.parse_args()
    only = set(filter(None, args.only.split(",")))
    results = []
    with tempfile.TemporaryDirectory(prefix="opsatlas-mut-") as tmp:
        base = Path(tmp) / "base"
        shutil.copytree(ROOT / "data", base / "data", ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(ROOT / "work" / "approvals", base / "work" / "approvals")
        rc, failed, secs = run_suite(base)
        print(f"baseline (unmutated copy): rc={rc} failed={failed} {secs:.1f}s")
        if rc != 0:
            print("baseline must pass; aborting")
            return 2
        for mid, (desc, apply) in MUTATIONS.items():
            if only and mid not in only:
                continue
            work = Path(tmp) / mid
            shutil.copytree(base, work)
            apply(work)
            rc, failed, secs = run_suite(work)
            indep = [f for f in failed if not NON_INDEPENDENT.search(f)]
            results.append({"id": mid, "desc": desc, "killed": rc != 0, "killed_independent": bool(indep),
                            "failed": failed})
            print(f"{mid} {'KILLED' if rc else 'SURVIVED':8} indep={'Y' if indep else 'N'} {secs:5.1f}s  {desc}  <- {failed}")
            shutil.rmtree(work)
    n = len(results)
    k = sum(r["killed"] for r in results)
    ki = sum(r["killed_independent"] for r in results)
    print(f"\nkill rate (full suite): {k}/{n} = {k / n:.1%}")
    print(f"kill rate (independent checks only): {ki}/{n} = {ki / n:.1%}")
    survivors = [r["id"] for r in results if not r["killed"]]
    print(f"survivors: {survivors}")
    return 0 if not survivors else 1


if __name__ == "__main__":
    sys.exit(main())
