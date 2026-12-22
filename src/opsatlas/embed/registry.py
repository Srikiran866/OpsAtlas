"""Pinned embedding models for the T-017 bake-off.

Prefix conventions come from each model card:
- BAAI bge-small-en(-v1.5): queries for short-query -> passage retrieval take the instruction
  "Represent this sentence for searching relevant passages: "; passages take none. (v1.5 card:
  "not so necessary"; v1 card: needed.)
- sentence-transformers/all-MiniLM-L6-v2: symmetric, no prefix on either side.
- Snowflake arctic-embed-s: queries take the same instruction string; passages none.
Max input lengths are the fastembed tokenizer truncation (``max_length``), measured 2026-12-22.
Sources are the Hugging Face repos fastembed 0.10.0 downloads from (bge-small-en-v1.5 is
Qdrant's quantised ONNX export, the others are full-precision ONNX).
"""

from __future__ import annotations

from types import MappingProxyType
from typing import Final

from opsatlas.embed.base import EmbedError, ModelSpec

BGE_QUERY_INSTRUCTION: Final = "Represent this sentence for searching relevant passages: "

_SPECS = (
    ModelSpec(
        key="bge-small-en-v1.5",
        name="BAAI/bge-small-en-v1.5",
        source="Qdrant/bge-small-en-v1.5-onnx-Q",
        dim=384,
        max_tokens=512,
        query_prefix=BGE_QUERY_INSTRUCTION,
        passage_prefix="",
        pooling="cls",
        license="mit",
    ),
    ModelSpec(
        key="all-minilm-l6-v2",
        name="sentence-transformers/all-MiniLM-L6-v2",
        source="Qdrant/all-MiniLM-L6-v2-onnx",
        dim=384,
        max_tokens=256,
        query_prefix="",
        passage_prefix="",
        pooling="mean",
        license="apache-2.0",
    ),
    ModelSpec(
        key="arctic-embed-s",
        name="snowflake/snowflake-arctic-embed-s",
        source="Snowflake/snowflake-arctic-embed-s",
        dim=384,
        max_tokens=512,
        query_prefix=BGE_QUERY_INSTRUCTION,
        passage_prefix="",
        pooling="cls",
        license="apache-2.0",
    ),
)

MODELS: Final = MappingProxyType({s.key: s for s in _SPECS})


def get_spec(key: str) -> ModelSpec:
    try:
        return MODELS[key]
    except KeyError:
        raise EmbedError(f"unknown embedding model {key!r}; known: {sorted(MODELS)}") from None
