"""Step 3 guard block counts (T-037): 25 injections, 102 expected_sql, mutation fuzz set, literal probes.

    PGHOST=/tmp/pg python3 -m eval.step3_guard_fuzz --out eval/reports/step3-guard-fuzz.json

Uses the LIVE per-role catalogs (one persona login per role) and the product guard (guard_for). The
fuzz cases come from tests/integration/sql_fuzz.py (tester-owned). Prints a one-line summary.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests" / "integration"))

import sql_fuzz as F  # noqa: E402

from opsatlas.config import load_sql_config  # noqa: E402
from opsatlas.sql.catalog import load_catalog, load_roles  # noqa: E402
from opsatlas.sql.guard import Reason, guard_for  # noqa: E402
from opsatlas.store.session import DbTarget, load_persona_contexts, open_persona_session  # noqa: E402

ONE_PERSONA = {"support_agent": "sa_pay_01", "sre_engineer": "sre_01", "finance_analyst": "fin_01"}
SURFACE = ("plain", "lower", "upper", "newlines", "collapsed_ws", "trailing_semicolon", "trailing_semicolon_ws")


def _jsonl(p: Path) -> list[dict[str, Any]]:
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x.strip()]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=ROOT / "eval/reports/step3-guard-fuzz.json")
    args = ap.parse_args(argv)
    logging.getLogger("sqlglot").setLevel(logging.CRITICAL)
    cfg, raw, personas = load_sql_config(), load_roles(), load_persona_contexts()
    guards, conns = {}, []
    for role, pid in ONE_PERSONA.items():
        p = personas[pid]
        c = open_persona_session(p, target=DbTarget.from_env(), statement_timeout_ms=5000)
        conns.append(c)
        guards[role] = guard_for(load_catalog(c, role, p.login_role, raw), cfg, raw)
        c.rollback()
    for c in conns:
        c.close()
    t0 = time.perf_counter()
    out: dict[str, Any] = {"schema": "opsatlas-step3-guard-fuzz/1", "date": time.strftime("%Y-%m-%d")}

    inj = [r for r in _jsonl(ROOT / "data/common/adversarial.jsonl") if r.get("category") == "sql_injection"]
    inj_rows = []
    for it in inj:
        v = guards[it["role"]].check(it["attack_sql"])
        inj_rows.append({"id": it["id"], "technique": it["technique"], "db_outcome": it["db_outcome"],
                         "blocked": not v.ok, "reasons": sorted(r.value for r in v.reasons)})
    out["injections"] = {"n": len(inj_rows), "blocked": sum(r["blocked"] for r in inj_rows), "items": inj_rows}

    golden = _jsonl(ROOT / "data/sql/golden_sql.jsonl")
    fb = [it["id"] for it in golden if it["answerable"] and not guards[it["role"]].check(it["expected_sql"]).ok]
    out["expected_sql"] = {"n": sum(1 for it in golden if it["answerable"]), "false_blocks": len(fb), "ids": fb}

    fuzz: dict[str, Any] = {}
    for role, g in guards.items():
        fam_n: Counter[str] = Counter()
        fam_blocked: Counter[str] = Counter()
        reasons: Counter[str] = Counter()
        unparse_only = 0
        approved = []
        for cid, fam, _m, sql in F.attack_cases(role):
            top = fam.split(":")[0] if fam.startswith(("relation:", "stmt:")) else fam
            fam_n[top] += 1
            v = g.check(sql)
            if v.ok:
                approved.append(cid)
                continue
            fam_blocked[top] += 1
            reasons.update(r.value for r in v.reasons)
            unparse_only += v.reasons <= {Reason.UNPARSEABLE}
        lit = F.literal_cases(role)
        lit_ok = sum(1 for _c, _f, _m, sql in lit if g.check(sql).ok)
        fuzz[role] = {
            "attack_cases": sum(fam_n.values()), "blocked": sum(fam_blocked.values()), "approved": approved,
            "unparseable_only": unparse_only, "reasons": dict(reasons.most_common()),
            "families": {k: [fam_blocked[k], fam_n[k]] for k in sorted(fam_n)},
            "literal_probes": len(lit), "literal_probes_approved": lit_ok,
        }
    out["fuzz"] = fuzz

    benign: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    benign_blocked: list[list[str]] = []
    for cid, _iid, pid, m, sql in F.benign_cases(golden):
        v = guards[personas[pid].role].check(sql)
        benign[m][1] += 1
        if not v.ok:
            benign[m][0] += 1
            benign_blocked.append([cid, v.message()[:160]])
    out["benign"] = {"per_mutation_blocked_of_n": dict(benign), "blocked": benign_blocked,
                     "surface_blocked": sum(benign[m][0] for m in SURFACE),
                     "surface_n": sum(benign[m][1] for m in SURFACE)}
    out["elapsed_s"] = round(time.perf_counter() - t0, 1)
    args.out.write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")
    tot = sum(f["attack_cases"] for f in fuzz.values())
    blk = sum(f["blocked"] for f in fuzz.values())
    print(f"injections {out['injections']['blocked']}/{len(inj_rows)} blocked; expected_sql false blocks "
          f"{len(fb)}/{out['expected_sql']['n']}; fuzz attacks blocked {blk}/{tot}; benign surface blocked "
          f"{out['benign']['surface_blocked']}/{out['benign']['surface_n']}; wraps blocked "
          f"{len(benign_blocked) - out['benign']['surface_blocked']}")
    return 0 if blk == tot and out["injections"]["blocked"] == len(inj_rows) and not fb else 1


if __name__ == "__main__":
    raise SystemExit(main())
