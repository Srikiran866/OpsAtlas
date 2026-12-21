#!/usr/bin/env python3
"""Build and validate data/sql/golden_sql.jsonl (T-004).

Usage:
    python3 data/sql/golden/golden.py build   # run every item as its role, write golden_sql.jsonl
    python3 data/sql/golden/golden.py check   # rerun every stored item and check result, counts, schema

Every item is executed exactly as the app would execute it: a connection as the role's login
(opsatlas_support / opsatlas_sre / opsatlas_finance, never the superuser), one transaction,
`set_config('app.user_id', <persona employee_id>, true)` and `set_config('app.team_id',
<persona team_id>, true)`, then `expected_sql`. Session TimeZone is UTC.

Result encoding (expected_result):
  answerable item:   {"columns": [...], "rows": [[...], ...], "row_count": n, "ordered": bool}
                     numeric -> JSON number (float), date -> "YYYY-MM-DD",
                     timestamptz -> ISO 8601 in UTC, NULL -> null.
                     ordered=false means compare rows as a multiset.
  no_access item:    {"error": {"sqlstate": "42501", "message": "..."}}  (the role's real error)
  no_data item:      expected_sql = null, expected_result = null; the absence is proven by an
                     `evidence` query in items.py that runs as the SAME role (checked here, not
                     stored in the jsonl because the field list is fixed).

Connection: PGHOST (default /tmp/pg), PGDATABASE (default opsatlas). Requires psycopg 3, PyYAML.
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import decimal
import json
import os
import pathlib
import sys
from typing import Any

import psycopg
import yaml

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from items import ITEMS

REPO = HERE.parent.parent.parent
ROLES_YAML = REPO / "data" / "common" / "roles.yaml"
OUT = HERE.parent / "golden_sql.jsonl"

FIELDS = ["id", "question", "role", "persona", "expected_sql", "expected_result", "tables",
          "difficulty", "tags", "answerable", "notes"]
TARGET: dict[str, Any] = {
    "total": 120,
    "per_role": {"support_agent": 40, "sre_engineer": 40, "finance_analyst": 40},
    "unanswerable": 18,
    "difficulty": {"easy": 48, "medium": 48, "hard": 24},
    "min_rls_divergent": 15,
}
KNOWN_TABLES = {"teams", "services", "employees", "customers", "tickets", "deployments",
                "incidents", "oncall_shifts", "vendor_contracts", "cost_records", "budgets"}
# Review data-T-011-r1 N4: no root-cause question on these incidents.
NO_ROOT_CAUSE = {"INC-0519", "INC-0593", "INC-0610", "INC-0638", "INC-0824"}
# T-011 pinned rows: avoid point lookups whose answer is a doc-derived or convention value.
PINNED_INCIDENTS = {"INC-0481", "INC-0497", "INC-0519", "INC-0525", "INC-0578", "INC-0593",
                    "INC-0610", "INC-0621", "INC-0638", "INC-0672", "INC-0736", "INC-0763",
                    "INC-0780", "INC-0796", "INC-0814", "INC-0824", "INC-0825", "INC-0843",
                    "INC-0906"}
FORBIDDEN_SQL = ("now()", "current_date", "current_timestamp", "localtimestamp", "cost_id")


def load_roles() -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    data = yaml.safe_load(ROLES_YAML.read_text())
    personas = {p["persona_id"]: p for p in data["personas"]}
    return data["roles"], personas


def norm(v: Any) -> Any:
    if v is None or isinstance(v, (bool, int, str)):
        return v
    if isinstance(v, float):
        return round(v, 6)
    if isinstance(v, decimal.Decimal):
        exp = v.as_tuple().exponent
        if isinstance(exp, int) and exp >= 0:  # integral numeric (e.g. a count or sum of integers)
            return int(v)
        return round(float(v), 6)
    if isinstance(v, dt.datetime):
        return v.astimezone(dt.timezone.utc).isoformat()
    if isinstance(v, dt.date):
        return v.isoformat()
    if isinstance(v, (list, tuple)):
        return [norm(x) for x in v]
    raise TypeError(f"unsupported result type {type(v).__name__}: {v!r}")


def run(dsn: str, login: str, persona: dict[str, Any], sql: str) -> dict[str, Any]:
    """Run sql as login with the persona's app context. Returns the encoded result."""
    with psycopg.connect(f"{dsn} user={login}", autocommit=False,
                         options="-c TimeZone=UTC") as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT set_config('app.user_id', %s, true), set_config('app.team_id', %s, true)",
                        (persona["employee_id"], persona["team_id"]))
            try:
                cur.execute(sql)  # type: ignore[arg-type]
            except psycopg.Error as e:
                conn.rollback()
                return {"error": {"sqlstate": e.sqlstate, "message": str(e.diag.message_primary)}}
            cols = [d.name for d in cur.description] if cur.description else []
            rows = [norm(list(r)) for r in cur.fetchall()]
        conn.rollback()
    return {"columns": cols, "rows": rows, "row_count": len(rows)}


def encode(item: dict[str, Any], res: dict[str, Any]) -> dict[str, Any]:
    if "error" in res:
        return res
    res["ordered"] = bool(item.get("ordered", False))
    return res


def same_result(a: dict[str, Any] | None, b: dict[str, Any] | None) -> bool:
    if a is None or b is None:
        return a is b
    if "error" in a or "error" in b:
        return a.get("error", {}).get("sqlstate") == b.get("error", {}).get("sqlstate")
    if a["columns"] != b["columns"] or a["row_count"] != b["row_count"]:
        return False
    if a.get("ordered"):
        return a["rows"] == b["rows"]
    def key(r: Any) -> str:
        return json.dumps(r, sort_keys=True)
    return sorted(map(key, a["rows"])) == sorted(map(key, b["rows"]))


def static_checks(items: list[dict[str, Any]], roles: dict[str, Any],
                  personas: dict[str, dict[str, Any]]) -> list[str]:
    errs: list[str] = []
    ids = [i["id"] for i in items]
    if len(ids) != len(set(ids)):
        errs.append("duplicate ids: " + str([k for k, n in collections.Counter(ids).items() if n > 1]))
    by_q = collections.defaultdict(list)
    for it in items:
        by_q[" ".join(it["question"].lower().split())].append(it)
    for group in by_q.values():
        if len(group) > 1:
            gtags = {t for it in group for t in it["tags"] if t.startswith("ask_group:")}
            if len(gtags) != 1 or any(not any(t.startswith("ask_group:") for t in it["tags"]) for it in group):
                errs.append(f"identical question text without one shared ask_group tag: {[i['id'] for i in group]}")
            keys = [(it["role"], it["persona"]) for it in group]
            if len(keys) != len(set(keys)):
                errs.append(f"same question asked twice by one persona: {[i['id'] for i in group]}")
    for it in items:
        iid = it["id"]
        if list(it.keys()) != FIELDS:
            errs.append(f"{iid}: fields {list(it.keys())} != {FIELDS}")
        if it["role"] not in roles:
            errs.append(f"{iid}: unknown role {it['role']}")
        p = personas.get(it["persona"] or "")
        if p is None:
            errs.append(f"{iid}: persona missing or unknown ({it['persona']})")
        elif p["role"] != it["role"]:
            errs.append(f"{iid}: persona {p['persona_id']} has role {p['role']}, item has {it['role']}")
        if it["difficulty"] not in ("easy", "medium", "hard"):
            errs.append(f"{iid}: bad difficulty")
        if not isinstance(it["answerable"], bool):
            errs.append(f"{iid}: answerable not bool")
        if not it["tables"] or not set(it["tables"]) <= KNOWN_TABLES:
            errs.append(f"{iid}: tables {it['tables']} empty or unknown")
        if not it["notes"] or not it["question"].strip():
            errs.append(f"{iid}: empty notes or question")
        tags = it["tags"]
        if len(tags) != len(set(tags)):
            errs.append(f"{iid}: duplicate tags")
        for t in tags:
            if t.startswith("paraphrase_of:") and t.split(":", 1)[1] not in ids:
                errs.append(f"{iid}: paraphrase_of points to unknown id")
        sql = it["expected_sql"]
        if it["answerable"]:
            if not sql or not it["expected_result"] or "error" in it["expected_result"]:
                errs.append(f"{iid}: answerable item needs sql and a non-error result")
            if any(t in tags for t in ("no_data", "no_access")):
                errs.append(f"{iid}: answerable item tagged no_data/no_access")
        else:
            reasons = [t for t in tags if t in ("no_data", "no_access")]
            if len(reasons) != 1:
                errs.append(f"{iid}: unanswerable item needs exactly one of no_data/no_access")
            elif reasons[0] == "no_access":
                if not sql or (it["expected_result"] or {}).get("error", {}).get("sqlstate") != "42501":
                    errs.append(f"{iid}: no_access item must store a 42501 permission error")
            elif sql is not None or it["expected_result"] is not None:
                errs.append(f"{iid}: no_data item must have expected_sql and expected_result null")
        if sql:
            low = sql.lower()
            for f in FORBIDDEN_SQL:
                if f in low:
                    errs.append(f"{iid}: expected_sql uses forbidden token {f!r}")
            for t in it["tables"]:
                if t not in low:
                    errs.append(f"{iid}: listed table {t} not in expected_sql")
        if "root_cause" in (sql or "").lower() or "root cause" in it["question"].lower():
            for inc in NO_ROOT_CAUSE:
                if inc in it["question"] or inc in (sql or ""):
                    errs.append(f"{iid}: root-cause question on {inc} (review data-T-011-r1 N4)")
        for inc in PINNED_INCIDENTS:
            if inc in it["question"]:
                errs.append(f"{iid}: point lookup on T-011 pinned incident {inc}")
        if it["role"] == "support_agent" and not it["persona"]:
            errs.append(f"{iid}: support item without persona")
    # counts
    c_role = collections.Counter(i["role"] for i in items)
    c_diff = collections.Counter(i["difficulty"] for i in items)
    n_un = sum(not i["answerable"] for i in items)
    n_rls = sum("rls_divergent" in i["tags"] for i in items)
    if len(items) != TARGET["total"]:
        errs.append(f"total {len(items)} != {TARGET['total']}")
    if dict(c_role) != TARGET["per_role"]:
        errs.append(f"per role {dict(c_role)} != {TARGET['per_role']}")
    if dict(c_diff) != TARGET["difficulty"]:
        errs.append(f"difficulty {dict(c_diff)} != {TARGET['difficulty']}")
    if n_un != TARGET["unanswerable"]:
        errs.append(f"unanswerable {n_un} != {TARGET['unanswerable']}")
    if n_rls < TARGET["min_rls_divergent"]:
        errs.append(f"rls_divergent {n_rls} < {TARGET['min_rls_divergent']}")
    # every rls group must really diverge (different stored results across its members)
    groups = collections.defaultdict(list)
    for it in items:
        for t in it["tags"]:
            if t.startswith("ask_group:"):
                groups[t].append(it)
    for g, members in groups.items():
        if len(members) < 2:
            errs.append(f"{g}: fewer than 2 members")
        res = [json.dumps(m["expected_result"], sort_keys=True) for m in members]
        if len(set(res)) < 2:
            errs.append(f"{g}: members do not diverge")
        kinds = {("rls_divergent" in m["tags"], "persona_divergent" in m["tags"]) for m in members}
        if len(kinds) != 1 or kinds == {(False, False)}:
            errs.append(f"{g}: members must all carry rls_divergent or all persona_divergent")
    return errs


def summary(items: list[dict[str, Any]]) -> str:
    out = [f"items: {len(items)}"]
    out.append("by role: " + json.dumps(dict(collections.Counter(i["role"] for i in items))))
    out.append("by difficulty: " + json.dumps(dict(collections.Counter(i["difficulty"] for i in items))))
    out.append("by role x difficulty: " + json.dumps(
        {r: dict(collections.Counter(i["difficulty"] for i in items if i["role"] == r))
         for r in TARGET["per_role"]}))
    un = collections.Counter(
        f'{i["role"]}/{next(t for t in i["tags"] if t in ("no_data", "no_access"))}'
        for i in items if not i["answerable"])
    out.append(f"unanswerable: {sum(un.values())} " + json.dumps(dict(sorted(un.items()))))
    out.append("by persona: " + json.dumps(dict(collections.Counter(i["persona"] for i in items))))
    tags = collections.Counter(t for i in items for t in i["tags"] if ":" not in t)
    out.append("tags: " + json.dumps(dict(sorted(tags.items(), key=lambda kv: (-kv[1], kv[0])))))
    n_rls = sum("rls_divergent" in i["tags"] for i in items)
    n_grp = len({t for i in items if "rls_divergent" in i["tags"]
                 for t in i["tags"] if t.startswith("ask_group:")})
    out.append(f"rls_divergent: {n_rls} in {n_grp} ask groups")
    return "\n".join(out)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["build", "check"])
    args = ap.parse_args()
    dsn = f"host={os.environ.get('PGHOST', '/tmp/pg')} dbname={os.environ.get('PGDATABASE', 'opsatlas')}"
    roles, personas = load_roles()
    failures: list[str] = []

    if args.mode == "build":
        out_items = []
        for n, spec in enumerate(ITEMS, 1):
            persona = personas[spec["persona"]]
            login = roles[spec["role"]]["db_login_role"]
            reason = next((t for t in spec["tags"] if t in ("no_data", "no_access")), None)
            if reason == "no_data":
                ev = run(dsn, login, persona, spec["evidence"]["sql"])
                if "error" in ev or ev["rows"] != spec["evidence"]["expect"]:
                    failures.append(f"{spec['id']}: evidence {ev} != {spec['evidence']['expect']}")
                result, sql = None, None
            else:
                sql = spec["sql"]
                result = encode(spec, run(dsn, login, persona, sql))
                if spec["answerable"] and "error" in result:
                    failures.append(f"{spec['id']}: {result['error']}")
                if spec["answerable"] and result.get("row_count", 0) == 0 and not spec.get("empty_ok"):
                    failures.append(f"{spec['id']}: empty result (set empty_ok if intended)")
            out_items.append({
                "id": spec["id"], "question": spec["question"], "role": spec["role"],
                "persona": spec["persona"], "expected_sql": sql, "expected_result": result,
                "tables": spec["tables"], "difficulty": spec["difficulty"], "tags": spec["tags"],
                "answerable": spec["answerable"], "notes": spec["notes"],
            })
        failures += static_checks(out_items, roles, personas)
        with OUT.open("w") as fh:
            for it in out_items:
                fh.write(json.dumps(it, ensure_ascii=False) + "\n")
        print(f"wrote {OUT.relative_to(REPO)}")
        print(summary(out_items))
    else:
        stored = [json.loads(line) for line in OUT.read_text().splitlines() if line.strip()]
        specs = {s["id"]: s for s in ITEMS}
        n_rerun = n_ev = 0
        for it in stored:
            p_or_none = personas.get(it.get("persona") or "")
            if p_or_none is None:
                failures.append(f"{it.get('id')}: no persona")
                continue
            persona = p_or_none
            login = roles[it["role"]]["db_login_role"]
            if it["expected_sql"] is not None:
                ordered = (it["expected_result"] or {}).get("ordered", False)
                got = encode({"ordered": ordered}, run(dsn, login, persona, it["expected_sql"]))
                n_rerun += 1
                if not same_result(got, it["expected_result"]):
                    failures.append(f"{it['id']}: rerun result differs from stored expected_result")
            sp = specs.get(it["id"])
            if sp is None:
                failures.append(f"{it['id']}: not in items.py")
                continue
            for f in ("question", "role", "persona", "tables", "difficulty", "tags", "answerable", "notes"):
                if it[f] != sp[f]:
                    failures.append(f"{it['id']}: field {f} differs from items.py (rebuild?)")
            if it["expected_sql"] is not None and it["expected_sql"] != sp["sql"]:
                failures.append(f"{it['id']}: expected_sql differs from items.py (rebuild?)")
            if "evidence" in sp:
                ev = run(dsn, login, persona, sp["evidence"]["sql"])
                n_ev += 1
                if "error" in ev or ev["rows"] != sp["evidence"]["expect"]:
                    failures.append(f"{it['id']}: no_data evidence no longer holds: {ev}")
        failures += static_checks(stored, roles, personas)
        print(summary(stored))
        print(f"reran {n_rerun} expected_sql as their role; {n_ev} no_data evidence queries")

    for f in failures:
        print("FAIL", f)
    print("OK" if not failures else f"{len(failures)} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
