"""Per-role schema catalog for the Text-to-SQL tool (T-031).

A role's catalog is the INTERSECTION of two independent sources, so a mistake in one never widens it:

1. what the database lets the role's login see: ``information_schema.columns`` read on a connection
   logged in as that role only lists columns the role holds a privilege on (table or column GRANT);
2. what ``data/common/roles.yaml`` allows: ``database.access.<role>.grants`` columns, minus the role's
   ``forbidden_tables`` / ``forbidden_columns`` and the global ``never_visible`` list.

Table comments (``COMMENT ON TABLE``) and column comments are attached when present; they feed the
schema linker and the generator prompt. The guard (opsatlas.sql.guard) uses the catalog to reject any
table or column outside it; the database grants and RLS remain the enforcement layer behind it.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Any

import psycopg
import yaml

from opsatlas.ingest.acl import DEFAULT_ROLES_PATH

SCHEMA = "public"


class CatalogError(RuntimeError):
    """Raised when roles.yaml is malformed or a catalog is built on the wrong connection."""


@dataclass(frozen=True)
class ColumnInfo:
    name: str
    data_type: str
    comment: str | None = None


@dataclass(frozen=True)
class TableInfo:
    name: str
    columns: tuple[ColumnInfo, ...]
    comment: str | None = None

    @property
    def column_names(self) -> frozenset[str]:
        return frozenset(c.name for c in self.columns)


@dataclass(frozen=True)
class Catalog:
    """Tables and columns one role may query. ``missing`` lists roles.yaml grants the DB did not show."""

    role: str
    tables: Mapping[str, TableInfo]
    missing: frozenset[str] = field(default_factory=frozenset)

    def __post_init__(self) -> None:
        object.__setattr__(self, "tables", MappingProxyType(dict(self.tables)))

    def has_table(self, table: str) -> bool:
        return table in self.tables

    def has_column(self, table: str, column: str) -> bool:
        t = self.tables.get(table)
        return t is not None and column in t.column_names

    def table_names(self) -> list[str]:
        return sorted(self.tables)

    def sqlglot_schema(self) -> dict[str, dict[str, str]]:
        """``{table: {column: type}}`` for sqlglot's qualifier (unknown columns then fail validation)."""
        return {t.name: {c.name: c.data_type.upper() for c in t.columns} for t in self.tables.values()}

    def render(self, tables: Iterable[str] | None = None) -> str:
        """Compact schema text for a prompt: one line per table, comment as a trailing ``--`` note."""
        names = self.table_names() if tables is None else [t for t in tables if t in self.tables]
        lines = []
        for name in names:
            t = self.tables[name]
            cols = ", ".join(f"{c.name} {c.data_type}" for c in t.columns)
            note = f" -- {t.comment}" if t.comment else ""
            lines.append(f"{name}({cols}){note}")
        return "\n".join(lines)


@dataclass(frozen=True)
class RoleAccess:
    """roles.yaml allow-list for one role: table -> allowed columns."""

    role: str
    allowed: Mapping[str, frozenset[str]]

    def __post_init__(self) -> None:
        object.__setattr__(self, "allowed", MappingProxyType(dict(self.allowed)))


@dataclass(frozen=True)
class SchemaRow:
    """One column as seen through information_schema on the role's own connection."""

    table: str
    column: str
    data_type: str
    table_comment: str | None = None
    column_comment: str | None = None


def _database(raw: Mapping[str, Any]) -> Mapping[str, Any]:
    db = raw.get("database")
    if not isinstance(db, Mapping):
        raise CatalogError("roles file has no 'database' mapping")
    return db


def all_table_columns(raw: Mapping[str, Any]) -> dict[str, frozenset[str]]:
    """Every table of the schema contract (``database.tables``) with ALL its columns."""
    tables = _database(raw).get("tables")
    if not isinstance(tables, Mapping) or not tables:
        raise CatalogError("roles file has no database.tables")
    out: dict[str, frozenset[str]] = {}
    for name, spec in tables.items():
        cols = spec.get("columns") if isinstance(spec, Mapping) else None
        if not isinstance(cols, list) or not cols:
            raise CatalogError(f"database.tables.{name} has no columns list")
        out[str(name)] = frozenset(str(c) for c in cols)
    return out


def role_access_from_mapping(raw: Mapping[str, Any], role: str) -> RoleAccess:
    """Allowed columns per table for ``role``. Fails closed on any unknown table or column."""
    db = _database(raw)
    full = all_table_columns(raw)
    access = db.get("access")
    if not isinstance(access, Mapping) or role not in access:
        raise CatalogError(f"roles file has no database.access.{role}")
    spec = access[role]
    grants = spec.get("grants") if isinstance(spec, Mapping) else None
    if not isinstance(grants, list):
        raise CatalogError(f"database.access.{role}.grants must be a list")
    forbidden_tables = {str(t) for t in spec.get("forbidden_tables") or []}
    hidden = {str(c) for c in spec.get("forbidden_columns") or []} | {str(c) for c in db.get("never_visible") or []}
    allowed: dict[str, frozenset[str]] = {}
    for g in grants:
        if not isinstance(g, Mapping) or "table" not in g or not isinstance(g.get("columns"), list):
            raise CatalogError(f"database.access.{role}: grant needs 'table' and a 'columns' list, got {g!r}")
        table = str(g["table"])
        if table not in full:
            raise CatalogError(f"database.access.{role}: grant on unknown table {table!r}")
        cols = {str(c) for c in g["columns"]}
        unknown = sorted(cols - full[table])
        if unknown:
            raise CatalogError(f"database.access.{role}: unknown columns {table}.{unknown}")
        if table in forbidden_tables:
            continue  # a forbidden entry always wins over a grant (roles.yaml model)
        keep = frozenset(c for c in cols if f"{table}.{c}" not in hidden)
        if keep:
            allowed[table] = allowed.get(table, frozenset()) | keep
    return RoleAccess(role, allowed)


def load_roles(path: Path = DEFAULT_ROLES_PATH) -> Mapping[str, Any]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, Mapping):
        raise CatalogError(f"{path} is not a mapping")
    return raw


def build_catalog(access: RoleAccess, rows: Sequence[SchemaRow]) -> Catalog:
    """Intersect the DB view (``rows``) with the roles.yaml allow-list. Column order follows ``rows``."""
    cols: dict[str, list[ColumnInfo]] = {}
    comments: dict[str, str | None] = {}
    seen: set[str] = set()
    for r in rows:
        if r.column in access.allowed.get(r.table, frozenset()):
            key = f"{r.table}.{r.column}"
            if key in seen:
                raise CatalogError(f"duplicate column {key} in schema rows")
            seen.add(key)
            cols.setdefault(r.table, []).append(ColumnInfo(r.column, r.data_type, r.column_comment))
            comments.setdefault(r.table, r.table_comment)
    tables = {t: TableInfo(t, tuple(c), comments.get(t)) for t, c in cols.items()}
    allowed_keys = {f"{t}.{c}" for t, cs in access.allowed.items() for c in cs}
    return Catalog(access.role, tables, frozenset(allowed_keys - seen))


_SCHEMA_SQL = """
SELECT c.table_name, c.column_name, c.data_type,
       obj_description(cls.oid, 'pg_class'), col_description(cls.oid, a.attnum)
FROM information_schema.columns c
JOIN pg_namespace n ON n.nspname = c.table_schema
JOIN pg_class cls ON cls.relnamespace = n.oid AND cls.relname = c.table_name
JOIN pg_attribute a ON a.attrelid = cls.oid AND a.attname = c.column_name
WHERE c.table_schema = %s
ORDER BY c.table_name, c.ordinal_position
"""


def fetch_schema_rows(conn: psycopg.Connection[Any]) -> list[SchemaRow]:
    """Columns the CURRENT login may read in schema ``public`` (information_schema honours grants)."""
    rows = conn.execute(_SCHEMA_SQL, (SCHEMA,)).fetchall()
    return [SchemaRow(str(r[0]), str(r[1]), str(r[2]), r[3], r[4]) for r in rows]


def load_catalog(conn: psycopg.Connection[Any], role: str, login_role: str, raw: Mapping[str, Any]) -> Catalog:
    """Catalog of ``role`` read on ``conn``, which must be logged in as the role's own login."""
    row = conn.execute("SELECT current_user").fetchone()
    user = str(row[0]) if row else ""
    if user != login_role:
        raise CatalogError(f"catalog for {role} must be read as {login_role}, connection is {user!r}")
    return build_catalog(role_access_from_mapping(raw, role), fetch_schema_rows(conn))
