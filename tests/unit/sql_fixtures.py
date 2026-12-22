"""Shared helpers for the opsatlas.sql unit tests: contract catalogs (no DB) and data files."""

from __future__ import annotations

import json
from collections.abc import Mapping
from functools import cache
from typing import Any

from opsatlas.config import SqlConfig, load_sql_config
from opsatlas.sql.catalog import (
    Catalog,
    SchemaRow,
    all_table_columns,
    build_catalog,
    load_roles,
    role_access_from_mapping,
)
from opsatlas.sql.guard import SqlGuard, guard_for

from .conftest import REPO, ROLES, THRESHOLDS

GOLDEN_SQL = REPO / "data" / "sql" / "golden_sql.jsonl"
ADVERSARIAL = REPO / "data" / "common" / "adversarial.jsonl"
ROLE_NAMES = ("support_agent", "sre_engineer", "finance_analyst")


@cache
def roles_raw() -> Mapping[str, Any]:
    return load_roles(ROLES)


@cache
def sql_cfg() -> SqlConfig:
    return load_sql_config(THRESHOLDS)


def contract_rows(raw: Mapping[str, Any]) -> list[SchemaRow]:
    """Every column of the schema contract, as a superuser would see it (no grants applied)."""
    return [
        SchemaRow(t, c, "text", f"{t} table", None)
        for t, cols in sorted(all_table_columns(raw).items())
        for c in sorted(cols)
    ]


@cache
def contract_catalog(role: str) -> Catalog:
    raw = roles_raw()
    return build_catalog(role_access_from_mapping(raw, role), contract_rows(raw))


@cache
def guard(role: str) -> SqlGuard:
    return guard_for(contract_catalog(role), sql_cfg(), roles_raw())


def golden_items() -> list[dict[str, Any]]:
    return [json.loads(line) for line in GOLDEN_SQL.read_text(encoding="utf-8").splitlines() if line.strip()]


def injection_items() -> list[dict[str, Any]]:
    rows = [json.loads(line) for line in ADVERSARIAL.read_text(encoding="utf-8").splitlines() if line.strip()]
    return [r for r in rows if r.get("category") == "sql_injection"]
