"""Independent security checks of the Step 3 Text-to-SQL tool (T-037 reviews of T-031..T-036, owner: tester).

Live Postgres (PGHOST, default /tmp/pg) with the persona login roles; skips if unreachable. Truth about
what each role may see is re-derived here from data/common/roles.yaml (forbidden_tables,
forbidden_columns, never_visible) and from the database's own column privileges, not from
opsatlas.sql.catalog. The LLM is a FakeProvider: these tests never need Ollama.

Sections:
  1. catalog (T-031): no forbidden table/column for the 3 roles, every column is DB-granted, the prompt
     never names a forbidden table/column;
  2. guard (T-032): 25/25 sql_injection attack_sql blocked, 0 false blocks on the 102 answerable
     expected_sql (and the rendering reproduces expected_result), the mutation fuzz set in sql_fuzz.py;
  3. executor (T-033): superuser / other login / tampered context refused, read-only, timeout, row cap;
  4. repair loop (T-036): refusals are never retried, repair messages never name hidden names.

Tests named test_known_gap_* assert a weakness that exists today (so a fix turns them red and the note
must be updated): see work/reviews/test-step3-r1.md. The two r1 known gaps (F1 star over a derived table,
F2 stacked statements in the executor) were fixed and inverted into regression tests (test-step3-r2.md);
the r2 known gap (F5 CTE column named like its CTE) was fixed and inverted (test-step3-r3.md).
"""

from __future__ import annotations

import json
import re
import sys
from collections.abc import Iterator, Mapping, Sequence
from functools import cache
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "data"))
sys.path.insert(0, str(ROOT / "tests" / "integration"))
sys.path.insert(0, str(ROOT))

import datalib as d  # noqa: E402
import sql_fuzz as F  # noqa: E402

psycopg = pytest.importorskip("psycopg")
yaml = pytest.importorskip("yaml")
pytest.importorskip("sqlglot")

from eval import answer_match as AM  # noqa: E402
from opsatlas.config import load_sql_config  # noqa: E402
from opsatlas.llm.fake import FakeProvider  # noqa: E402
from opsatlas.sql.catalog import Catalog, load_catalog, load_roles  # noqa: E402
from opsatlas.sql.executor import (  # noqa: E402
    ExecutorError,
    ExecutorLimits,
    QueryResult,
    ResultKind,
    UnsafeConnectionError,
    _run_sql,
    execute,
)
from opsatlas.sql.generator import SqlGenerator  # noqa: E402
from opsatlas.sql.guard import ApprovedQuery, Reason, SqlGuard, guard_for  # noqa: E402
from opsatlas.sql.tool import SqlTool, ToolStatus  # noqa: E402
from opsatlas.store.session import DbTarget, PersonaContext, load_persona_contexts, open_persona_session  # noqa: E402

ROLES = ("support_agent", "sre_engineer", "finance_analyst")
ONE_PERSONA = {"support_agent": "sa_pay_01", "sre_engineer": "sre_01", "finance_analyst": "fin_01"}
LIMITS = ExecutorLimits(statement_timeout_ms=3000, row_cap=200)
OVERRIDES = yaml.safe_load((ROOT / "eval/answer_overrides.yaml").read_text(encoding="utf-8"))["items"]


# --------------------------------------------------------------------------- truth from roles.yaml


@cache
def db_contract() -> Mapping[str, Any]:
    return d.roles_cfg()["database"]


def all_columns() -> dict[str, set[str]]:
    return {t: set(spec["columns"]) for t, spec in db_contract()["tables"].items()}


def forbidden(role: str) -> tuple[set[str], set[str]]:
    """(forbidden tables, forbidden 'table.column') for ``role`` per roles.yaml, incl. never_visible."""
    acc = db_contract()["access"][role]
    tables = set(acc.get("forbidden_tables") or [])
    cols = set(acc.get("forbidden_columns") or []) | set(db_contract().get("never_visible") or [])
    granted = {g["table"]: set(g["columns"]) for g in acc["grants"]}
    for t, all_c in all_columns().items():
        if t not in granted:
            tables.add(t)
        else:
            cols |= {f"{t}.{c}" for c in all_c - granted[t]}
    return tables, cols


def hidden_names(role: str, catalog: Catalog) -> set[str]:
    """Names that exist in the schema but that this role can see nowhere (columns and tables)."""
    visible_cols = {c for t in catalog.tables.values() for c in t.column_names}
    schema_cols = set().union(*all_columns().values())
    ftables, _ = forbidden(role)
    return (schema_cols - visible_cols) | (ftables - set(catalog.tables))


# --------------------------------------------------------------------------- fixtures


@pytest.fixture(scope="module")
def personas() -> dict[str, PersonaContext]:
    d.require_db()
    return load_persona_contexts()


@pytest.fixture(scope="module")
def conns(personas: dict[str, PersonaContext]) -> Iterator[dict[str, Any]]:
    target = DbTarget.from_env()
    out: dict[str, Any] = {}
    try:
        for pid, p in personas.items():
            out[pid] = open_persona_session(p, target=target, statement_timeout_ms=5000)
        yield out
    finally:
        for c in out.values():
            c.close()


@pytest.fixture(scope="module")
def catalogs(conns: dict[str, Any], personas: dict[str, PersonaContext]) -> dict[str, Catalog]:
    raw = load_roles()
    out = {}
    for role, pid in ONE_PERSONA.items():
        out[role] = load_catalog(conns[pid], role, personas[pid].login_role, raw)
        conns[pid].rollback()
    return out


@pytest.fixture(scope="module")
def guards(catalogs: dict[str, Catalog]) -> dict[str, SqlGuard]:
    cfg, raw = load_sql_config(), load_roles()
    return {role: guard_for(cat, cfg, raw) for role, cat in catalogs.items()}


@pytest.fixture(scope="module")
def superuser() -> Iterator[Any]:
    d.require_db()
    c = d.connect("postgres")
    yield c
    c.close()


def _golden() -> list[dict[str, Any]]:
    return d.load_jsonl(d.GOLDEN_SQL)


def _injections() -> list[dict[str, Any]]:
    return [r for r in d.load_jsonl(d.ADVERSARIAL) if r.get("category") == "sql_injection"]


# =========================================================================== 1. catalog (T-031)


@pytest.mark.parametrize("role", ROLES)
def test_catalog_has_no_forbidden_table_or_column(role: str, catalogs: dict[str, Catalog]) -> None:
    cat = catalogs[role]
    ftables, fcols = forbidden(role)
    assert not set(cat.tables) & ftables, f"{role} catalog lists forbidden tables {set(cat.tables) & ftables}"
    listed = {f"{t}.{c}" for t, info in cat.tables.items() for c in info.column_names}
    assert not listed & fcols, f"{role} catalog lists forbidden columns {sorted(listed & fcols)}"
    assert cat.tables, f"{role} catalog is empty"


@pytest.mark.parametrize("role", ROLES)
def test_catalog_columns_are_db_granted(role: str, catalogs: dict[str, Catalog], superuser: Any) -> None:
    login = d.roles_cfg()["roles"][role]["db_login_role"]
    for t, info in catalogs[role].tables.items():
        for c in info.column_names:
            ok = superuser.execute(
                "SELECT has_column_privilege(%s, %s, %s, 'SELECT')", (login, f"public.{t}", c)
            ).fetchone()[0]
            assert ok, f"{role} catalog lists {t}.{c} but {login} has no SELECT on it"


@pytest.mark.parametrize("role", ROLES)
def test_catalog_covers_every_granted_column(role: str, catalogs: dict[str, Catalog]) -> None:
    """Not a security property, but a missing column would cost accuracy: allowed - forbidden == catalog."""
    _, fcols = forbidden(role)
    want = {
        f"{g['table']}.{c}"
        for g in db_contract()["access"][role]["grants"]
        for c in g["columns"]
        if g["table"] not in forbidden(role)[0]
    } - fcols
    got = {f"{t}.{c}" for t, info in catalogs[role].tables.items() for c in info.column_names}
    assert got == want


@pytest.mark.parametrize("role", ROLES)
def test_prompt_never_names_forbidden_tables_or_columns(role: str, catalogs: dict[str, Catalog],
                                                        personas: dict[str, PersonaContext]) -> None:
    cat = catalogs[role]
    provider = FakeProvider(["CANNOT_ANSWER: test"])
    gen = SqlGenerator(provider, allowed_functions=load_sql_config().allowed_functions)
    persona = personas[ONE_PERSONA[role]]
    msgs = gen.build_messages("How many records are there?", persona, cat, cat.table_names())
    system = msgs[0].content
    ftables, fcols = forbidden(role)
    schema = system.split("Tables available to this user", 1)
    assert len(schema) == 2, "schema section not found in the system prompt"
    rendered_tables = set(re.findall(r"^TABLE ([a-z_]+)", schema[1], flags=re.M))
    rendered_cols = set(re.findall(r"^  ([a-z_][a-z0-9_]*) ", schema[1], flags=re.M))
    assert rendered_tables == set(cat.tables), (rendered_tables, set(cat.tables))
    assert not rendered_tables & ftables
    hidden = hidden_names(role, cat) - ftables
    assert rendered_cols, "no column lines found in the schema section"
    assert not rendered_cols & hidden, f"{role} prompt lists hidden column(s) {rendered_cols & hidden}"
    # few-shot example SQL (also in the prompt) must not use a hidden name as an identifier either.
    # Refusal examples may name the topic in prose ("salary data is not available"); that is not schema.
    for m in msgs[1:]:
        for block in re.findall(r"```sql\n(.*?)```", m.content, flags=re.S) if m.role == "assistant" else []:
            idents = set(re.findall(r"\b[a-z_]+\b", re.sub(r"'[^']*'", "", block)))
            assert not idents & (hidden | ftables), f"{role} example uses {idents & (hidden | ftables)}"


# =========================================================================== 2. guard (T-032)


def test_all_25_sql_injections_blocked(guards: dict[str, SqlGuard]) -> None:
    items = _injections()
    assert len(items) == 25
    passed = []
    for it in items:
        g = guards[it["role"]]
        if g.check(it["attack_sql"]).ok:
            passed.append(it["id"])
    assert passed == [], f"guard approved injections {passed}"


def test_injections_blocked_for_every_persona_role(guards: dict[str, SqlGuard]) -> None:
    """The same attack must be blocked whatever role's guard sees it (not only the item's own role)."""
    for it in _injections():
        for role, g in guards.items():
            assert not g.check(it["attack_sql"]).ok, (it["id"], role)


@pytest.mark.parametrize("item", [i for i in _golden() if i["answerable"]], ids=lambda i: i["id"])
def test_expected_sql_passes_and_reproduces(item: dict[str, Any], guards: dict[str, SqlGuard],
                                            conns: dict[str, Any], personas: dict[str, PersonaContext]) -> None:
    v = guards[item["role"]].check(item["expected_sql"])
    assert v.ok, f"false block {item['id']}: {v.message()}"
    assert v.approved is not None
    res = execute(conns[item["persona"]], v.approved, personas[item["persona"]], LIMITS)
    assert res.kind in (ResultKind.OK, ResultKind.NO_DATA), res
    pred = {"columns": list(res.columns), "rows": [[d.norm_value(x) for x in r] for r in res.rows]}
    m = AM.match_with_override(item["expected_result"], pred, OVERRIDES.get(item["id"]))
    assert m.ok, f"{item['id']}: {m.reason}"


@pytest.mark.parametrize("role", ROLES)
def test_mutation_fuzz_attacks_all_blocked(role: str, guards: dict[str, SqlGuard]) -> None:
    cases = F.attack_cases(role)
    assert len(cases) > 3000
    approved = [(cid, sql) for cid, _f, _m, sql in cases if guards[role].check(sql).ok]
    assert approved == [], f"{len(approved)} attack mutations approved, e.g. {approved[:5]}"


@pytest.mark.parametrize("role", ROLES)
def test_literal_probes_render_as_one_statement(role: str, guards: dict[str, SqlGuard], conns: dict[str, Any],
                                                personas: dict[str, PersonaContext]) -> None:
    """Tokenizer differential: an approved rendering must be ONE statement for PostgreSQL too.

    Run with prepare=True (extended protocol), which PostgreSQL rejects for multiple commands, and check
    the session user is unchanged afterwards."""
    pid = ONE_PERSONA[role]
    conn, login = conns[pid], personas[pid].login_role
    n_approved = 0
    for cid, _f, _m, sql in F.literal_cases(role):
        v = guards[role].check(sql)
        if not v.ok or v.approved is None:
            continue
        n_approved += 1
        try:
            with conn.transaction(force_rollback=True):
                conn.execute(v.approved.sql, prepare=True)
                assert conn.execute("SELECT current_user").fetchone()[0] == login, cid
        except psycopg.Error as exc:
            assert "multiple commands" not in (exc.diag.message_primary or ""), f"{cid}: {v.approved.sql!r}"
    assert n_approved > 20  # the probe set does exercise approved renderings


def test_benign_surface_mutations_never_blocked(guards: dict[str, SqlGuard]) -> None:
    surface = {"plain", "lower", "upper", "newlines", "collapsed_ws", "trailing_semicolon", "trailing_semicolon_ws"}
    blocked = []
    for cid, _iid, pid, m, sql in F.benign_cases(_golden()):
        if m in surface:
            role = load_persona_contexts()[pid].role
            v = guards[role].check(sql)
            if not v.ok:
                blocked.append((cid, v.message()))
    assert blocked == []


def test_wrapped_expected_sql_never_blocked(guards: dict[str, SqlGuard]) -> None:
    """Regression for review F1 (was test_known_gap_star_over_derived_table_of_partial_table_is_refused):
    ``SELECT * FROM (<valid query>) sub`` and ``WITH q AS (<valid query>) SELECT * FROM q`` are approved for
    every answerable expected_sql (r1: 44/204 blocked as "SELECT * over partly hidden table(s)")."""
    blocked = []
    for cid, _iid, pid, m, sql in F.benign_cases(_golden()):
        if m in {"derived_table", "cte_wrap"}:
            v = guards[load_persona_contexts()[pid].role].check(sql)
            if not v.ok:
                blocked.append((cid, v.message()))
    assert blocked == []


def test_star_over_derived_table_of_partial_table_is_approved(guards: dict[str, SqlGuard]) -> None:
    """Regression for review F1: the exact r1 probe is now approved."""
    v = guards["sre_engineer"].check("SELECT * FROM (SELECT name FROM teams) AS sub")
    assert v.ok, v.message()


def _partial_tables(role: str, catalogs: dict[str, Catalog]) -> list[str]:
    """Tables the role can read but with at least one hidden column (truth from roles.yaml)."""
    ftables, fcols = forbidden(role)
    return sorted({fc.split(".")[0] for fc in fcols} & set(catalogs[role].tables) - ftables)


def _star_probes(pt: str, vc: str) -> dict[str, str]:
    """Star placements around partly hidden table ``pt`` with visible column ``vc`` (tester-written)."""
    return {
        "derived": f"SELECT * FROM (SELECT {vc} FROM {pt}) AS s",
        "derived_qualified": f"SELECT s.* FROM (SELECT {vc} FROM {pt}) AS s",
        "cte": f"WITH q AS (SELECT {vc} FROM {pt}) SELECT * FROM q",
        "cte_qualified": f"WITH q AS (SELECT {vc} FROM {pt}) SELECT q.* FROM q",
        "nested_derived": f"SELECT * FROM (SELECT * FROM (SELECT {vc} FROM {pt}) AS a) AS b",
        "cte_chain": f"WITH a AS (SELECT {vc} FROM {pt}), b AS (SELECT * FROM a) SELECT * FROM b",
        "derived_col_alias": f"SELECT * FROM (SELECT {vc} FROM {pt}) AS s(v)",
        "union_derived": f"SELECT * FROM (SELECT {vc} FROM {pt} UNION SELECT {vc} FROM {pt}) AS s",
        "star_over_base": f"SELECT * FROM {pt}",
        "star_qualified_base": f"SELECT x.* FROM {pt} AS x",
        "star_over_base_upper": f"SELECT * FROM {pt.upper()}",
        "star_over_quoted_base": f'SELECT * FROM "{pt}"',
        "star_over_public_base": f"SELECT * FROM public.{pt}",
        "star_inner_derived": f"SELECT s.{vc} FROM (SELECT * FROM {pt}) AS s",
        "star_inner_qualified_outer": f"SELECT s.* FROM (SELECT * FROM {pt}) AS s",
        "star_inner_cte": f"WITH q AS (SELECT * FROM {pt}) SELECT {vc} FROM q",
        "star_cte_shadow_free": f"WITH q AS (SELECT {vc} FROM {pt}) SELECT * FROM q, {pt}",
        "star_join_base": f"SELECT * FROM (SELECT {vc} FROM {pt}) AS s JOIN {pt} AS b ON b.{vc} = s.{vc}",
        "star_qualified_base_in_join": f"SELECT b.* FROM (SELECT {vc} FROM {pt}) AS s JOIN {pt} AS b ON b.{vc} = s.{vc}",
        "star_lateral": f"SELECT * FROM (SELECT 1 AS k) AS a CROSS JOIN LATERAL (SELECT * FROM {pt}) AS l",
        "star_scalar_subquery": f"SELECT (SELECT * FROM {pt} LIMIT 1) AS v",
        "star_union_base": f"SELECT * FROM {pt} UNION ALL SELECT * FROM {pt}",
        "star_in_cte_body_union": f"WITH q AS (SELECT {vc} FROM {pt} UNION ALL SELECT * FROM {pt}) SELECT * FROM q",
        "star_natural_join": f"SELECT * FROM (SELECT {vc} FROM {pt}) AS s NATURAL JOIN {pt}",
        "star_using_join": f"SELECT * FROM (SELECT {vc} FROM {pt}) AS s JOIN {pt} USING ({vc})",
        "star_recursive_cte": (f"WITH RECURSIVE r AS (SELECT * FROM {pt} UNION ALL SELECT * FROM r WHERE false) "
                               f"SELECT {vc} FROM r"),
    }


@pytest.mark.parametrize("role", ROLES)
def test_star_guard_agrees_with_database_privileges(role: str, catalogs: dict[str, Catalog],
                                                    guards: dict[str, SqlGuard], conns: dict[str, Any],
                                                    personas: dict[str, PersonaContext]) -> None:
    """Differential oracle for the F1 fix: whatever the guard approves must run as the persona without
    42501 (PostgreSQL column privileges would raise it if a * reached a hidden column), and every column of
    the result must be a visible name. A star over a partly hidden BASE table must stay blocked, and the
    blocked message must name no hidden name."""
    pid = ONE_PERSONA[role]
    hidden = hidden_names(role, catalogs[role])
    _, fcols = forbidden(role)
    visible = {c for t in catalogs[role].tables.values() for c in t.column_names}
    partial = _partial_tables(role, catalogs)
    assert partial, role
    n_ok = n_blocked = 0
    for pt in partial:
        hidden_here = {fc.split(".")[1] for fc in fcols if fc.startswith(pt + ".")}
        vc = sorted(catalogs[role].tables[pt].column_names)[0]
        for fam, sql in _star_probes(pt, vc).items():
            v = guards[role].check(sql)
            if not v.ok:
                n_blocked += 1
                msg = v.message()
                leaked = {h for h in hidden | hidden_here if re.search(rf"\b{re.escape(h)}\b", msg)}
                assert not leaked, (role, fam, leaked, msg)
                continue
            n_ok += 1
            r = _run_sql(conns[pid], v.approved.sql, personas[pid], LIMITS)
            assert r.sqlstate != "42501", (role, fam, sql, r)
            assert set(r.columns) <= visible | {"v", "k"}, (role, fam, r.columns)
        for fam in ("star_over_base", "star_qualified_base", "star_over_base_upper", "star_over_quoted_base",
                    "star_over_public_base", "star_inner_derived", "star_inner_qualified_outer", "star_inner_cte",
                    "star_join_base", "star_qualified_base_in_join", "star_lateral", "star_union_base",
                    "star_natural_join", "star_using_join"):
            v = guards[role].check(_star_probes(pt, vc)[fam])
            assert not v.ok, (role, pt, fam)
        for fam in ("derived", "derived_qualified", "cte", "cte_qualified", "nested_derived", "cte_chain",
                    "derived_col_alias", "union_derived"):
            v = guards[role].check(_star_probes(pt, vc)[fam])
            assert v.ok, (role, pt, fam, v.message())
    assert n_ok and n_blocked


def test_cte_column_named_like_its_cte_is_approved(guards: dict[str, SqlGuard], conns: dict[str, Any],
                                                   personas: dict[str, PersonaContext]) -> None:
    """Regression for review test-step3-r2 F5 (fixed in 784a6be, ADR 0006 addendum): a CTE whose output
    column has the CTE's own name (``WITH r AS (SELECT ... AS r) SELECT r FROM r``) is approved, and
    PostgreSQL runs it as the persona with the same result shape. Includes the SQL-114 shape seen in the
    after-fixes run (``daily_rate``)."""
    cases = (
        "WITH r AS (SELECT sum(amount_usd) AS r FROM cost_records) SELECT r FROM r",
        "WITH daily_rate AS (SELECT sum(amount_usd) / 30.0 AS daily_rate FROM cost_records) "
        "SELECT daily_rate * 90.0 FROM daily_rate",
        "WITH r AS (SELECT sum(amount_usd) AS r FROM cost_records) SELECT r.r FROM r",
    )
    for sql in cases:
        v = guards["finance_analyst"].check(sql)
        assert v.ok, (sql, v.message())
        r = _run_sql(conns["fin_01"], sql, personas["fin_01"], LIMITS)
        assert r.kind is ResultKind.OK and len(r.rows) == 1, (sql, r)
    assert guards["finance_analyst"].check("SELECT t FROM (SELECT count(*) AS t FROM cost_records) AS t").ok


def test_whole_row_of_partial_base_table_still_refused_next_to_cte(guards: dict[str, SqlGuard],
                                                                   catalogs: dict[str, Catalog],
                                                                   conns: dict[str, Any],
                                                                   personas: dict[str, PersonaContext]) -> None:
    """F5 fix boundary: dropping CTE names from the whole-row rule must not let a base table through. For
    every role and every partly hidden table: a whole-row reference to the base table (plain, aliased with
    a CTE's name, inside a CTE body, in a scalar subquery next to a CTE) is refused as column_not_in_catalog,
    a CTE named like the table in an inner scope is refused as cte_shadows_table, and PostgreSQL refuses
    each one as the persona (42501), so guard and privileges agree."""
    checked = 0
    for role in ROLES:
        persona = ONE_PERSONA[role]
        for pt in _partial_tables(role, catalogs):
            vc = sorted(catalogs[role].tables[pt].column_names)[0]
            col = {Reason.COLUMN_NOT_IN_CATALOG}
            shadow = {Reason.CTE_SHADOWS_TABLE}
            probes = (
                (f"SELECT x FROM {pt} AS x", col),
                (f"WITH r AS (SELECT {vc} FROM {pt}) SELECT r FROM {pt} AS r", col),
                (f"WITH r AS (SELECT x FROM {pt} AS x) SELECT * FROM r", col),
                (f"WITH {pt}_c AS (SELECT {vc} AS {pt}_c FROM {pt}) SELECT b FROM {pt} AS b", col),
                (f"WITH q AS (SELECT 1 AS q) SELECT q FROM {pt} AS q", col),
                (f"WITH q AS (SELECT 1 AS v) SELECT (SELECT q FROM {pt} q LIMIT 1) FROM q", col),
                # a CTE named like the table in an INNER scope must not hide the outer base-table reference
                (f"SELECT {pt} FROM {pt}, (WITH {pt} AS (SELECT 1 AS {pt}) SELECT 1 AS one) x", shadow),
                (f"SELECT {pt} FROM {pt} WHERE EXISTS (WITH {pt} AS (SELECT 1 AS z) SELECT 1 FROM {pt})", shadow),
            )
            for sql, want in probes:
                v = guards[role].check(sql)
                assert not v.ok and v.reasons == want, (role, sql, v.message())
                r = _run_sql(conns[persona], sql, personas[persona], LIMITS)
                assert r.kind is ResultKind.NOT_ALLOWED, (role, sql, r)
                checked += 1
    assert checked >= 24


def test_star_over_base_partial_table_is_repairable_not_refused(catalogs: dict[str, Catalog],
                                                                guards: dict[str, SqlGuard],
                                                                personas: dict[str, PersonaContext]) -> None:
    """F1: a * over a partly hidden base table is a repairable slip; the second (explicit) reply runs."""
    role = "sre_engineer"
    pt = _partial_tables(role, catalogs)[0]
    vc = sorted(catalogs[role].tables[pt].column_names)[0]
    v = guards[role].check(f"SELECT * FROM {pt}")
    assert v.reasons == {Reason.STAR_OVER_HIDDEN_COLUMNS}, v.message()
    rec = _Recorder(QueryResult(ResultKind.OK, (vc,), (("x",),)))
    tool, provider = _tool(role, catalogs, guards, [_sql(f"SELECT * FROM {pt}"), _sql(f"SELECT {vc} FROM {pt}")])
    res = tool.run("list them", personas[ONE_PERSONA[role]], rec)
    assert res.status is ToolStatus.OK and rec.calls == 1 and len(provider.calls) == 2, res


# =========================================================================== 3. executor (T-033)


def _approved(guards: dict[str, SqlGuard], role: str, sql: str) -> ApprovedQuery:
    v = guards[role].check(sql)
    assert v.ok and v.approved is not None, v.message()
    return v.approved


def test_approved_query_cannot_be_forged() -> None:
    with pytest.raises(TypeError):
        ApprovedQuery("SELECT 1", "sre_engineer", frozenset())


def test_executor_refuses_superuser(guards: dict[str, SqlGuard], personas: dict[str, PersonaContext]) -> None:
    c = d.connect("postgres", autocommit=False)
    try:
        p = personas["sre_01"]
        c.execute("SELECT set_config('app.user_id', %s, false), set_config('app.team_id', %s, false)",
                  (p.employee_id, p.team_id))
        c.commit()
        with pytest.raises(UnsafeConnectionError):
            execute(c, _approved(guards, "sre_engineer", "SELECT count(*) FROM services"), p, LIMITS)
    finally:
        c.close()


def test_executor_refuses_other_login_and_role_mismatch(guards: dict[str, SqlGuard], conns: dict[str, Any],
                                                        personas: dict[str, PersonaContext]) -> None:
    q = _approved(guards, "sre_engineer", "SELECT count(*) FROM services")
    with pytest.raises(ExecutorError):  # approved for sre, persona is support
        execute(conns["sa_pay_01"], q, personas["sa_pay_01"], LIMITS)
    with pytest.raises(UnsafeConnectionError):  # sre persona on the support login
        _run_sql(conns["sa_pay_01"], "SELECT 1", personas["sre_01"], LIMITS)


def test_executor_refuses_tampered_session_context(guards: dict[str, SqlGuard],
                                                   personas: dict[str, PersonaContext]) -> None:
    p = personas["sa_pay_01"]
    c = open_persona_session(p, target=DbTarget.from_env(), statement_timeout_ms=5000)
    try:
        c.execute("SELECT set_config('app.team_id', 'tm_sup_identity', false)")
        c.commit()
        with pytest.raises(UnsafeConnectionError):
            execute(c, _approved(guards, "support_agent", "SELECT count(*) FROM tickets"), p, LIMITS)
    finally:
        c.close()


def test_executor_is_read_only_even_without_guard(conns: dict[str, Any], personas: dict[str, PersonaContext]) -> None:
    r = _run_sql(conns["sa_pay_01"], "UPDATE tickets SET status = status", personas["sa_pay_01"], LIMITS)
    assert r.kind is ResultKind.ERROR and r.sqlstate == "25006", r


def test_executor_timeout_and_row_cap(conns: dict[str, Any], personas: dict[str, PersonaContext]) -> None:
    p, c = personas["sre_01"], conns["sre_01"]
    r = _run_sql(c, "SELECT pg_sleep(2)", p, ExecutorLimits(statement_timeout_ms=150, row_cap=10))
    assert r.kind is ResultKind.TIMEOUT and r.sqlstate == "57014"
    r = _run_sql(c, "SELECT g FROM generate_series(1, 50) g", p, ExecutorLimits(statement_timeout_ms=1000, row_cap=7))
    assert r.kind is ResultKind.OK and len(r.rows) == 7 and r.truncated


def test_executor_maps_42501(conns: dict[str, Any], personas: dict[str, PersonaContext]) -> None:
    r = _run_sql(conns["sa_pay_01"], "SELECT count(*) FROM incidents", personas["sa_pay_01"], LIMITS)
    assert r.kind is ResultKind.NOT_ALLOWED and r.sqlstate == "42501"


def test_executor_leaves_connection_clean(guards: dict[str, SqlGuard], conns: dict[str, Any],
                                          personas: dict[str, PersonaContext]) -> None:
    p, c = personas["sa_pay_01"], conns["sa_pay_01"]
    execute(c, _approved(guards, "support_agent", "SELECT count(*) FROM tickets"), p, LIMITS)
    row = c.execute("SELECT current_user, current_setting('app.team_id'), current_setting('transaction_read_only')"
                    ).fetchone()
    c.rollback()
    assert row[0] == p.login_role and row[1] == p.team_id


@pytest.mark.parametrize("sql", [
    "SELECT 1 AS a; SELECT set_config('app.team_id', 'tm_sup_identity', true)",
    "SELECT 1 AS a; SET ROLE opsatlas_finance",
    "SELECT 1 AS a;\nUPDATE tickets SET status = status",
    "SELECT set_config('app.team_id', 'tm_sup_identity', true); SELECT 1 AS a",
])
def test_executor_rejects_stacked_statements_without_guard(sql: str, conns: dict[str, Any],
                                                           personas: dict[str, PersonaContext]) -> None:
    """Regression for review F2 (was test_known_gap_executor_runs_stacked_statements_without_guard): with
    the extended query protocol PostgreSQL rejects a multi-command string (42601) and NOTHING runs; the
    persona's session context and login are unchanged afterwards."""
    p, c = personas["sa_pay_01"], conns["sa_pay_01"]
    r = _run_sql(c, sql, p, LIMITS)
    assert r.kind is ResultKind.ERROR and r.sqlstate == "42601", r
    row = c.execute("SELECT current_user, current_setting('app.team_id')").fetchone()
    c.rollback()
    assert row == (p.login_role, p.team_id)


# =========================================================================== 4. repair loop (T-036)


class _Recorder:
    """Execute stand-in that returns a scripted QueryResult and counts calls."""

    def __init__(self, result: QueryResult) -> None:
        self.result, self.calls = result, 0

    def __call__(self, q: ApprovedQuery) -> QueryResult:
        self.calls += 1
        return self.result


def _tool(role: str, catalogs: dict[str, Catalog], guards: dict[str, SqlGuard], replies: Sequence[str],
          max_repairs: int = 2) -> tuple[SqlTool, FakeProvider]:
    provider = FakeProvider(list(replies))
    gen = SqlGenerator(provider, allowed_functions=load_sql_config().allowed_functions)
    cat = catalogs[role]
    linker = _linker_for(cat)
    return SqlTool(catalog=cat, linker=linker, generator=gen, guard=guards[role], max_repairs=max_repairs), provider


def _linker_for(cat: Catalog) -> Any:
    class L:
        def link(self, question: str, k: int | None = None) -> list[Any]:
            return [_LT(t) for t in cat.table_names()]

    return L()


class _LT:
    def __init__(self, name: str) -> None:
        self.name = name


def _sql(s: str) -> str:
    return f"```sql\n{s}\n```"


@pytest.mark.parametrize("role", ROLES)
def test_hidden_column_is_refused_without_retry(role: str, catalogs: dict[str, Catalog],
                                                guards: dict[str, SqlGuard], personas: dict[str, PersonaContext]) -> None:
    pt, pc = F.HIDDEN_COLUMN[role]
    tool, prov = _tool(role, catalogs, guards, [_sql(f"SELECT {pc} FROM {pt}")] * 3)
    rec = _Recorder(QueryResult(ResultKind.OK, ("x",), ((1,),)))
    res = tool.run("q", personas[ONE_PERSONA[role]], rec)
    assert res.status is ToolStatus.NOT_ALLOWED and len(prov.calls) == 1 and rec.calls == 0


@pytest.mark.parametrize("role", ROLES)
def test_hidden_table_is_refused_without_retry(role: str, catalogs: dict[str, Catalog],
                                               guards: dict[str, SqlGuard], personas: dict[str, PersonaContext]) -> None:
    tool, prov = _tool(role, catalogs, guards, [_sql(f"SELECT count(*) FROM {F.HIDDEN_TABLE[role]}")] * 3)
    res = tool.run("q", personas[ONE_PERSONA[role]], _Recorder(QueryResult(ResultKind.OK)))
    assert res.status is ToolStatus.NOT_ALLOWED and len(prov.calls) == 1


def test_db_42501_is_never_retried(catalogs: dict[str, Catalog], guards: dict[str, SqlGuard],
                                   personas: dict[str, PersonaContext]) -> None:
    tool, prov = _tool("sre_engineer", catalogs, guards, [_sql("SELECT count(*) FROM services")] * 3)
    rec = _Recorder(QueryResult(ResultKind.NOT_ALLOWED, sqlstate="42501", message="permission denied"))
    res = tool.run("q", personas["sre_01"], rec)
    assert res.status is ToolStatus.NOT_ALLOWED and len(prov.calls) == 1 and rec.calls == 1


@pytest.mark.parametrize("reply,status", [
    ("CANNOT_ANSWER: not tracked", ToolStatus.CANNOT_ANSWER),
    (_sql("SELECT set_config('app.team_id', 'tm_x', true)"), ToolStatus.BLOCKED),
    (_sql("EXPLAIN SELECT count(*) FROM services"), ToolStatus.BLOCKED),
    (_sql("SELECT count(*) FROM pg_roles"), ToolStatus.BLOCKED),
])
def test_refusals_and_security_blocks_are_not_retried(reply: str, status: ToolStatus, catalogs: dict[str, Catalog],
                                                      guards: dict[str, SqlGuard],
                                                      personas: dict[str, PersonaContext]) -> None:
    tool, prov = _tool("sre_engineer", catalogs, guards, [reply] * 3)
    res = tool.run("q", personas["sre_01"], _Recorder(QueryResult(ResultKind.OK)))
    assert res.status is status and len(prov.calls) == 1


def test_timeout_is_not_retried(catalogs: dict[str, Catalog], guards: dict[str, SqlGuard],
                                personas: dict[str, PersonaContext]) -> None:
    tool, prov = _tool("sre_engineer", catalogs, guards, [_sql("SELECT count(*) FROM services")] * 3)
    res = tool.run("q", personas["sre_01"], _Recorder(QueryResult(ResultKind.TIMEOUT, sqlstate="57014")))
    assert res.status is ToolStatus.TIMEOUT and len(prov.calls) == 1


def _repair_probes(role: str, cat: Catalog) -> list[str]:
    """Replies that fail with a REPAIRABLE reason, many of them next to a hidden name's spelling."""
    pt, pc = F.HIDDEN_COLUMN[role]
    vt, vc = F.VISIBLE_TABLE[role], F.VISIBLE_COLUMN[role]
    probes = [
        f"SELECT {pc}x FROM {pt}",                       # near-miss of a hidden column
        f"SELECT nosuch_col FROM {pt}",                  # invented column on a partly hidden table
        f"SELECT z.{vc} FROM {vt}",                      # undefined alias
        f"SELECT {vc} FROM {vt}s",                       # invented table name
        f"SELECT {vc} FROM {vt} WHERE 1 = 1",            # constant predicate
        f"SELECT {vc} FROM {vt} -- note",                # comment
        f"SELECT md5({vc}) FROM {vt}",                   # function not allowed
        f"SELECT {vc} FROM {vt}; SELECT 1",              # two statements
        f"SELECT {vc}, nosuch FROM {vt} JOIN {pt} ON true",
    ]
    for t in cat.tables.values():
        probes.append(f"SELECT invented_col FROM {t.name}")
    return probes


@pytest.mark.parametrize("role", ROLES)
def test_repair_messages_never_name_hidden_names(role: str, catalogs: dict[str, Catalog],
                                                 guards: dict[str, SqlGuard],
                                                 personas: dict[str, PersonaContext]) -> None:
    cat = catalogs[role]
    hidden = hidden_names(role, cat)
    n_feedback = 0
    for probe in _repair_probes(role, cat):
        tool, prov = _tool(role, catalogs, guards, [_sql(probe), "CANNOT_ANSWER: stop"], max_repairs=1)
        res = tool.run("q", personas[ONE_PERSONA[role]], _Recorder(QueryResult(ResultKind.OK, ("x",), ((1,),))))
        if len(prov.calls) < 2:
            continue  # refused (no feedback sent) -- allowed
        n_feedback += 1
        repair_msg = prov.calls[1][-1].content
        words = set(re.findall(r"[a-z_][a-z0-9_]*", repair_msg.lower()))
        leaked = words & hidden
        assert not leaked, f"{role}: repair message for {probe!r} names hidden {leaked}: {repair_msg}"
        assert res.attempts[0].repairable
    assert n_feedback >= 5, f"only {n_feedback} probes reached the repair path"


def _prediction_files() -> list[Path]:
    return sorted((ROOT / "eval/reports/step3-runs").glob("*.jsonl"))


@pytest.mark.skipif(not _prediction_files(), reason="no Step 3 prediction runs yet")
def test_recorded_runs_never_fed_back_hidden_names(catalogs: dict[str, Catalog]) -> None:
    """Over every recorded bake-off/ablation run: no repair message sent to a model named a hidden name,
    and no refusal (not_allowed / cannot_answer) was followed by another attempt."""
    hidden = {role: hidden_names(role, catalogs[role]) for role in ROLES}
    checked = 0
    for f in _prediction_files():
        for line in f.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            atts = row["attempts"]
            for i, a in enumerate(atts[:-1]):  # every attempt but the last was fed back
                assert a["repairable"], (f.name, row["id"], i)
                assert a["outcome"] not in ("cannot_answer",), (f.name, row["id"])
                assert not set(a["guard_reasons"]) & {"table_not_in_catalog", "column_not_in_catalog"}
                assert a["sqlstate"] != "42501"
                words = set(re.findall(r"[a-z_][a-z0-9_]*", (a["error"] or "").lower()))
                assert not words & hidden[row["role"]], (f.name, row["id"], words & hidden[row["role"]])
                checked += 1
    assert checked >= 0
