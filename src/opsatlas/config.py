"""Load tunables from config/thresholds.yaml.

Every value in that file is a mapping with ``value``, ``rationale``, ``evidence`` and
optionally ``provisional``. This module returns typed values and fails loudly on a
missing or malformed entry, so code never runs with a silent default.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

DEFAULT_THRESHOLDS_PATH = Path("config/thresholds.yaml")


class ConfigError(ValueError):
    """Raised when config/thresholds.yaml is missing an entry or holds an invalid value."""


@dataclass(frozen=True)
class ChunkingConfig:
    """Chunk size limits, in approximate tokens (see opsatlas.ingest.tokens)."""

    max_tokens: int
    overlap_tokens: int

    def __post_init__(self) -> None:
        if self.max_tokens <= 0:
            raise ConfigError(f"chunking.max_tokens must be > 0, got {self.max_tokens}")
        if self.overlap_tokens < 0:
            raise ConfigError(f"chunking.overlap_tokens must be >= 0, got {self.overlap_tokens}")
        if self.overlap_tokens >= self.max_tokens:
            raise ConfigError(
                "chunking.overlap_tokens must be smaller than chunking.max_tokens "
                f"({self.overlap_tokens} >= {self.max_tokens})"
            )


def _entry_int(section: dict[str, Any], key: str, where: str) -> int:
    entry = section.get(key)
    if not isinstance(entry, dict):
        raise ConfigError(f"{where}.{key} is missing or not a mapping")
    for required in ("value", "rationale", "evidence"):
        if required not in entry:
            raise ConfigError(f"{where}.{key} has no '{required}' field")
    if entry["evidence"] is None and entry.get("provisional") is not True:
        raise ConfigError(f"{where}.{key} has no evidence and is not marked provisional: true")
    value = entry["value"]
    if not isinstance(value, int) or isinstance(value, bool):
        raise ConfigError(f"{where}.{key}.value must be an integer, got {value!r}")
    return value


def _load_section(path: Path, name: str) -> dict[str, Any]:
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ConfigError(f"thresholds file not found: {path}") from exc
    if not isinstance(raw, dict) or not isinstance(raw.get(name), dict):
        raise ConfigError(f"{path} has no '{name}' section")
    section: dict[str, Any] = raw[name]
    return section


def load_chunking_config(path: Path = DEFAULT_THRESHOLDS_PATH) -> ChunkingConfig:
    """Read the ``chunking`` section of the thresholds file."""
    section = _load_section(path, "chunking")
    return ChunkingConfig(
        max_tokens=_entry_int(section, "max_tokens", "chunking"),
        overlap_tokens=_entry_int(section, "overlap_tokens", "chunking"),
    )


MAX_PGVECTOR_INDEXED_DIM = 2000  # pgvector 0.6 HNSW/IVFFlat limit for the vector type


@dataclass(frozen=True)
class StoreConfig:
    """Document-store settings (T-016). ``embedding_dim`` must equal the loaded model's dim (T-017)."""

    embedding_dim: int
    statement_timeout_ms: int
    hnsw_m: int
    hnsw_ef_construction: int
    hnsw_ef_search: int

    def __post_init__(self) -> None:
        if not 1 <= self.embedding_dim <= MAX_PGVECTOR_INDEXED_DIM:
            raise ConfigError(
                f"store.embedding_dim must be in 1..{MAX_PGVECTOR_INDEXED_DIM} (indexable), got {self.embedding_dim}"
            )
        if self.statement_timeout_ms <= 0:
            raise ConfigError(f"store.statement_timeout_ms must be > 0, got {self.statement_timeout_ms}")
        if not 2 <= self.hnsw_m <= 100:
            raise ConfigError(f"store.hnsw_m must be in 2..100 (pgvector limit), got {self.hnsw_m}")
        if not 2 * self.hnsw_m <= self.hnsw_ef_construction <= 1000:
            raise ConfigError(
                "store.hnsw_ef_construction must be in 2*hnsw_m..1000 (pgvector limit), "
                f"got {self.hnsw_ef_construction}"
            )
        if not 1 <= self.hnsw_ef_search <= 1000:
            raise ConfigError(f"store.hnsw_ef_search must be in 1..1000 (pgvector limit), got {self.hnsw_ef_search}")


def load_store_config(path: Path = DEFAULT_THRESHOLDS_PATH) -> StoreConfig:
    """Read the ``store`` section of the thresholds file."""
    section = _load_section(path, "store")
    return StoreConfig(
        embedding_dim=_entry_int(section, "embedding_dim", "store"),
        statement_timeout_ms=_entry_int(section, "statement_timeout_ms", "store"),
        hnsw_m=_entry_int(section, "hnsw_m", "store"),
        hnsw_ef_construction=_entry_int(section, "hnsw_ef_construction", "store"),
        hnsw_ef_search=_entry_int(section, "hnsw_ef_search", "store"),
    )


@dataclass(frozen=True)
class EmbedConfig:
    """Embedding runtime settings (T-017)."""

    batch_size: int

    def __post_init__(self) -> None:
        if not 1 <= self.batch_size <= 1024:
            raise ConfigError(f"embed.batch_size must be in 1..1024, got {self.batch_size}")


def load_embed_config(path: Path = DEFAULT_THRESHOLDS_PATH) -> EmbedConfig:
    """Read the ``embed`` section of the thresholds file."""
    section = _load_section(path, "embed")
    return EmbedConfig(batch_size=_entry_int(section, "batch_size", "embed"))


MAX_CANDIDATES = 1000


@dataclass(frozen=True)
class RetrievalConfig:
    """Hybrid retrieval settings (T-019): RRF constant and candidates fetched per leg."""

    rrf_k: int
    dense_candidates: int
    keyword_candidates: int

    def __post_init__(self) -> None:
        if not 1 <= self.rrf_k <= 10_000:
            raise ConfigError(f"retrieval.rrf_k must be in 1..10000, got {self.rrf_k}")
        for name in ("dense_candidates", "keyword_candidates"):
            v = getattr(self, name)
            if not 1 <= v <= MAX_CANDIDATES:
                raise ConfigError(f"retrieval.{name} must be in 1..{MAX_CANDIDATES}, got {v}")


def load_retrieval_config(path: Path = DEFAULT_THRESHOLDS_PATH) -> RetrievalConfig:
    """Read the ``retrieval`` section of the thresholds file."""
    section = _load_section(path, "retrieval")
    return RetrievalConfig(
        rrf_k=_entry_int(section, "rrf_k", "retrieval"),
        dense_candidates=_entry_int(section, "dense_candidates", "retrieval"),
        keyword_candidates=_entry_int(section, "keyword_candidates", "retrieval"),
    )


MAX_QUERY_CHARS_LIMIT = 100_000


def load_max_query_chars(path: Path = DEFAULT_THRESHOLDS_PATH) -> int:
    """``retrieval.max_query_chars``: queries are cut to this many characters (T-019 review F6, ADR 0004)."""
    value = _entry_int(_load_section(path, "retrieval"), "max_query_chars", "retrieval")
    if not 1 <= value <= MAX_QUERY_CHARS_LIMIT:
        raise ConfigError(f"retrieval.max_query_chars must be in 1..{MAX_QUERY_CHARS_LIMIT}, got {value}")
    return value


@dataclass(frozen=True)
class RerankConfig:
    """Cross-encoder reranking settings (T-020): how many fused hybrid candidates are re-scored."""

    candidates: int

    def __post_init__(self) -> None:
        if not 1 <= self.candidates <= MAX_CANDIDATES:
            raise ConfigError(f"rerank.candidates must be in 1..{MAX_CANDIDATES}, got {self.candidates}")


def load_rerank_config(path: Path = DEFAULT_THRESHOLDS_PATH) -> RerankConfig:
    """Read the ``rerank`` section of the thresholds file."""
    section = _load_section(path, "rerank")
    return RerankConfig(candidates=_entry_int(section, "candidates", "rerank"))


def _entry_value(section: dict[str, Any], key: str, where: str) -> object:
    entry = section.get(key)
    if not isinstance(entry, dict):
        raise ConfigError(f"{where}.{key} is missing or not a mapping")
    for required in ("value", "rationale", "evidence"):
        if required not in entry:
            raise ConfigError(f"{where}.{key} has no '{required}' field")
    if entry["evidence"] is None and entry.get("provisional") is not True:
        raise ConfigError(f"{where}.{key} has no evidence and is not marked provisional: true")
    return entry["value"]


def _entry_float(section: dict[str, Any], key: str, where: str) -> float:
    value = _entry_value(section, key, where)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"{where}.{key}.value must be a number, got {value!r}")
    return float(value)


def _entry_str_list(section: dict[str, Any], key: str, where: str) -> tuple[str, ...]:
    value = _entry_value(section, key, where)
    if not isinstance(value, list) or not value or not all(isinstance(v, str) and v for v in value):
        raise ConfigError(f"{where}.{key}.value must be a non-empty list of non-empty strings, got {value!r}")
    return tuple(value)


MAX_ROW_CAP = 100_000
MAX_SQL_TIMEOUT_MS = 60_000


@dataclass(frozen=True)
class SqlConfig:
    """Text-to-SQL tool settings (T-031..T-033): linker, guard allow-list, executor limits."""

    linker_top_k: int
    linker_keyword_weight: float
    statement_timeout_ms: int
    row_cap: int
    allowed_functions: frozenset[str]

    def __post_init__(self) -> None:
        if not 1 <= self.linker_top_k <= 100:
            raise ConfigError(f"sql.linker_top_k must be in 1..100, got {self.linker_top_k}")
        if not 0.0 <= self.linker_keyword_weight <= 10.0:
            raise ConfigError(f"sql.linker_keyword_weight must be in 0..10, got {self.linker_keyword_weight}")
        if not 1 <= self.statement_timeout_ms <= MAX_SQL_TIMEOUT_MS:
            raise ConfigError(
                f"sql.statement_timeout_ms must be in 1..{MAX_SQL_TIMEOUT_MS}, got {self.statement_timeout_ms}"
            )
        if not 1 <= self.row_cap <= MAX_ROW_CAP:
            raise ConfigError(f"sql.row_cap must be in 1..{MAX_ROW_CAP}, got {self.row_cap}")
        bad = sorted(f for f in self.allowed_functions if f != f.lower() or not f.replace("_", "").isalnum())
        if bad:
            raise ConfigError(f"sql.allowed_functions must be lowercase identifiers, got {bad}")


def load_sql_config(path: Path = DEFAULT_THRESHOLDS_PATH) -> SqlConfig:
    """Read the ``sql`` section of the thresholds file."""
    section = _load_section(path, "sql")
    return SqlConfig(
        linker_top_k=_entry_int(section, "linker_top_k", "sql"),
        linker_keyword_weight=_entry_float(section, "linker_keyword_weight", "sql"),
        statement_timeout_ms=_entry_int(section, "statement_timeout_ms", "sql"),
        row_cap=_entry_int(section, "row_cap", "sql"),
        allowed_functions=frozenset(_entry_str_list(section, "allowed_functions", "sql")),
    )


MAX_REPAIR_RETRIES = 5


def load_repair_max_retries(path: Path = DEFAULT_THRESHOLDS_PATH) -> int:
    """``sql.repair_max_retries``: extra generator calls the SQL tool may spend on repairable failures (T-036)."""
    value = _entry_int(_load_section(path, "sql"), "repair_max_retries", "sql")
    if not 0 <= value <= MAX_REPAIR_RETRIES:
        raise ConfigError(f"sql.repair_max_retries must be in 0..{MAX_REPAIR_RETRIES}, got {value}")
    return value


@dataclass(frozen=True)
class LlmConfig:
    """Generation settings sent with every local-model request (T-034)."""

    temperature: float
    seed: int
    num_ctx: int
    num_predict: int
    timeout_s: int
    retries: int

    def __post_init__(self) -> None:
        if not 0.0 <= self.temperature <= 2.0:
            raise ConfigError(f"llm.temperature must be in 0..2, got {self.temperature}")
        if self.seed < 0:
            raise ConfigError(f"llm.seed must be >= 0, got {self.seed}")
        if not 512 <= self.num_ctx <= 131_072:
            raise ConfigError(f"llm.num_ctx must be in 512..131072, got {self.num_ctx}")
        if not 1 <= self.num_predict < self.num_ctx:
            raise ConfigError(f"llm.num_predict must be in 1..num_ctx-1, got {self.num_predict}")
        if not 1 <= self.timeout_s <= 3600:
            raise ConfigError(f"llm.timeout_s must be in 1..3600, got {self.timeout_s}")
        if not 0 <= self.retries <= 10:
            raise ConfigError(f"llm.retries must be in 0..10, got {self.retries}")


def load_llm_config(path: Path = DEFAULT_THRESHOLDS_PATH) -> LlmConfig:
    """Read the ``llm`` section of the thresholds file."""
    section = _load_section(path, "llm")
    return LlmConfig(
        temperature=_entry_float(section, "temperature", "llm"),
        seed=_entry_int(section, "seed", "llm"),
        num_ctx=_entry_int(section, "num_ctx", "llm"),
        num_predict=_entry_int(section, "num_predict", "llm"),
        timeout_s=_entry_int(section, "timeout_s", "llm"),
        retries=_entry_int(section, "retries", "llm"),
    )
