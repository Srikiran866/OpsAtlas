"""On-disk embedding cache (T-017).

SQLite file (default ``build/embed_cache/embeddings.sqlite3``), one row per vector, keyed by
sha256(namespace, final input text). The namespace is the model key plus the runtime version,
and the text is the prefixed text the model actually sees, so a query and a passage with the
same words get different entries when the model uses a query instruction, and a runtime upgrade
never serves stale vectors. Vectors are stored as little-endian float32 (pgvector's precision),
and fresh results are rounded the same way so hits and misses return identical values.
"""

from __future__ import annotations

import array
import hashlib
import sqlite3
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from opsatlas.embed.base import Embedder, ModelSpec, Vector, check_vectors

DEFAULT_CACHE_PATH = Path("build/embed_cache/embeddings.sqlite3")


def cache_key(namespace: str, text: str) -> str:
    return hashlib.sha256(f"{namespace}\x00{text}".encode()).hexdigest()


def _pack(vec: Sequence[float]) -> bytes:
    a = array.array("f", vec)
    if sys.byteorder != "little":  # pragma: no cover - all supported hosts are little-endian
        a.byteswap()
    return a.tobytes()


def _unpack(blob: bytes) -> Vector:
    a = array.array("f")
    a.frombytes(blob)
    if sys.byteorder != "little":  # pragma: no cover
        a.byteswap()
    return list(a)


class EmbeddingCache:
    """Key -> vector store. Use as a context manager or call ``close``."""

    def __init__(self, path: Path = DEFAULT_CACHE_PATH) -> None:
        if str(path) != ":memory:":
            path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(path))
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS emb (key TEXT PRIMARY KEY, dim INTEGER NOT NULL, vec BLOB NOT NULL)"
        )
        self._db.commit()

    def get_many(self, keys: Sequence[str], dim: int) -> dict[str, Vector]:
        out: dict[str, Vector] = {}
        uniq = list(dict.fromkeys(keys))
        for i in range(0, len(uniq), 500):
            part = uniq[i : i + 500]
            marks = ",".join("?" * len(part))
            for key, d, blob in self._db.execute(f"SELECT key, dim, vec FROM emb WHERE key IN ({marks})", part):
                if d == dim:
                    out[str(key)] = _unpack(bytes(blob))
        return out

    def put_many(self, items: Sequence[tuple[str, Sequence[float]]]) -> None:
        self._db.executemany(
            "INSERT OR REPLACE INTO emb (key, dim, vec) VALUES (?, ?, ?)",
            [(k, len(v), _pack(v)) for k, v in items],
        )
        self._db.commit()

    def __len__(self) -> int:
        row = self._db.execute("SELECT count(*) FROM emb").fetchone()
        return int(row[0])

    def close(self) -> None:
        self._db.close()

    def __enter__(self) -> EmbeddingCache:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


@dataclass
class CacheStats:
    hits: int = 0
    misses: int = 0


@dataclass
class CachedEmbedder:
    """Wraps an Embedder with an EmbeddingCache; only cache misses reach the model."""

    inner: Embedder
    cache: EmbeddingCache
    namespace: str
    read: bool = True  # False: recompute every vector (cold timing) and overwrite the cache
    stats: CacheStats = field(default_factory=CacheStats)

    @property
    def spec(self) -> ModelSpec:
        return self.inner.spec

    def key_for(self, final_text: str) -> str:
        """Cache key of an already-prefixed input text."""
        return cache_key(self.namespace, final_text)

    def embed_passages(self, texts: Sequence[str]) -> list[Vector]:
        final = [self.spec.passage_text(t) for t in texts]
        return self._cached(final, texts, self.inner.embed_passages, "passages")

    def embed_queries(self, texts: Sequence[str]) -> list[Vector]:
        final = [self.spec.query_text(t) for t in texts]
        return self._cached(final, texts, self.inner.embed_queries, "queries")

    def _cached(
        self, final: Sequence[str], raw: Sequence[str], compute: Callable[[Sequence[str]], list[Vector]], where: str
    ) -> list[Vector]:
        dim = self.spec.dim
        keys = [self.key_for(t) for t in final]
        found = self.cache.get_many(keys, dim) if self.read else {}
        missing = [i for i, k in enumerate(keys) if k not in found]
        self.stats.hits += len(keys) - len(missing)
        self.stats.misses += len(missing)
        if missing:
            computed = check_vectors(compute([raw[i] for i in missing]), len(missing), dim, where)
            # Round through float32 so a fresh result equals what later cache hits return.
            fresh = [_unpack(_pack(v)) for v in computed]
            self.cache.put_many([(keys[i], v) for i, v in zip(missing, fresh, strict=True)])
            found.update((keys[i], v) for i, v in zip(missing, fresh, strict=True))
        return [found[k] for k in keys]
