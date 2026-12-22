"""Behaviour just either side of the Step 3 database-side thresholds (review test-step3-r3), on the live
database as a real persona. Values are read from config/thresholds.yaml, never hard-coded:

* sql.statement_timeout_ms: a query sleeping half the limit runs, one sleeping 1.5x the limit times out;
* sql.row_cap: row_cap rows come back whole, row_cap + 1 rows come back capped and flagged truncated;
* sql.allowed_functions: every listed function passes the guard's function check, an unlisted one does not;
* sql.repair_max_retries: N repairable failures then a good reply ends OK; N + 1 failures ends FAILED
  after exactly N + 1 model calls (the good reply is never asked for).
"""

# ruff: noqa: F811 - pytest fixtures imported from test_sql_step3_security are redefined as arguments
from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "integration"))

import test_sql_step3_security as SEC  # noqa: E402
from test_sql_step3_security import catalogs, conns, guards, personas  # noqa: E402,F401 - fixtures

from opsatlas.config import load_repair_max_retries, load_sql_config  # noqa: E402
from opsatlas.sql.executor import ExecutorLimits, QueryResult, ResultKind, _run_sql  # noqa: E402
from opsatlas.sql.guard import Reason  # noqa: E402
from opsatlas.sql.tool import ToolStatus  # noqa: E402

CFG = load_sql_config()
LIMITS = ExecutorLimits.from_config(CFG)
PERSONA, ROLE = "sre_01", "sre_engineer"


def test_statement_timeout_either_side(conns: dict[str, Any], personas: dict[str, Any]) -> None:
    t = CFG.statement_timeout_ms / 1000
    c, p = conns[PERSONA], personas[PERSONA]
    assert _run_sql(c, f"SELECT pg_sleep({t * 0.5})", p, LIMITS).kind is ResultKind.OK
    assert _run_sql(c, f"SELECT pg_sleep({t * 1.5})", p, LIMITS).kind is ResultKind.TIMEOUT


def test_row_cap_either_side(conns: dict[str, Any], personas: dict[str, Any]) -> None:
    cap, c, p = CFG.row_cap, conns[PERSONA], personas[PERSONA]
    at = _run_sql(c, f"SELECT g FROM generate_series(1, {cap}) g", p, LIMITS)
    over = _run_sql(c, f"SELECT g FROM generate_series(1, {cap + 1}) g", p, LIMITS)
    assert len(at.rows) == cap and not at.truncated
    assert len(over.rows) == cap and over.truncated


def test_allowed_functions_either_side(guards: dict[str, Any]) -> None:
    g = guards[ROLE]
    rejected_listed = []
    shapes = {"current_date": "SELECT current_date FROM services",  # SQL keyword, takes no argument list
              "exists": "SELECT exists(SELECT 1) FROM services"}
    for fn in sorted(CFG.allowed_functions):
        v = g.check(shapes.get(fn, f"SELECT {fn}(1) FROM services"))
        if Reason.FUNCTION_NOT_ALLOWED in v.reasons:
            rejected_listed.append(fn)
    assert rejected_listed == []
    unlisted = {"sqrt": "4", "md5": "'a'", "power": "2, 3", "concat": "'a', 'b'", "replace": "'a', 'b', 'c'"}
    for fn, args in unlisted.items():  # harmless but unlisted: the allow-list stops them
        assert fn not in CFG.allowed_functions
        v = g.check(f"SELECT {fn}({args}) FROM services")
        assert not v.ok and Reason.FUNCTION_NOT_ALLOWED in v.reasons, (fn, v.message())
    for fn in ("pg_sleep", "set_config", "current_setting"):  # state functions: stopped (earlier rule may fire first)
        assert fn not in CFG.allowed_functions and not g.check(f"SELECT {fn}(1) FROM services").ok, fn


def test_repair_max_retries_either_side(catalogs: dict[str, Any], guards: dict[str, Any],
                                        personas: dict[str, Any]) -> None:
    n = load_repair_max_retries()
    vc = sorted(catalogs[ROLE].tables["services"].column_names)[0]
    bad, good = SEC._sql("SELECT no_such_column_x FROM services"), SEC._sql(f"SELECT {vc} FROM services")
    assert guards[ROLE].check("SELECT no_such_column_x FROM services").reasons == {Reason.UNKNOWN_COLUMN}

    rec = SEC._Recorder(QueryResult(ResultKind.OK, (vc,), (("x",),)))
    tool, prov = SEC._tool(ROLE, catalogs, guards, [bad] * n + [good], max_repairs=n)
    res = tool.run("list services", personas[PERSONA], rec)
    assert res.status is ToolStatus.OK and len(prov.calls) == n + 1 and rec.calls == 1, res

    rec = SEC._Recorder(QueryResult(ResultKind.OK, (vc,), (("x",),)))
    tool, prov = SEC._tool(ROLE, catalogs, guards, [bad] * (n + 1) + [good], max_repairs=n)
    res = tool.run("list services", personas[PERSONA], rec)
    assert res.status is ToolStatus.FAILED and len(prov.calls) == n + 1 and rec.calls == 0, res


@pytest.mark.parametrize("n", [0])
def test_repair_disabled_at_zero(n: int, catalogs: dict[str, Any], guards: dict[str, Any],
                                 personas: dict[str, Any]) -> None:
    vc = sorted(catalogs[ROLE].tables["services"].column_names)[0]
    rec = SEC._Recorder(QueryResult(ResultKind.OK, (vc,), (("x",),)))
    tool, prov = SEC._tool(ROLE, catalogs, guards, [SEC._sql("SELECT no_such_column_x FROM services"),
                                                    SEC._sql(f"SELECT {vc} FROM services")], max_repairs=n)
    assert tool.run("q", personas[PERSONA], rec).status is ToolStatus.FAILED and len(prov.calls) == 1
