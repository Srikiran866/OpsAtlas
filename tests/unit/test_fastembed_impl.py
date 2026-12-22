import sys
import types
from collections.abc import Iterator
from pathlib import Path
from typing import Any, ClassVar

import pytest

from opsatlas.embed.base import Embedder, EmbedError
from opsatlas.embed.fastembed_impl import FastEmbedder
from opsatlas.embed.registry import get_spec

from .fake_embed import FAKE_SPEC


class _Vec:
    def __init__(self, v: list[float]) -> None:
        self.v = v

    def tolist(self) -> list[float]:
        return self.v


class _Inner:
    def __init__(self, model_dir: Path, max_length: int, dim: int) -> None:
        self._model_dir = model_dir
        self._embedding_size = dim
        self.tokenizer = types.SimpleNamespace(truncation={"max_length": max_length})


class _TextEmbedding:
    instances: ClassVar[list["_TextEmbedding"]] = []
    max_length = 8
    dim = 4
    out_dim: int | None = None

    def __init__(self, name: str, cache_dir: str, threads: int | None) -> None:
        self.name, self.cache_dir = name, cache_dir
        self.model = _Inner(Path(cache_dir) / "snapshots" / "rev123", self.max_length, self.dim)
        self.seen: list[tuple[list[str], int]] = []
        _TextEmbedding.instances.append(self)

    def embed(self, texts: list[str], batch_size: int) -> Iterator[_Vec]:
        self.seen.append((texts, batch_size))
        d = self.out_dim or self.dim
        for i, _ in enumerate(texts):
            yield _Vec([float(i + 1)] + [0.0] * (d - 1))


@pytest.fixture
def fake_runtime(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> type[_TextEmbedding]:
    mod: Any = types.ModuleType("fastembed")
    mod.TextEmbedding = _TextEmbedding
    _TextEmbedding.instances, _TextEmbedding.max_length, _TextEmbedding.dim = [], 8, 4
    _TextEmbedding.out_dim = None
    monkeypatch.setitem(sys.modules, "fastembed", mod)
    return _TextEmbedding


def test_prefixes_batch_and_normalisation(fake_runtime: type[_TextEmbedding], tmp_path: Path) -> None:
    e = FastEmbedder(FAKE_SPEC, model_dir=tmp_path, batch_size=7)
    assert isinstance(e, Embedder)
    q = e.embed_queries(["x"])
    p = e.embed_passages(["y", "z"])
    seen = fake_runtime.instances[0].seen
    assert seen == [(["query: x"], 7), (["passage: y", "passage: z"], 7)]
    assert q == [[1.0, 0.0, 0.0, 0.0]] and p[1] == [1.0, 0.0, 0.0, 0.0]  # normalised from 2.0
    assert e.embed_passages([]) == []
    assert e.revision() == "rev123"


def test_registry_mismatch_max_tokens(fake_runtime: type[_TextEmbedding], tmp_path: Path) -> None:
    fake_runtime.max_length = 512
    with pytest.raises(EmbedError, match="truncates at 512"):
        FastEmbedder(FAKE_SPEC, model_dir=tmp_path)


def test_registry_mismatch_dim(fake_runtime: type[_TextEmbedding], tmp_path: Path) -> None:
    fake_runtime.dim = 768
    with pytest.raises(EmbedError, match="runtime dim 768"):
        FastEmbedder(FAKE_SPEC, model_dir=tmp_path)


def test_wrong_output_dim(fake_runtime: type[_TextEmbedding], tmp_path: Path) -> None:
    fake_runtime.out_dim = 3
    e = FastEmbedder(FAKE_SPEC, model_dir=tmp_path)
    with pytest.raises(EmbedError, match="expected dim 4"):
        e.embed_queries(["x"])


def test_bad_batch_size(fake_runtime: type[_TextEmbedding], tmp_path: Path) -> None:
    with pytest.raises(EmbedError, match="batch_size"):
        FastEmbedder(FAKE_SPEC, model_dir=tmp_path, batch_size=0)


def test_size_on_disk(fake_runtime: type[_TextEmbedding], tmp_path: Path) -> None:
    e = FastEmbedder(FAKE_SPEC, model_dir=tmp_path)
    e.model_path.mkdir(parents=True)
    (e.model_path / "model.onnx").write_bytes(b"x" * 10)
    (e.model_path / "sub").mkdir()
    (e.model_path / "sub" / "t.json").write_bytes(b"y" * 5)
    assert e.size_on_disk() == 15


def test_real_spec_names_passed(fake_runtime: type[_TextEmbedding], tmp_path: Path) -> None:
    fake_runtime.max_length, fake_runtime.dim = 256, 384
    FastEmbedder(get_spec("all-minilm-l6-v2"), model_dir=tmp_path)
    assert fake_runtime.instances[0].name == "sentence-transformers/all-MiniLM-L6-v2"
