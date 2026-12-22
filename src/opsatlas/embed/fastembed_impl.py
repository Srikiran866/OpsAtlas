"""fastembed (ONNX Runtime, CPU) implementation of ``Embedder`` (T-017, APR-005).

Model files download from Hugging Face on first use into ``build/models/fastembed`` (gitignored
build output) so their size on disk is measurable and survives /tmp cleanup. fastembed applies
no query/passage prefixes itself; this class applies the ones in ``ModelSpec``.
"""

from __future__ import annotations

from collections.abc import Sequence
from importlib.metadata import version
from pathlib import Path
from typing import Any

from opsatlas.embed.base import EmbedError, ModelSpec, Vector, check_vectors

DEFAULT_MODEL_DIR = Path("build/models/fastembed")


def runtime_version() -> str:
    """Installed runtime versions; part of the cache namespace so an upgrade re-embeds."""
    return f"fastembed-{version('fastembed')}+ort-{version('onnxruntime')}"


class FastEmbedder:
    """Loads the model on construction (a few hundred ms from the local model dir)."""

    def __init__(
        self, spec: ModelSpec, *, model_dir: Path = DEFAULT_MODEL_DIR, batch_size: int = 64, threads: int | None = None
    ) -> None:
        if batch_size <= 0:
            raise EmbedError(f"batch_size must be > 0, got {batch_size}")
        from fastembed import TextEmbedding

        self.spec = spec
        self.batch_size = batch_size
        self._tokenizer: Any = None
        self._model: Any = TextEmbedding(spec.name, cache_dir=str(model_dir), threads=threads)
        inner: Any = self._model.model
        self.model_path = Path(inner._model_dir)
        tok_max = int(inner.tokenizer.truncation["max_length"])
        if tok_max != spec.max_tokens:
            raise EmbedError(f"{spec.key}: runtime truncates at {tok_max} tokens, registry says {spec.max_tokens}")
        if int(inner._embedding_size or spec.dim) != spec.dim:
            raise EmbedError(f"{spec.key}: runtime dim {inner._embedding_size}, registry says {spec.dim}")

    def _run(self, texts: Sequence[str], where: str) -> list[Vector]:
        if not texts:
            return []
        raw = [v.tolist() for v in self._model.embed(list(texts), batch_size=self.batch_size)]
        return check_vectors(raw, len(texts), self.spec.dim, where)

    def embed_passages(self, texts: Sequence[str]) -> list[Vector]:
        return self._run([self.spec.passage_text(t) for t in texts], f"{self.spec.key} passages")

    def embed_queries(self, texts: Sequence[str]) -> list[Vector]:
        return self._run([self.spec.query_text(t) for t in texts], f"{self.spec.key} queries")

    def token_count(self, text: str) -> int:
        """Tokenizer length of ``text`` incl. special tokens, WITHOUT truncation."""
        if self._tokenizer is None:
            from tokenizers import Tokenizer

            self._tokenizer = Tokenizer.from_file(str(self.model_path / "tokenizer.json"))
            self._tokenizer.no_truncation()
            self._tokenizer.no_padding()
        return len(self._tokenizer.encode(text).ids)

    def size_on_disk(self) -> int:
        """Bytes of the model snapshot (symlinks resolved to their blobs)."""
        return sum(p.resolve().stat().st_size for p in self.model_path.rglob("*") if p.is_file())

    def revision(self) -> str:
        """Hugging Face snapshot commit the files came from (the snapshot directory name)."""
        return self.model_path.name
