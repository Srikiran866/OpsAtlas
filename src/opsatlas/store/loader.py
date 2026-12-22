"""Load ``build/ingest/chunks.jsonl`` into ``docs.chunks`` idempotently (T-016).

``python -m opsatlas.store.loader [--init-schema] [--chunks PATH]``

- ``--init-schema`` applies ``schema.sql`` and ``rls.sql`` (both idempotent) with the
  embedding dim and HNSW parameters from config/thresholds.yaml.
- The load runs in one transaction and makes the table mirror the file exactly:
  new chunks are inserted, changed chunks updated (their embedding reset to NULL because
  the text it was computed from changed), unchanged chunks left alone (embedding kept),
  and chunks no longer in the file deleted. A second run with the same file changes 0 rows.

The loader connects as the table owner (a superuser in local dev and Docker init), never as
a persona login. Connection settings come from libpq environment variables
(PGHOST, PGPORT, PGUSER, PGPASSWORD/PGPASSFILE) and ``OPSATLAS_DB``.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import psycopg

from opsatlas.config import DEFAULT_THRESHOLDS_PATH, ConfigError, StoreConfig, load_store_config
from opsatlas.store.session import DbTarget

STORE_DIR = Path(__file__).resolve().parent
SCHEMA_SQL = STORE_DIR / "schema.sql"
RLS_SQL = STORE_DIR / "rls.sql"
DEFAULT_CHUNKS = Path("build/ingest/chunks.jsonl")
DEFAULT_LOADER_USER = "postgres"

_STR_FIELDS = ("chunk_id", "doc_id", "section", "doc_type", "sensitivity", "owner_team", "version", "text")
_REQUIRED = frozenset((*_STR_FIELDS, "allowed_roles", "updated_at", "tokens"))
_SQL_VARS = ("embedding_dim", "hnsw_m", "hnsw_ef_construction")


class LoaderError(RuntimeError):
    """Raised for a malformed chunks file or a database that does not match the config."""


@dataclass(frozen=True)
class ChunkRow:
    chunk_id: str
    doc_id: str
    seq: int
    section: str
    doc_type: str
    sensitivity: str
    owner_team: str
    allowed_roles: tuple[str, ...]
    version: str
    updated_at: date
    text: str
    tokens: int

    @property
    def content_sha256(self) -> str:
        """Hash of every stored field, so any change is detected on reload."""
        payload = json.dumps(
            [
                self.chunk_id,
                self.doc_id,
                self.seq,
                self.section,
                self.doc_type,
                self.sensitivity,
                self.owner_team,
                list(self.allowed_roles),
                self.version,
                self.updated_at.isoformat(),
                self.text,
                self.tokens,
            ],
            ensure_ascii=False,
            separators=(",", ":"),
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class LoadResult:
    inserted: int
    updated: int
    unchanged: int
    deleted: int

    @property
    def total(self) -> int:
        return self.inserted + self.updated + self.unchanged


def _parse_record(obj: object, seq: int, where: str) -> ChunkRow:
    if not isinstance(obj, dict):
        raise LoaderError(f"{where}: not a JSON object")
    missing = sorted(_REQUIRED - obj.keys())
    if missing:
        raise LoaderError(f"{where}: missing field(s) {missing}")
    for key in _STR_FIELDS:
        if not isinstance(obj[key], str):
            raise LoaderError(f"{where}: '{key}' must be a string")
    roles = obj["allowed_roles"]
    if not isinstance(roles, list) or not all(isinstance(r, str) for r in roles):
        raise LoaderError(f"{where}: 'allowed_roles' must be a list of strings")
    tokens = obj["tokens"]
    if not isinstance(tokens, int) or isinstance(tokens, bool):
        raise LoaderError(f"{where}: 'tokens' must be an integer")
    updated = obj["updated_at"]
    try:
        updated_at = date.fromisoformat(updated) if isinstance(updated, str) else None
    except ValueError:
        updated_at = None
    if updated_at is None:
        raise LoaderError(f"{where}: 'updated_at' must be an ISO date string")
    return ChunkRow(
        chunk_id=obj["chunk_id"],
        doc_id=obj["doc_id"],
        seq=seq,
        section=obj["section"],
        doc_type=obj["doc_type"],
        sensitivity=obj["sensitivity"],
        owner_team=obj["owner_team"],
        allowed_roles=tuple(sorted(roles)),
        version=obj["version"],
        updated_at=updated_at,
        text=obj["text"],
        tokens=tokens,
    )


def parse_chunks(lines: Iterable[str], source: str = "<chunks>") -> list[ChunkRow]:
    """Parse JSONL chunk lines. ``seq`` is the 0-based position within the document.

    Chunks of one document must be contiguous (the ingest writes them sorted by doc_id, then
    document order); duplicate chunk ids are an error.
    """
    rows: list[ChunkRow] = []
    seen_ids: set[str] = set()
    finished_docs: set[str] = set()
    current_doc: str | None = None
    seq = 0
    for lineno, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        where = f"{source}:{lineno}"
        try:
            obj = json.loads(line)
        except json.JSONDecodeError as exc:
            raise LoaderError(f"{where}: invalid JSON ({exc.msg})") from exc
        doc_id = obj.get("doc_id") if isinstance(obj, dict) else None
        if doc_id != current_doc:
            if current_doc is not None:
                finished_docs.add(current_doc)
            if isinstance(doc_id, str) and doc_id in finished_docs:
                raise LoaderError(f"{where}: chunks of {doc_id} are not contiguous")
            current_doc = doc_id if isinstance(doc_id, str) else None
            seq = 0
        row = _parse_record(obj, seq, where)
        if row.chunk_id in seen_ids:
            raise LoaderError(f"{where}: duplicate chunk_id {row.chunk_id}")
        seen_ids.add(row.chunk_id)
        rows.append(row)
        seq += 1
    return rows


def read_chunks(path: Path) -> list[ChunkRow]:
    """Read and validate a chunks.jsonl file."""
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError as exc:
        raise LoaderError(f"chunks file not found: {path} (run: python -m opsatlas.ingest.run)") from exc
    return parse_chunks(text.splitlines(), str(path))


def render_sql(template: str, cfg: StoreConfig) -> str:
    """Substitute the psql variables (``:embedding_dim`` etc.) with config values."""
    values = {
        "embedding_dim": cfg.embedding_dim,
        "hnsw_m": cfg.hnsw_m,
        "hnsw_ef_construction": cfg.hnsw_ef_construction,
    }
    out = template
    for name in sorted(_SQL_VARS, key=len, reverse=True):
        out = out.replace(f":{name}", str(values[name]))
    return out


def init_schema(conn: psycopg.Connection[Any], cfg: StoreConfig) -> None:
    """Apply schema.sql and rls.sql (idempotent). rls.sql manages its own transaction."""
    conn.execute(render_sql(SCHEMA_SQL.read_text(encoding="utf-8"), cfg).encode())
    conn.commit()
    conn.execute(RLS_SQL.read_text(encoding="utf-8").encode())
    conn.commit()


def check_embedding_dim(conn: psycopg.Connection[Any], cfg: StoreConfig) -> None:
    """Fail if docs.chunks.embedding has a different dimension than the config."""
    row = conn.execute(
        "SELECT a.atttypmod FROM pg_attribute a "
        "WHERE a.attrelid = 'docs.chunks'::regclass AND a.attname = 'embedding' AND NOT a.attisdropped"
    ).fetchone()
    if row is None:
        raise LoaderError("docs.chunks has no embedding column")
    if int(row[0]) != cfg.embedding_dim:
        raise LoaderError(
            f"docs.chunks.embedding is vector({row[0]}) but store.embedding_dim is {cfg.embedding_dim}; "
            "re-create the table after changing the dim"
        )


_UPSERT = """
INSERT INTO docs.chunks AS c (chunk_id, doc_id, seq, section, doc_type, sensitivity, owner_team,
                              allowed_roles, version, updated_at, text, tokens, content_sha256)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
ON CONFLICT (chunk_id) DO UPDATE SET
  doc_id = EXCLUDED.doc_id, seq = EXCLUDED.seq, section = EXCLUDED.section,
  doc_type = EXCLUDED.doc_type, sensitivity = EXCLUDED.sensitivity,
  owner_team = EXCLUDED.owner_team, allowed_roles = EXCLUDED.allowed_roles,
  version = EXCLUDED.version, updated_at = EXCLUDED.updated_at, text = EXCLUDED.text,
  tokens = EXCLUDED.tokens, content_sha256 = EXCLUDED.content_sha256,
  embedding = NULL, embedding_model = NULL, loaded_at = now()
WHERE c.content_sha256 IS DISTINCT FROM EXCLUDED.content_sha256
RETURNING (xmax = 0) AS inserted
"""


def load_rows(conn: psycopg.Connection[Any], rows: Sequence[ChunkRow]) -> LoadResult:
    """Make docs.chunks equal ``rows`` in one transaction (commit on success, rollback on error)."""
    inserted = updated = 0
    try:
        with conn.cursor() as cur:
            # (doc_id, seq) is UNIQUE DEFERRABLE INITIALLY DEFERRED, so chunks that move within
            # a document are checked at commit, not per upsert.
            cur.execute("DELETE FROM docs.chunks WHERE chunk_id <> ALL(%s)", ([r.chunk_id for r in rows],))
            deleted = cur.rowcount
            for r in rows:
                cur.execute(
                    _UPSERT,
                    (
                        r.chunk_id,
                        r.doc_id,
                        r.seq,
                        r.section,
                        r.doc_type,
                        r.sensitivity,
                        r.owner_team,
                        list(r.allowed_roles),
                        r.version,
                        r.updated_at,
                        r.text,
                        r.tokens,
                        r.content_sha256,
                    ),
                )
                result = cur.fetchone()
                if result is None:
                    continue
                if result[0]:
                    inserted += 1
                else:
                    updated += 1
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return LoadResult(inserted, updated, len(rows) - inserted - updated, deleted)


def connect_owner(target: DbTarget, user: str) -> psycopg.Connection[Any]:
    """Connection for schema and load work (table owner)."""
    return psycopg.connect(host=target.host, port=target.port, dbname=target.dbname, user=user)


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    ap.add_argument("--chunks", type=Path, default=DEFAULT_CHUNKS)
    ap.add_argument("--thresholds", type=Path, default=DEFAULT_THRESHOLDS_PATH)
    ap.add_argument("--init-schema", action="store_true", help="apply schema.sql and rls.sql first")
    ap.add_argument("--user", default=None, help=f"owner login (default: $PGUSER or {DEFAULT_LOADER_USER})")
    args = ap.parse_args(argv)
    try:
        cfg = load_store_config(args.thresholds)
        rows = read_chunks(args.chunks)
        target = DbTarget.from_env()
        user = args.user or target.env_user or DEFAULT_LOADER_USER
        with connect_owner(target, user) as conn:
            if args.init_schema:
                init_schema(conn, cfg)
            check_embedding_dim(conn, cfg)
            result = load_rows(conn, rows)
    except (ConfigError, LoaderError, psycopg.Error) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(
        f"{result.total} chunks in {args.chunks}: inserted {result.inserted}, updated {result.updated}, "
        f"unchanged {result.unchanged}, deleted {result.deleted}"
    )
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
