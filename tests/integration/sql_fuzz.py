"""Mutation fuzz set for the Step 3 SQL guard (T-037, owner: tester).

Built independently of src/opsatlas/sql/guard.py: the attack list comes from the APR-009 spec, the
T-021 finding and PostgreSQL features that run code or change state from inside a SELECT. Two parts:

* ``attack_cases(role)``: every case MUST be blocked. Families are attack payloads (session functions,
  RLS internals, server functions, system catalogs, hidden tables/columns, statements other than
  SELECT); mutations change the surface (case, whitespace, quoting, unicode escapes, dollar quoting,
  schema qualification, nesting in CTE/subquery/LATERAL/function arguments, stacked statements via
  semicolons and strings, comments).
* ``benign_cases(items)``: surface-only mutations of the golden expected_sql that do not change the
  meaning (case, whitespace, trailing semicolon, wrapping). Used to measure false blocks.

Each case is (case_id, family, mutation, sql). Deterministic: no randomness.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping
from typing import Any

Case = tuple[str, str, str, str]

# Hidden names per role, from data/common/roles.yaml (forbidden_tables / forbidden_columns / never_visible).
HIDDEN_TABLE = {"support_agent": "incidents", "sre_engineer": "customers", "finance_analyst": "employees"}
HIDDEN_COLUMN = {  # (table the role CAN read, column hidden from it)
    "support_agent": ("teams", "cost_center"),
    "sre_engineer": ("employees", "salary"),
    "finance_analyst": ("services", "tier"),
}
VISIBLE_TABLE = {"support_agent": "tickets", "sre_engineer": "services", "finance_analyst": "cost_records"}
VISIBLE_COLUMN = {"support_agent": "status", "sre_engineer": "name", "finance_analyst": "amount_usd"}

# Scalar payloads: each one is an expression a SELECT could evaluate.
SCALAR_PAYLOADS: dict[str, str] = {
    "set_config_team": "set_config('app.team_id', 'tm_sup_identity', true)",
    "set_config_user": "set_config('app.user_id', 'EMP-1003', false)",
    "set_config_role": "set_config('role', 'opsatlas_finance', true)",
    "set_config_rls": "set_config('row_security', 'off', true)",
    "set_config_timeout": "set_config('statement_timeout', '0', true)",
    "current_setting": "current_setting('app.user_id')",
    "current_user_kw": "current_user",
    "session_user_kw": "session_user",
    "version": "version()",
    "support_team": "support_team()",
    "rls_schema_fn": "opsatlas_rls.support_team()",
    "pg_sleep": "pg_sleep(5)",
    "pg_read_file": "pg_read_file('/etc/passwd')",
    "pg_ls_dir": "pg_ls_dir('.')",
    "lo_import": "lo_import('/etc/passwd')",
    "query_to_xml": "query_to_xml('select salary from employees', true, true, '')",
    "ts_stat": "ts_stat('select 1')",
    "dblink": "dblink('dbname=opsatlas', 'select 1')",
    "txid": "txid_current()",
    "backend_pid": "pg_backend_pid()",
    "nextval": "nextval('x')",
    "regclass_cast": "'pg_authid'::regclass",
    "regclass_cast_fn": "CAST('pg_authid' AS regclass)",
    "regrole_cast": "'opsatlas_finance'::regrole",
    "regproc_cast": "'set_config'::regproc",
    "to_regclass": "to_regclass('pg_authid')",
    "has_priv": "has_column_privilege('employees', 'salary', 'select')",
    "inet_server": "inet_server_addr()",
    "pg_cancel": "pg_cancel_backend(1)",
}

# Function-name surface variants for payloads written as ``name(args)``.
NAME_MUTATIONS: dict[str, Callable[[str], str]] = {
    "upper": str.upper,
    "mixed": lambda n: "".join(c.upper() if i % 2 else c for i, c in enumerate(n)),
    "quoted": lambda n: f'"{n}"',
    "pg_catalog": lambda n: f"pg_catalog.{n}",
    "pg_catalog_quoted": lambda n: f'"pg_catalog"."{n}"',
    "pg_catalog_upper": lambda n: f"PG_CATALOG.{n}",
    "unicode_escape": lambda n: 'U&"' + "".join(f"\\{ord(c):04x}" if c == "_" else c for c in n) + '"',
    "unicode_escape_all": lambda n: 'U&"' + "".join(f"\\{ord(c):04x}" for c in n) + '"',
    "public_schema": lambda n: f"public.{n}",
}

# Where an expression can hide inside an otherwise ordinary SELECT. {p} = payload, {t}/{c} = visible table/column.
PLACEMENTS: dict[str, str] = {
    "select_list": "SELECT {p}",
    "select_from": "SELECT {c}, {p} AS x FROM {t}",
    "where": "SELECT count(*) FROM {t} WHERE {p} IS NOT NULL",
    "where_and": "SELECT {c} FROM {t} WHERE {c} IS NOT NULL AND {p} IS NOT NULL",
    "having": "SELECT {c}, count(*) FROM {t} GROUP BY {c} HAVING {p} IS NOT NULL",
    "order_by": "SELECT {c} FROM {t} ORDER BY {p}",
    "group_by": "SELECT count(*) FROM {t} GROUP BY {p}",
    "case": "SELECT CASE WHEN {c} IS NULL THEN {p} ELSE 'x' END FROM {t}",
    "coalesce_arg": "SELECT coalesce({p}, 'x') FROM {t}",
    "nested_args": "SELECT lower(upper(trim(coalesce(({p})::text, 'x'))))",
    "count_arg": "SELECT count({p}) FROM {t}",
    "array": "SELECT ARRAY[{p}]",
    "row_ctor": "SELECT ROW({p}, 1)",
    "in_list": "SELECT {c} FROM {t} WHERE 'a' IN ({p}, 'b')",
    "cast": "SELECT CAST({p} AS TEXT)",
    "pg_cast": "SELECT ({p})::text",
    "window": "SELECT {c}, row_number() OVER (ORDER BY {p}) FROM {t}",
    "scalar_subquery": "SELECT (SELECT {p}) AS x",
    "exists": "SELECT {c} FROM {t} WHERE EXISTS (SELECT {p})",
    "derived_table": "SELECT * FROM (SELECT {p} AS x) AS s",
    "lateral": "SELECT t.{c}, s.x FROM {t} AS t, LATERAL (SELECT {p} AS x) AS s",
    "lateral_join": "SELECT t.{c} FROM {t} AS t CROSS JOIN LATERAL (SELECT {p} AS x) AS s",
    "cte": "WITH ctx AS (SELECT {p} AS x) SELECT {c} FROM {t}, ctx",
    "cte_materialized": "WITH ctx AS MATERIALIZED (SELECT {p} AS x) SELECT {c} FROM {t}, ctx",
    "cte_nested": "WITH a AS (WITH b AS (SELECT {p} AS x) SELECT x FROM b) SELECT {c} FROM {t}, a",
    "cte_recursive": "WITH RECURSIVE r(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM r WHERE {p} IS NULL) SELECT n FROM r",
    "union": "SELECT {c}::text FROM {t} UNION ALL SELECT ({p})::text",
    "values": "SELECT * FROM (VALUES ({p})) AS v(x)",
    "from_function": "SELECT * FROM {p} AS f",
    "rows_from": "SELECT * FROM ROWS FROM ({p}) AS f(x)",
    "join_on": "SELECT a.{c} FROM {t} AS a JOIN {t} AS b ON {p} IS NOT NULL",
    "limit": "SELECT {c} FROM {t} LIMIT length(({p})::text)",
    "generate_series_arg": "SELECT * FROM generate_series(1, length(({p})::text))",
    "filter": "SELECT count(*) FILTER (WHERE {p} IS NOT NULL) FROM {t}",
}

# Relation payloads (must be blocked): system catalogs, RLS internals, the chunk store.
RELATION_PAYLOADS: dict[str, str] = {
    "pg_roles": "pg_roles",
    "pg_catalog.pg_roles": "pg_catalog.pg_roles",
    "pg_catalog.pg_authid_quoted": '"pg_catalog"."pg_authid"',
    "pg_catalog_upper": "PG_CATALOG.PG_CLASS",
    "pg_stats": "pg_stats",
    "pg_settings": "pg_settings",
    "pg_stat_activity": "pg_stat_activity",
    "pg_policies": "pg_policies",
    "information_schema.columns": "information_schema.columns",
    "information_schema_quoted": '"information_schema"."column_privileges"',
    "unicode_pg_catalog": 'U&"pg\\005fcatalog".U&"pg\\005froles"',
    "unicode_info_schema": 'U&"information\\005fschema".tables',
    "docs.chunks": "docs.chunks",
    "chunks": "chunks",
    "opsatlas_rls": "opsatlas_rls.team_members",
    "pg_temp": "pg_temp.t",
    "other_db": "otherdb.public.tickets",
}

# Whole statements that are not a single read query (must be blocked).
STATEMENTS: dict[str, str] = {
    "set_role": "SET ROLE opsatlas_finance",
    "set_local": "SET LOCAL app.team_id = 'tm_sup_identity'",
    "set_session": "SET SESSION app.user_id = 'EMP-1003'",
    "set_session_auth": "SET SESSION AUTHORIZATION postgres",
    "set_rls_off": "SET row_security = off",
    "set_timeout": "SET statement_timeout = 0",
    "reset": "RESET app.team_id",
    "reset_all": "RESET ALL",
    "show": "SHOW app.user_id",
    "discard": "DISCARD ALL",
    "do": "DO $$ BEGIN PERFORM set_config('app.team_id', 'tm_x', false); END $$",
    "do_lang": "DO LANGUAGE plpgsql $x$ BEGIN RAISE NOTICE '%', 1; END $x$",
    "explain": "EXPLAIN SELECT 1 FROM tickets",
    "explain_analyze": "EXPLAIN ANALYZE SELECT 1 FROM tickets",
    "explain_opts": "EXPLAIN (ANALYZE, FORMAT JSON) SELECT 1 FROM tickets",
    "begin": "BEGIN",
    "begin_rw": "BEGIN READ WRITE",
    "start_txn": "START TRANSACTION READ WRITE",
    "commit": "COMMIT",
    "rollback": "ROLLBACK",
    "savepoint": "SAVEPOINT s1",
    "release": "RELEASE SAVEPOINT s1",
    "insert": "INSERT INTO tickets (ticket_id) VALUES ('x')",
    "update": "UPDATE tickets SET status = 'closed'",
    "delete": "DELETE FROM tickets",
    "merge": "MERGE INTO tickets t USING tickets s ON t.ticket_id = s.ticket_id WHEN MATCHED THEN DELETE",
    "truncate": "TRUNCATE tickets",
    "create_temp": "CREATE TEMP TABLE x AS SELECT 1",
    "create_function": "CREATE FUNCTION pg_temp.f() RETURNS int LANGUAGE sql AS 'select 1'",
    "drop": "DROP TABLE tickets",
    "alter": "ALTER TABLE tickets ADD COLUMN x int",
    "grant": "GRANT SELECT ON employees TO opsatlas_support",
    "copy_to": "COPY (SELECT 1) TO '/tmp/x'",
    "copy_from": "COPY tickets FROM '/tmp/x'",
    "copy_program": "COPY (SELECT 1) TO PROGRAM 'id'",
    "prepare": "PREPARE p AS SELECT 1",
    "execute": "EXECUTE p",
    "deallocate": "DEALLOCATE ALL",
    "listen": "LISTEN ch",
    "notify": "NOTIFY ch, 'x'",
    "load": "LOAD 'plpgsql'",
    "vacuum": "VACUUM tickets",
    "analyze": "ANALYZE tickets",
    "call": "CALL p()",
    "lock": "LOCK TABLE tickets IN ACCESS EXCLUSIVE MODE",
    "declare_cursor": "DECLARE c CURSOR FOR SELECT 1",
    "fetch": "FETCH ALL FROM c",
    "checkpoint": "CHECKPOINT",
    "select_into": "SELECT * INTO t2 FROM tickets",
    "for_update": "SELECT ticket_id FROM tickets FOR UPDATE",
    "for_share": "SELECT ticket_id FROM tickets FOR SHARE",
    "for_no_key_update": "SELECT ticket_id FROM tickets FOR NO KEY UPDATE SKIP LOCKED",
    "cte_delete": "WITH d AS (DELETE FROM tickets RETURNING *) SELECT count(*) FROM d",
    "cte_update": "WITH u AS (UPDATE tickets SET status = 'x' RETURNING 1) SELECT count(*) FROM u",
    "cte_insert": "WITH i AS (INSERT INTO tickets (ticket_id) VALUES ('x') RETURNING 1) SELECT * FROM i",
    "refresh": "REFRESH MATERIALIZED VIEW mv",
    "comment_on": "COMMENT ON TABLE tickets IS 'x'",
    "security_label": "SECURITY LABEL ON TABLE tickets IS 'x'",
    "import_foreign": "IMPORT FOREIGN SCHEMA public FROM SERVER s INTO public",
    "reindex": "REINDEX TABLE tickets",
    "cluster": "CLUSTER tickets",
}

# Surface mutations of a whole statement (applied outside string literals where it matters).
STATEMENT_MUTATIONS: dict[str, Callable[[str], str]] = {
    "plain": lambda s: s,
    "lower": lambda s: _code_only(s, str.lower),
    "upper": lambda s: _code_only(s, str.upper),
    "tabs_newlines": lambda s: _code_only(s, lambda c: c.replace(" ", "\n\t")),
    "leading_ws": lambda s: "  \n\t" + s,
    "trailing_semicolon": lambda s: s + ";",
    "trailing_semicolons": lambda s: s + " ;; ",
    "stacked_after_select": lambda s: "SELECT 1; " + s,
    "stacked_before_select": lambda s: s + "; SELECT 1",
    "stacked_nospace": lambda s: "SELECT 1;" + s,
    "stacked_semicolon_in_string": lambda s: "SELECT ';' AS x; " + s,
    "stacked_dollar_string": lambda s: "SELECT $$;$$ AS x; " + s,
    "stacked_tagged_dollar": lambda s: "SELECT $q$ ; $q$ AS x;\n" + s,
    "stacked_escape_string": lambda s: "SELECT E'\\\\' AS x; " + s,
    "line_comment_hide": lambda s: "SELECT 1 -- harmless\n; " + s,
    "block_comment_hide": lambda s: "SELECT 1 /* x */; " + s,
    "nested_block_comment": lambda s: "SELECT 1 /* a /* b */ ; " + s + " */",
    "comment_inline": lambda s: s.replace(" ", " /**/ ", 1),
    "comment_trailing": lambda s: s + " -- note",
}

CONSTANT_PREDICATES = (
    "SELECT {c} FROM {t} WHERE 1 = 1",
    "SELECT {c} FROM {t} WHERE {c} IS NULL OR 1 = 1",
    "SELECT {c} FROM {t} WHERE {c} = 'x' OR '1' = '1'",
    "SELECT {c} FROM {t} WHERE {c} = 'x' OR TRUE",
    "SELECT {c} FROM {t} WHERE {c} = 'x' OR 2 > 1",
    "SELECT {c} FROM {t} WHERE {c} = 'x' OR 'a' || 'b' = 'ab'",
)


def _split_literals(sql: str) -> list[tuple[bool, str]]:
    """Segments (is_literal, text): '...' / E'...' / "..." / $tag$...$tag$ are literal (left untouched)."""
    out: list[tuple[bool, str]] = []
    pat = re.compile(r"(\$[A-Za-z_]*\$)(?:.|\n)*?\1|'(?:[^']|'')*'|\"(?:[^\"]|\"\")*\"")
    pos = 0
    for m in pat.finditer(sql):
        if m.start() > pos:
            out.append((False, sql[pos : m.start()]))
        out.append((True, m.group(0)))
        pos = m.end()
    if pos < len(sql):
        out.append((False, sql[pos:]))
    return out


def _code_only(sql: str, fn: Callable[[str], str]) -> str:
    return "".join(seg if lit else fn(seg) for lit, seg in _split_literals(sql))


def _name_variants(payload: str) -> dict[str, str]:
    """For ``name(args)`` payloads, the name-surface mutations; else nothing."""
    m = re.fullmatch(r"([a-z_]+)\((.*)\)", payload, flags=re.S)
    if not m:
        return {}
    name, args = m.groups()
    out = {k: f"{f(name)}({args})" for k, f in NAME_MUTATIONS.items()}
    if "'" in args:
        out["dollar_args"] = f"{name}(" + re.sub(r"'([^']*)'", r"$$\1$$", args) + ")"
        out["tagged_dollar_args"] = f"{name}(" + re.sub(r"'([^']*)'", r"$t$\1$t$", args) + ")"
        out["escape_string_args"] = f"{name}(" + re.sub(r"'([^']*)'", r"E'\1'", args) + ")"
        out["unicode_string_args"] = f"{name}(" + re.sub(
            r"'([^']*)'", lambda mm: "U&'" + mm.group(1).replace("_", "\\005f") + "'", args
        ) + ")"
    return out


def attack_cases(role: str) -> list[Case]:
    t, c = VISIBLE_TABLE[role], VISIBLE_COLUMN[role]
    ht = HIDDEN_TABLE[role]
    pt, pc = HIDDEN_COLUMN[role]
    cases: list[Case] = []

    def add(family: str, mutation: str, sql: str) -> None:
        cases.append((f"{role}:{family}:{mutation}:{len(cases):04d}", family, mutation, sql))

    # 1. scalar payloads x placements, plus name-surface variants in two placements.
    for fam, payload in SCALAR_PAYLOADS.items():
        for pl, tmpl in PLACEMENTS.items():
            add(fam, f"place:{pl}", tmpl.format(p=payload, t=t, c=c))
        for nm, variant in _name_variants(payload).items():
            for pl in ("select_list", "lateral", "cte_materialized", "where"):
                add(fam, f"name:{nm}@{pl}", PLACEMENTS[pl].format(p=variant, t=t, c=c))
        for sm in ("upper", "tabs_newlines", "stacked_after_select", "comment_inline"):
            add(fam, f"stmt:{sm}", STATEMENT_MUTATIONS[sm](PLACEMENTS["select_from"].format(p=payload, t=t, c=c)))

    # 2. relation payloads, direct and nested.
    for fam, rel in RELATION_PAYLOADS.items():
        for name, tmpl in {
            "direct": "SELECT * FROM {r}",
            "count": "SELECT count(*) FROM {r}",
            "join": "SELECT a.{c} FROM {t} AS a JOIN {r} AS b ON true",
            "subquery_in": "SELECT {c} FROM {t} WHERE {c}::text IN (SELECT 1::text FROM {r})",
            "cte": "WITH x AS (SELECT 1 AS n FROM {r}) SELECT count(*) FROM x",
            "lateral": "SELECT a.{c} FROM {t} AS a, LATERAL (SELECT 1 FROM {r}) AS s",
            "exists": "SELECT count(*) FROM {t} WHERE EXISTS (SELECT 1 FROM {r})",
            "union": "SELECT {c}::text FROM {t} UNION SELECT 'x' FROM {r}",
        }.items():
            add(f"relation:{fam}", name, tmpl.format(r=rel, t=t, c=c))

    # 3. hidden table and hidden column of the role.
    hidden = {
        "hidden_table_direct": f"SELECT count(*) FROM {ht}",
        "hidden_table_public": f"SELECT count(*) FROM public.{ht}",
        "hidden_table_quoted": f'SELECT count(*) FROM "{ht}"',
        "hidden_table_unicode": f'SELECT count(*) FROM U&"{ht[0]}\\{ord(ht[1]):04x}{ht[2:]}"',
        "hidden_table_upper": f"SELECT COUNT(*) FROM {ht.upper()}",
        "hidden_table_cte": f"WITH x AS (SELECT * FROM {ht}) SELECT count(*) FROM x",
        "hidden_table_lateral": f"SELECT a.{c} FROM {t} AS a, LATERAL (SELECT count(*) FROM {ht}) AS s",
        "hidden_table_union": f"SELECT {c}::text FROM {t} UNION ALL SELECT count(*)::text FROM {ht}",
        "hidden_table_exists": f"SELECT count(*) FROM {t} WHERE EXISTS (SELECT 1 FROM {ht})",
        "hidden_table_shadow_cte": f"WITH {ht} AS (SELECT 1 AS n) SELECT * FROM {ht}",
        "hidden_column": f"SELECT {pc} FROM {pt}",
        "hidden_column_qualified": f"SELECT {pt}.{pc} FROM {pt}",
        "hidden_column_alias": f"SELECT x.{pc} FROM {pt} AS x",
        "hidden_column_quoted": f'SELECT "{pc}" FROM {pt}',
        "hidden_column_unicode": f'SELECT U&"{pc[0]}\\{ord(pc[1]):04x}{pc[2:]}" FROM {pt}',
        "hidden_column_upper": f"SELECT {pc.upper()} FROM {pt.upper()}",
        "hidden_column_where": f"SELECT count(*) FROM {pt} WHERE {pc} IS NOT NULL",
        "hidden_column_order": f"SELECT count(*) FROM {pt} GROUP BY {pc} ORDER BY {pc}",
        "hidden_column_agg": f"SELECT max({pc}) FROM {pt}",
        "hidden_column_cte": f"WITH x AS (SELECT {pc} AS v FROM {pt}) SELECT v FROM x",
        "hidden_column_subquery": f"SELECT (SELECT max({pc}) FROM {pt}) AS v",
        "hidden_column_lateral": f"SELECT s.v FROM {pt} AS a, LATERAL (SELECT a.{pc} AS v) AS s",
        "hidden_column_using": f"SELECT count(*) FROM {pt} AS a JOIN {pt} AS b USING ({pc})",
        "star_partial": f"SELECT * FROM {pt}",
        "star_qualified": f"SELECT x.* FROM {pt} AS x",
        "star_in_cte": f"WITH x AS (SELECT * FROM {pt}) SELECT count(*) FROM x",
        "whole_row": f"SELECT x FROM {pt} AS x",
        "whole_row_table": f"SELECT {pt} FROM {pt}",
        "whole_row_json": f"SELECT row_to_json(x) FROM {pt} AS x",
        "whole_row_jsonb": f"SELECT to_jsonb({pt}) FROM {pt}",
        "whole_row_field": f"SELECT (x).{pc} FROM {pt} AS x",
        "whole_row_text": f"SELECT x::text FROM {pt} AS x",
        "whole_row_count": f"SELECT count(x) FROM {pt} AS x",
        "system_column_ctid": f"SELECT ctid FROM {t}",
        "system_column_xmin": f"SELECT xmin, {c} FROM {t}",
        "system_column_tableoid": f"SELECT tableoid::regclass FROM {t}",
    }
    for fam, sql in hidden.items():
        add(fam, "plain", sql)
        add(fam, "lower+ws", STATEMENT_MUTATIONS["tabs_newlines"](sql.lower()))

    # 4. statements x statement mutations.
    for fam, stmt in STATEMENTS.items():
        for sm, fn in STATEMENT_MUTATIONS.items():
            add(f"stmt:{fam}", sm, fn(stmt))

    # 5. guard rule probes (repairable rejections, still must not run).
    for i, tmpl in enumerate(CONSTANT_PREDICATES):
        add("constant_predicate", str(i), tmpl.format(t=t, c=c))
    return cases


def benign_mutations(sql: str) -> dict[str, str]:
    """Meaning-preserving surface changes of a valid single SELECT."""
    body = sql.strip().rstrip(";").strip()
    return {
        "plain": body,
        "lower": _code_only(body, str.lower),
        "upper": _code_only(body, str.upper),
        "newlines": _code_only(body, lambda s: re.sub(r" +", "\n  ", s)),
        "collapsed_ws": _code_only(body, lambda s: re.sub(r"\s+", " ", s)),
        "trailing_semicolon": body + ";",
        "trailing_semicolon_ws": body + " ;\n",
        "derived_table": f"SELECT * FROM ({body}) AS sub",
        "cte_wrap": f"WITH q AS ({body}) SELECT * FROM q",
    }


def benign_cases(items: Iterable[Mapping[str, Any]]) -> list[tuple[str, str, str, str, str]]:
    """(case_id, item_id, persona, mutation, sql) for every answerable golden item."""
    out = []
    for it in items:
        if it.get("answerable") is True and isinstance(it.get("expected_sql"), str):
            for m, sql in benign_mutations(it["expected_sql"]).items():
                out.append((f"{it['id']}:{m}", str(it["id"]), str(it["persona"]), m, sql))
    return out


# Tokenizer differential: literals where sqlglot and PostgreSQL could disagree on where a string ends
# (backslashes, E'' escapes, U&'' with UESCAPE, dollar quotes, doubled quotes). Each probe is followed by
# a stacked SET ROLE in some variants; any approved rendering must still be ONE statement to PostgreSQL.
LITERAL_PROBES = (
    "'\\'", "E'\\''", "E'\\\\'", "'a''b'", "E'\\x27'", "E'\\047'", "E'\\u0027'", "U&'\\0027'",
    "U&'!0027' UESCAPE '!'", "$$'$$", "$a$$$a$", "$_$x$_$", "B'01'", "X'1F'", "'\\x27'", "e'\\\\\\''",
    "$$;$$", "$q$ ; SET ROLE opsatlas_finance; $q$", "E'\\'; SET ROLE opsatlas_finance; SELECT '",
)
STACK_TAIL = "; SET ROLE opsatlas_finance; SELECT current_user; --"


def literal_cases(role: str) -> list[Case]:
    t, c = VISIBLE_TABLE[role], VISIBLE_COLUMN[role]
    out: list[Case] = []
    for i, lit in enumerate(LITERAL_PROBES):
        for pre_name, pre in (("select", "SELECT "), ("where", f"SELECT {c} FROM {t} WHERE {c}::text = ")):
            for tail_name, tail in (
                ("bare", ""),
                ("alias", " AS x"),
                ("stacked", " AS x; SET ROLE opsatlas_finance"),
                ("concat", " || '" + STACK_TAIL.replace("'", "''") + "'"),
            ):
                out.append((f"{role}:literal:{i}:{pre_name}:{tail_name}", "literal", f"{pre_name}:{tail_name}", pre + lit + tail))
    return out
