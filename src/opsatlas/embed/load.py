"""Embed every row of docs.chunks with one model and store the vectors (T-017).

``python -m opsatlas.embed.load --model KEY [--cold] [--report PATH]``

Storage choice (ADR 0003): docs.chunks has ONE ``embedding`` column plus ``embedding_model``.
The bake-off reloads it per candidate (one run of this command before each eval run); the
retriever filters on ``embedding_model`` and refuses to start if the visible rows carry another
model, so vectors of two models are never compared. Reloads are cheap because vectors come from
the on-disk cache (``opsatlas.embed.cache``) after the first run.

The update runs in one transaction as the table owner (same login as opsatlas.store.loader), with
the rows locked (``FOR UPDATE``) so a concurrent chunk reload cannot slip in between read and write.
After the commit it runs ``VACUUM (ANALYZE) docs.chunks`` so plans and HNSW state are reproducible.
``--cold`` ignores cached vectors (still refreshes the cache) to measure the real embedding time.
"""

from __future__ import annotations

import argparse
import json
import resource
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import psycopg

from opsatlas.config import DEFAULT_THRESHOLDS_PATH, ConfigError, StoreConfig, load_embed_config, load_store_config
from opsatlas.embed.base import Embedder, EmbedError, ModelSpec, Vector, to_pgvector
from opsatlas.embed.cache import DEFAULT_CACHE_PATH, CachedEmbedder, EmbeddingCache
from opsatlas.embed.registry import MODELS, get_spec
from opsatlas.store.loader import DEFAULT_LOADER_USER, LoaderError, check_embedding_dim, connect_owner
from opsatlas.store.session import DbTarget

DEFAULT_REPORT_DIR = Path("build/embed_reports")


@dataclass(frozen=True)
class StoredChunk:
    chunk_id: str
    doc_id: str
    section: str
    text: str


@dataclass(frozen=True)
class LongChunk:
    chunk_id: str
    doc_id: str
    section: str
    tokens: int
    truncated: bool


@dataclass(frozen=True)
class TokenReport:
    max_tokens: int
    longest: int
    truncated: int
    top: list[LongChunk]


def check_model_dim(spec: ModelSpec, cfg: StoreConfig) -> None:
    if spec.dim != cfg.embedding_dim:
        raise EmbedError(
            f"{spec.key} has dim {spec.dim} but store.embedding_dim is {cfg.embedding_dim}; "
            "change the config and re-create docs.chunks first"
        )


def fetch_chunks(conn: psycopg.Connection[Any]) -> list[StoredChunk]:
    """All chunks in document order, rows locked until the transaction ends."""
    rows = conn.execute(
        "SELECT chunk_id, doc_id, section, text FROM docs.chunks ORDER BY doc_id, seq FOR UPDATE"
    ).fetchall()
    return [StoredChunk(str(r[0]), str(r[1]), str(r[2]), str(r[3])) for r in rows]


def write_embeddings(
    conn: psycopg.Connection[Any], model_key: str, chunk_ids: Sequence[str], vectors: Sequence[Vector]
) -> int:
    """Set embedding + embedding_model for every chunk id; returns rows updated. Caller commits."""
    if len(chunk_ids) != len(vectors):
        raise EmbedError(f"{len(chunk_ids)} chunk ids but {len(vectors)} vectors")
    with conn.cursor() as cur:
        cur.executemany(
            "UPDATE docs.chunks SET embedding = %s::vector, embedding_model = %s WHERE chunk_id = %s",
            [(to_pgvector(v), model_key, cid) for cid, v in zip(chunk_ids, vectors, strict=True)],
        )
    row = conn.execute("SELECT count(*) FROM docs.chunks WHERE embedding_model = %s", (model_key,)).fetchone()
    updated = int(row[0]) if row else 0
    if updated != len(chunk_ids):
        raise EmbedError(f"expected {len(chunk_ids)} rows with {model_key}, found {updated}")
    return updated


def vacuum_analyze(conn: psycopg.Connection[Any]) -> None:
    """``VACUUM (ANALYZE) docs.chunks`` after a committed reload (T-017 review F4).

    A reload rewrites every row (841 dead tuples and dead HNSW entries until autovacuum), so
    planner statistics and graph state would otherwise depend on autovacuum timing. VACUUM cannot
    run inside a transaction block, so this switches the connection to autocommit.
    """
    if conn.info.transaction_status != psycopg.pq.TransactionStatus.IDLE:
        raise EmbedError("vacuum_analyze needs a committed connection (no open transaction)")
    conn.autocommit = True
    conn.execute("VACUUM (ANALYZE) docs.chunks")


def token_report(
    chunks: Sequence[StoredChunk], count: Callable[[str], int], max_tokens: int, top: int = 5
) -> TokenReport:
    """Tokenizer length of every chunk vs the model's max input; the ``top`` longest listed."""
    measured = sorted(
        (LongChunk(c.chunk_id, c.doc_id, c.section, n, n > max_tokens) for c in chunks for n in [count(c.text)]),
        key=lambda x: (-x.tokens, x.chunk_id),
    )
    return TokenReport(
        max_tokens=max_tokens,
        longest=measured[0].tokens if measured else 0,
        truncated=sum(x.truncated for x in measured),
        top=measured[:top],
    )


def embed_chunks(embedder: Embedder, chunks: Sequence[StoredChunk]) -> tuple[list[Vector], float]:
    """Passage vectors for every chunk and the wall seconds it took."""
    t0 = time.perf_counter()
    vectors = embedder.embed_passages([c.text for c in chunks])
    return vectors, time.perf_counter() - t0


def peak_rss_mb() -> float:
    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0  # Linux: KiB


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    ap.add_argument("--model", required=True, choices=sorted(MODELS))
    ap.add_argument("--cold", action="store_true", help="ignore cached vectors (measure real embedding time)")
    ap.add_argument("--thresholds", type=Path, default=DEFAULT_THRESHOLDS_PATH)
    ap.add_argument("--cache", type=Path, default=DEFAULT_CACHE_PATH)
    ap.add_argument("--report", type=Path, default=None, help="JSON report (default build/embed_reports/KEY.json)")
    ap.add_argument("--user", default=None, help=f"owner login (default: $PGUSER or {DEFAULT_LOADER_USER})")
    args = ap.parse_args(argv)
    try:
        from opsatlas.embed.fastembed_impl import FastEmbedder, runtime_version

        spec = get_spec(args.model)
        cfg = load_store_config(args.thresholds)
        check_model_dim(spec, cfg)
        t0 = time.perf_counter()
        model = FastEmbedder(spec, batch_size=load_embed_config(args.thresholds).batch_size)
        load_s = time.perf_counter() - t0
        target = DbTarget.from_env()
        with (
            connect_owner(target, args.user or target.env_user or DEFAULT_LOADER_USER) as conn,
            EmbeddingCache(args.cache) as cache,
        ):
            check_embedding_dim(conn, cfg)
            chunks = fetch_chunks(conn)
            cached = CachedEmbedder(model, cache, f"{spec.key}@{runtime_version()}", read=not args.cold)
            vectors, embed_s = embed_chunks(cached, chunks)
            updated = write_embeddings(conn, spec.key, [c.chunk_id for c in chunks], vectors)
            conn.commit()
            t1 = time.perf_counter()
            vacuum_analyze(conn)
            vacuum_s = time.perf_counter() - t1
        tokens = token_report(chunks, model.token_count, spec.max_tokens)
    except (ConfigError, LoaderError, EmbedError, psycopg.Error) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    report = {
        "model": asdict(spec),
        "runtime": runtime_version(),
        "revision": model.revision(),
        "model_size_bytes": model.size_on_disk(),
        "chunks": len(chunks),
        "updated": updated,
        "cold": args.cold,
        "cache_hits": cached.stats.hits,
        "cache_misses": cached.stats.misses,
        "model_load_s": round(load_s, 3),
        "embed_s": round(embed_s, 3),
        "vacuum_analyze_s": round(vacuum_s, 3),
        "peak_rss_mb": round(peak_rss_mb(), 1),
        "tokens": asdict(tokens),
    }
    out = args.report or DEFAULT_REPORT_DIR / f"{spec.key}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k not in ("model", "tokens")}))
    print(f"tokens: longest {tokens.longest} of max {tokens.max_tokens}, truncated chunks {tokens.truncated}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
