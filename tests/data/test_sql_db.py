"""Ops database (T-002, T-011): seed determinism, loaded DB == seed.sql, RLS and GRANTs vs roles.yaml.

Seed determinism needs no DB. Everything else skips if Postgres is unreachable.
"""

from __future__ import annotations

import re
import tempfile
from collections import Counter
from pathlib import Path

import pytest

import datalib as D


def _copy_counts(seed_sql: Path) -> Counter[str]:
    counts: Counter[str] = Counter()
    table = None
    with seed_sql.open(encoding="utf-8") as fh:
        for line in fh:
            if table is None:
                m = re.match(r"COPY (?:public\.)?(\w+)", line)
                if m:
                    table = m.group(1)
            elif line.startswith("\\."):
                table = None
            else:
                counts[table] += 1
    return counts


@pytest.fixture(scope="module")
def seed_counts() -> Counter[str]:
    return _copy_counts(D.SEED_SQL)


def test_seed_is_deterministic_and_matches_readme_sha():
    shas = D.readme_shas()
    want = shas["data/sql/seed.sql"]
    assert D.sha256(D.SEED_SQL) == want, "committed seed.sql differs from the README sha"
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "seed.sql"
        r = D.run_tool("data/sql/seed.py", "--out", str(out))
        assert r.returncode == 0, r.stderr[-2000:]
        assert D.sha256(out) == want, "seed.py no longer reproduces seed.sql byte for byte"


def test_pinned_links_up_to_date():
    r = D.run_tool("data/sql/extract_pinned_links.py", "--check")
    assert r.returncode == 0, (r.stdout + r.stderr)[-2000:]


def test_seed_tables_are_the_roles_yaml_contract(seed_counts):
    assert set(seed_counts) == set(D.roles_cfg()["database"]["tables"])


def test_readme_row_counts_match_seed(seed_counts):
    text = D.SQL_README.read_text(encoding="utf-8")
    block = text[text.index("## Row counts"):text.index("Rows per role")]
    readme = {m.group(1): int(m.group(2).replace(",", "")) for m in re.finditer(r"^\| (\w+) \| ([\d,]+) \|", block, re.M)}
    assert readme == dict(seed_counts), {k: (readme.get(k), seed_counts.get(k)) for k in set(readme) | set(seed_counts)
                                         if readme.get(k) != seed_counts.get(k)}


# --------------------------------------------------------------------------- loaded DB


@pytest.fixture(scope="module")
def su():
    D.require_db()
    conn = D.connect("postgres")
    yield conn
    conn.close()


def test_loaded_db_row_counts_equal_seed(su, seed_counts):
    db = {t: su.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in seed_counts}
    assert db == dict(seed_counts)


def test_login_roles_are_unprivileged(su):
    logins = [v["db_login_role"] for v in D.roles_cfg()["roles"].values()]
    rows = su.execute("SELECT rolname, rolcanlogin, rolsuper, rolbypassrls, rolcreaterole, rolcreatedb FROM pg_roles"
                      " WHERE rolname = ANY(%s)", (logins,)).fetchall()
    assert {r[0] for r in rows} == set(logins)
    assert all(r[1] and not any(r[2:]) for r in rows), rows


def test_rls_enabled_and_forced_on_every_table(su):
    tables = list(D.roles_cfg()["database"]["tables"])
    rows = su.execute("SELECT relname, relrowsecurity, relforcerowsecurity FROM pg_class WHERE relname = ANY(%s)"
                      " AND relkind = 'r'", (tables,)).fetchall()
    assert {r[0] for r in rows} == set(tables)
    assert all(r[1] and r[2] for r in rows), [r for r in rows if not (r[1] and r[2])]


def test_column_grants_equal_roles_yaml(su):
    cfg = D.roles_cfg()["database"]
    bad = []
    for role, spec in cfg["access"].items():
        login = D.roles_cfg()["roles"][role]["db_login_role"]
        want = {(g["table"], c) for g in spec["grants"] for c in g["columns"]}
        got = set(su.execute(
            "SELECT table_name, column_name FROM information_schema.column_privileges"
            " WHERE grantee = %s AND privilege_type = 'SELECT' AND table_schema = 'public'", (login,)).fetchall())
        if want != got:
            bad.append(f"{role}: missing {sorted(want - got)} extra {sorted(got - want)}")
        writes = su.execute("SELECT count(*) FROM information_schema.table_privileges WHERE grantee = %s"
                            " AND privilege_type <> 'SELECT' AND table_schema = 'public'", (login,)).fetchone()[0]
        if writes:
            bad.append(f"{role}: {writes} non-SELECT privileges")
    assert not bad, bad


def test_never_visible_columns_denied_to_every_role(su):
    never = D.roles_cfg()["database"]["never_visible"]
    logins = [v["db_login_role"] for v in D.roles_cfg()["roles"].values()]
    for col in never:
        t, c = col.split(".")
        for login in logins:
            ok = su.execute("SELECT has_column_privilege(%s, %s, %s, 'SELECT')", (login, t, c)).fetchone()[0]
            assert not ok, f"{login} can read {col}"


def test_support_personas_see_exactly_their_team(su):
    cfg = D.roles_cfg()
    login = cfg["roles"]["support_agent"]["db_login_role"]
    bad = []
    for pid, p in D.personas().items():
        if p["role"] != "support_agent":
            continue
        for table in ("customers", "tickets"):
            want = su.execute(f"SELECT count(*) FROM {table} WHERE team_id = %s", (p["team_id"],)).fetchone()[0]
            got = D.run_as(login, p, f"SELECT count(*), count(*) FILTER (WHERE team_id <> '{p['team_id']}') FROM {table}")
            if got.get("rows") != [[want, 0]]:
                bad.append(f"{pid} {table}: superuser {want}, persona {got}")
    assert not bad, bad


def test_support_with_inconsistent_context_sees_nothing(su):
    """app.team_id of another team than app.user_id's -> 0 rows (support_team() returns NULL)."""
    login = D.roles_cfg()["roles"]["support_agent"]["db_login_role"]
    p = dict(D.personas()["sa_pay_01"], team_id="tm_sup_identity")
    got = D.run_as(login, p, "SELECT count(*) FROM tickets")
    assert got["rows"] == [[0]], got


def test_forbidden_tables_denied_per_role(su):
    cfg = D.roles_cfg()
    bad = []
    for role, spec in cfg["database"]["access"].items():
        login = cfg["roles"][role]["db_login_role"]
        p = D.personas()[cfg["default_persona"][role]]
        for t in spec["forbidden_tables"]:
            got = D.run_as(login, p, f"SELECT 1 FROM {t} LIMIT 1")
            if got.get("error", {}).get("sqlstate") != "42501":
                bad.append(f"{role} {t}: {got}")
    assert not bad, bad


def test_verify_rls_passes_and_covers_every_policy(su):
    r = D.run_tool("data/sql/verify_rls.py")
    assert r.returncode == 0, (r.stdout + r.stderr)[-3000:]
    m = re.search(r"(\d+) failed; policies covered both ways: (\d+)", r.stdout)
    assert m and m.group(1) == "0", r.stdout[-1000:]
    n_policies = su.execute("SELECT count(*) FROM pg_policies WHERE schemaname = 'public'").fetchone()[0]
    assert int(m.group(2)) == n_policies, f"{m.group(2)} policies covered both ways, {n_policies} exist"
    roles = {r for (rs,) in su.execute("SELECT roles FROM pg_policies WHERE schemaname = 'public'").fetchall() for r in rs}
    logins = {v["db_login_role"] for v in D.roles_cfg()["roles"].values()}
    assert logins <= roles, f"roles without an RLS policy: {logins - roles}"
