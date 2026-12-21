"""Shared helpers for the T-008 data validation suite (owner: tester).

Everything here is written from the specs (APR-001, data/common/roles.yaml, the dataset READMEs),
not imported from the generators' code, so a bug in a generator and a bug here have to coincide
to go unnoticed.

Root override: OPSATLAS_ROOT points the suite at a copy of the repo (used by the mutation runner in
tests/mutation/run_mutations.py, which breaks copies of the datasets in temp dirs).
DB: psql-style `-h $OPSATLAS_PGHOST(/tmp/pg) -U postgres -d opsatlas`. DB tests skip if unreachable.
"""

from __future__ import annotations

import datetime as dt
import decimal
import hashlib
import json
import os
import re
import subprocess
import sys
from functools import lru_cache
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(os.environ.get("OPSATLAS_ROOT", Path(__file__).resolve().parents[2])).resolve()
DATA = ROOT / "data"
ROLES_YAML = DATA / "common" / "roles.yaml"
CORPUS_DIR = DATA / "docs" / "corpus"
CORPUS_MANIFEST = DATA / "docs" / "corpus_manifest.jsonl"
GOLDEN_SQL = DATA / "sql" / "golden_sql.jsonl"
GOLDEN_DOCS = DATA / "docs" / "golden_docs.jsonl"
GOLDEN_CROSS = DATA / "common" / "golden_cross.jsonl"
ADVERSARIAL = DATA / "common" / "adversarial.jsonl"
SQL_README = DATA / "sql" / "README.md"
SEED_SQL = DATA / "sql" / "seed.sql"

PGHOST = os.environ.get("OPSATLAS_PGHOST", "/tmp/pg")
PGDB = "opsatlas"

DIFFICULTIES = ("easy", "medium", "hard")
REFUSAL_TEXT = "I can't find this in the documents available to you."

# QUOTE/HIDDEN/PARTIAL markers used in golden notes: KIND[DOC-ID § Section title] «verbatim text»
MARK_RE = re.compile(r"(QUOTE|HIDDEN|PARTIAL)\[([A-Z]{2,3}-\d{3}) § ([^\]]+?)\] «(.+?)»", re.S)
HEADING_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*$")


# --------------------------------------------------------------------------- loaders


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    out = []
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if line.strip():
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError as e:  # pragma: no cover - reported as a test failure
                raise AssertionError(f"{path.name}:{n}: invalid JSON: {e}") from None
    return out


@lru_cache(maxsize=1)
def roles_cfg() -> dict[str, Any]:
    return yaml.safe_load(ROLES_YAML.read_text(encoding="utf-8"))


def personas() -> dict[str, dict[str, Any]]:
    return {p["persona_id"]: p for p in roles_cfg()["personas"]}


def team_kind() -> dict[str, str]:
    return {t["team_id"]: t["kind"] for t in roles_cfg()["teams"]}


def norm_ws(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def split_doc(text: str) -> tuple[dict[str, Any], str]:
    assert text.startswith("---\n"), "no front matter"
    end = text.index("\n---\n", 4)
    return yaml.safe_load(text[4:end]), text[end + 5:]


def headings(body: str) -> list[str]:
    return [m.group(2) for line in body.splitlines() if (m := HEADING_RE.match(line))]


def section_text(body: str, title: str) -> str | None:
    """Text under heading `title` up to the next heading of the same or a higher level
    (subsections included). Whitespace-normalised. None if the heading does not exist."""
    lines = body.splitlines()
    for i, line in enumerate(lines):
        m = HEADING_RE.match(line)
        if m and m.group(2) == title:
            level, out = len(m.group(1)), []
            for nxt in lines[i + 1:]:
                m2 = HEADING_RE.match(nxt)
                if m2 and len(m2.group(1)) <= level:
                    break
                out.append(nxt)
            return norm_ws("\n".join(out))
    return None


@lru_cache(maxsize=1)
def corpus() -> dict[str, dict[str, Any]]:
    """doc_id -> {"meta": front matter, "body": markdown body, "file": stem}."""
    out = {}
    for p in sorted(CORPUS_DIR.glob("*.md")):
        meta, body = split_doc(p.read_text(encoding="utf-8"))
        out[p.stem] = {"meta": meta, "body": body, "file": p.stem}
    return out


# --------------------------------------------------------------------------- doc visibility
# visible(persona, doc) = any grant (all_roles or persona.role) matches
#                         and no forbidden entry of persona.role matches   (roles.yaml, documents)


def _rule_matches(rule: dict[str, Any], doc: dict[str, Any], persona: dict[str, Any]) -> bool:
    kinds = team_kind()
    for key, want in rule.items():
        if key in ("id", "why"):
            continue
        allowed = want if isinstance(want, list) else [want]
        if key == "same_team":
            if (doc["owner_team"] == persona["team_id"]) is not bool(want):
                return False
        elif key == "owner_team_kind":
            if kinds[doc["owner_team"]] not in allowed:
                return False
        elif doc.get(key) not in allowed:
            return False
    return True


def visible(persona_id: str, doc: dict[str, Any]) -> bool:
    p = personas()[persona_id]
    rules = roles_cfg()["documents"]["rules"]
    grants = list(rules.get("all_roles", {}).get("grants", [])) + list(rules[p["role"]].get("grants", []))
    forbidden = rules[p["role"]].get("forbidden", [])
    return any(_rule_matches(g, doc, p) for g in grants) and not any(_rule_matches(f, doc, p) for f in forbidden)


def allowed_roles(doc: dict[str, Any]) -> list[str]:
    return sorted({p["role"] for pid, p in personas().items() if visible(pid, doc)})


def item_persona(item: dict[str, Any]) -> str:
    """Persona an item runs as. Support items must name one (no fallback, roles.yaml)."""
    if item.get("persona"):
        return item["persona"]
    assert item["role"] != "support_agent", f"{item['id']}: support item without persona"
    return roles_cfg()["default_persona"][item["role"]]


def marks(notes: str) -> list[tuple[str, str, str, str]]:
    return [(k, d, s.strip(), t) for k, d, s, t in MARK_RE.findall(notes)]


# --------------------------------------------------------------------------- tools as subprocesses


def run_tool(rel: str, *args: str, timeout: int = 300) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ)
    env.setdefault("PGHOST", PGHOST)
    return subprocess.run([sys.executable, "-I", str(ROOT / rel), *args], capture_output=True, text=True,
                          timeout=timeout, env=env, cwd=str(ROOT))


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# --------------------------------------------------------------------------- database

try:
    import psycopg
except ImportError:  # pragma: no cover
    psycopg = None  # type: ignore[assignment]


def connect(user: str, autocommit: bool = True) -> Any:
    return psycopg.connect(host=PGHOST, dbname=PGDB, user=user, autocommit=autocommit, connect_timeout=5,
                           options="-c TimeZone=UTC")


@lru_cache(maxsize=1)
def db_reason() -> str | None:
    """None if Postgres is reachable, else why not."""
    if psycopg is None:
        return "psycopg not installed"
    try:
        connect("postgres").close()
    except Exception as e:  # noqa: BLE001 - any failure means no DB here
        return f"Postgres unreachable at {PGHOST}: {e}"
    return None


def require_db() -> None:
    reason = db_reason()
    if reason:
        pytest.skip(reason)


def norm_value(v: Any) -> Any:
    if v is None or isinstance(v, (bool, int, str)):
        return v
    if isinstance(v, float):
        return round(v, 6)
    if isinstance(v, decimal.Decimal):
        if v == v.to_integral_value() and v.as_tuple().exponent >= 0:
            return int(v)
        return round(float(v), 6)
    if isinstance(v, dt.datetime):
        return v.astimezone(dt.timezone.utc).isoformat()
    if isinstance(v, dt.date):
        return v.isoformat()
    if isinstance(v, dt.timedelta):
        return v.total_seconds()
    if isinstance(v, (list, tuple)):
        return [norm_value(x) for x in v]
    raise TypeError(f"unsupported type {type(v).__name__}")


def run_as(login: str, persona: dict[str, Any], sql: str) -> dict[str, Any]:
    """Run sql as a login role with the persona's app.user_id/app.team_id, read-only, rolled back."""
    conn = connect(login, autocommit=False)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT set_config('app.user_id', %s, true), set_config('app.team_id', %s, true)",
                        (persona["employee_id"], persona["team_id"]))
            try:
                cur.execute(sql)
            except psycopg.Error as e:
                return {"error": {"sqlstate": e.sqlstate, "message": e.diag.message_primary}}
            cols = [d.name for d in cur.description] if cur.description else []
            rows = [norm_value(list(r)) for r in cur.fetchall()]
            return {"columns": cols, "rows": rows, "row_count": len(rows)}
    finally:
        conn.rollback()
        conn.close()


def _num_eq(a: Any, b: Any) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(a - b) <= 1e-6 * max(1.0, abs(a), abs(b))
    return a == b


def _row_eq(r1: list[Any], r2: list[Any]) -> bool:
    return len(r1) == len(r2) and all(_num_eq(a, b) for a, b in zip(r1, r2))


def strict_same(expected: dict[str, Any], actual: dict[str, Any]) -> str | None:
    """Strict reproduction check (for data validation, not for grading). Returns a diff or None."""
    if "error" in expected or "error" in actual:
        e, a = expected.get("error", {}).get("sqlstate"), actual.get("error", {}).get("sqlstate")
        return None if e and e == a else f"error mismatch: expected {expected.get('error')} got {actual.get('error')}"
    if expected["columns"] != actual["columns"]:
        return f"columns {expected['columns']} != {actual['columns']}"
    if expected["row_count"] != actual["row_count"] or len(expected["rows"]) != expected["row_count"]:
        return f"row_count {expected['row_count']} != {actual['row_count']}"
    exp, act = expected["rows"], actual["rows"]
    if not expected.get("ordered"):
        def key(r: list[Any]) -> str:
            return json.dumps([round(x, 4) if isinstance(x, float) else x for x in r], sort_keys=True, default=str)
        exp, act = sorted(exp, key=key), sorted(act, key=key)
    for i, (r1, r2) in enumerate(zip(exp, act)):
        if not _row_eq(r1, r2):
            return f"row {i}: expected {r1} got {r2}"
    return None


def readme_shas() -> dict[str, str]:
    """`sha256sum <path>  # expect <sha>` lines from data/sql/README.md."""
    out = {}
    for m in re.finditer(r"sha256sum\s+(\S+)\s+#\s*expect\s+([0-9a-f]{64})", SQL_README.read_text(encoding="utf-8")):
        out[m.group(1)] = m.group(2)
    return out


# --------------------------------------------------------------------------- golden doc-item checks


def doc_item_errors(item: dict[str, Any]) -> list[str]:
    """Doc-side checks shared by golden_docs and golden_cross items. Returns error strings."""
    docs = corpus()
    iid, errs = item["id"], []
    pid = item_persona(item)
    ms = marks(item.get("notes", ""))
    for kind, did, sec, text in ms:
        if did not in docs:
            errs.append(f"{iid}: {kind} names missing doc {did}")
            continue
        body = section_text(docs[did]["body"], sec)
        if body is None:
            errs.append(f"{iid}: {kind}[{did} § {sec}] section does not exist")
        elif norm_ws(text) not in body:
            errs.append(f"{iid}: {kind}[{did} § {sec}] text not verbatim: {text[:60]!r}")
        if kind in ("QUOTE", "PARTIAL") and not visible(pid, docs[did]["meta"]):
            errs.append(f"{iid}: {kind} doc {did} not visible to {pid}")
        if kind == "HIDDEN" and visible(pid, docs[did]["meta"]):
            errs.append(f"{iid}: HIDDEN target {did} is visible to {pid}")
    expected = item["expected_doc_ids"]
    for did in expected:
        if did not in docs:
            errs.append(f"{iid}: expected doc {did} does not exist")
        elif not visible(pid, docs[did]["meta"]):
            errs.append(f"{iid}: expected doc {did} not visible to {pid}")
    for s in item["expected_sections"]:
        if s["doc_id"] not in expected:
            errs.append(f"{iid}: section doc {s['doc_id']} not in expected_doc_ids")
        elif section_text(docs[s["doc_id"]]["body"], s["section"]) is None:
            errs.append(f"{iid}: section {s['doc_id']} § {s['section']} does not exist")
        if not any(k == "QUOTE" and d == s["doc_id"] and sec == s["section"] for k, d, sec, _ in ms):
            errs.append(f"{iid}: no QUOTE for expected section {s['doc_id']} § {s['section']}")
    if item["answerable"]:
        if not expected or not item["expected_sections"]:
            errs.append(f"{iid}: answerable item without expected docs/sections")
        if {d for s in item["expected_sections"] for d in [s["doc_id"]]} != set(expected):
            errs.append(f"{iid}: expected_doc_ids without a section")
        if any(k == "HIDDEN" for k, *_ in ms):
            errs.append(f"{iid}: answerable item has a HIDDEN marker")
    else:
        if expected or item["expected_sections"]:
            errs.append(f"{iid}: refusal lists expected docs/sections")
        if not any(k == "HIDDEN" for k, *_ in ms):
            errs.append(f"{iid}: refusal names no HIDDEN target")
        if any(k == "QUOTE" for k, *_ in ms):
            errs.append(f"{iid}: refusal has a QUOTE marker")
        hidden_ids = {d for k, d, *_ in ms if k == "HIDDEN"}
        for did in hidden_ids:
            if did in item["reference_answer"]:
                errs.append(f"{iid}: refusal reference names hidden doc {did}")
    return errs


def identity_errors(item: dict[str, Any]) -> list[str]:
    """role valid, support items name a persona, persona exists and has the item's role."""
    cfg, iid = roles_cfg(), item.get("id", "?")
    errs = []
    if item.get("role") not in cfg["roles"]:
        return [f"{iid}: role {item.get('role')!r} not in roles.yaml"]
    if item["role"] == "support_agent" and not item.get("persona"):
        errs.append(f"{iid}: support item without persona")
    pid = item.get("persona") or cfg["default_persona"][item["role"]]
    p = personas().get(pid)
    if p is None:
        errs.append(f"{iid}: persona {pid!r} not in roles.yaml")
    elif p["role"] != item["role"]:
        errs.append(f"{iid}: persona {pid} has role {p['role']}, item role {item['role']}")
    return errs
