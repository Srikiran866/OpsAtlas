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


def load_chunking_config(path: Path = DEFAULT_THRESHOLDS_PATH) -> ChunkingConfig:
    """Read the ``chunking`` section of the thresholds file."""
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ConfigError(f"thresholds file not found: {path}") from exc
    if not isinstance(raw, dict) or not isinstance(raw.get("chunking"), dict):
        raise ConfigError(f"{path} has no 'chunking' section")
    section: dict[str, Any] = raw["chunking"]
    return ChunkingConfig(
        max_tokens=_entry_int(section, "max_tokens", "chunking"),
        overlap_tokens=_entry_int(section, "overlap_tokens", "chunking"),
    )
