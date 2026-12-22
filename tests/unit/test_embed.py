import math
from pathlib import Path

import pytest

from opsatlas.embed.base import Embedder, EmbedError, ModelSpec, check_vectors, l2_normalise, to_pgvector
from opsatlas.embed.cache import CachedEmbedder, EmbeddingCache, cache_key
from opsatlas.embed.registry import BGE_QUERY_INSTRUCTION, MODELS, get_spec

from .fake_embed import FAKE_SPEC, FakeEmbedder, fake_vector


def test_l2_normalise_unit_length() -> None:
    v = l2_normalise([3.0, 4.0])
    assert v == [0.6, 0.8]
    assert math.isclose(sum(x * x for x in v), 1.0)


@pytest.mark.parametrize("bad", [[0.0, 0.0], [float("nan"), 1.0], [float("inf"), 1.0]])
def test_l2_normalise_rejects(bad: list[float]) -> None:
    with pytest.raises(EmbedError):
        l2_normalise(bad)


def test_check_vectors_count_and_dim() -> None:
    assert check_vectors([[1.0, 0.0]], 1, 2, "x") == [[1.0, 0.0]]
    with pytest.raises(EmbedError, match="expected 2 vectors"):
        check_vectors([[1.0, 0.0]], 2, 2, "x")
    with pytest.raises(EmbedError, match="expected dim 3"):
        check_vectors([[1.0, 0.0]], 1, 3, "x")


def test_to_pgvector_literal() -> None:
    assert to_pgvector([0.5, -1.0]) == "[0.5,-1.0]"
    assert to_pgvector([]) == "[]"


def test_spec_prefixes_and_validation() -> None:
    assert FAKE_SPEC.query_text("a") == "query: a"
    assert FAKE_SPEC.passage_text("a") == "passage: a"
    base = {"source": "s", "query_prefix": "", "passage_prefix": "", "pooling": "cls", "license": "x"}
    with pytest.raises(EmbedError):
        ModelSpec(key="", name="n", dim=1, max_tokens=1, **base)
    with pytest.raises(EmbedError):
        ModelSpec(key="k", name="n", dim=0, max_tokens=1, **base)
    with pytest.raises(EmbedError):
        ModelSpec(key="k", name="n", dim=1, max_tokens=0, **base)


def test_registry_pins_three_candidates() -> None:
    assert set(MODELS) == {"bge-small-en-v1.5", "all-minilm-l6-v2", "arctic-embed-s"}
    assert get_spec("bge-small-en-v1.5").name == "BAAI/bge-small-en-v1.5"
    assert get_spec("all-minilm-l6-v2").name == "sentence-transformers/all-MiniLM-L6-v2"
    assert get_spec("arctic-embed-s").name == "snowflake/snowflake-arctic-embed-s"
    assert all(s.dim == 384 for s in MODELS.values())
    assert get_spec("all-minilm-l6-v2").max_tokens == 256


def test_registry_prefix_conventions() -> None:
    assert get_spec("bge-small-en-v1.5").query_prefix == BGE_QUERY_INSTRUCTION
    assert get_spec("arctic-embed-s").query_prefix == BGE_QUERY_INSTRUCTION
    assert get_spec("all-minilm-l6-v2").query_prefix == ""
    assert all(s.passage_prefix == "" for s in MODELS.values())
    assert BGE_QUERY_INSTRUCTION.endswith(": ")


def test_registry_unknown() -> None:
    with pytest.raises(EmbedError, match="unknown embedding model"):
        get_spec("e5-small-v2")


def test_fake_is_an_embedder() -> None:
    assert isinstance(FakeEmbedder(), Embedder)


def test_cache_key_depends_on_namespace_and_text() -> None:
    assert cache_key("a", "t") == cache_key("a", "t")
    assert cache_key("a", "t") != cache_key("b", "t")
    assert cache_key("a", "t") != cache_key("a", "t ")
    assert cache_key("a\x00b", "") != cache_key("a", "b")


def test_cache_roundtrip_and_dim_mismatch(tmp_path: Path) -> None:
    with EmbeddingCache(tmp_path / "sub" / "c.sqlite3") as c:
        c.put_many([("k1", [0.25, -0.5]), ("k2", [1.0, 0.0, 0.0])])
        assert len(c) == 2
        assert c.get_many(["k1", "k1", "missing"], 2) == {"k1": [0.25, -0.5]}
        assert c.get_many(["k2"], 2) == {}  # stored with dim 3
        c.put_many([("k1", [0.5, 0.5])])
        assert c.get_many(["k1"], 2) == {"k1": [0.5, 0.5]}


def test_cache_persists(tmp_path: Path) -> None:
    p = tmp_path / "c.sqlite3"
    with EmbeddingCache(p) as c:
        c.put_many([("k", [1.0])])
    with EmbeddingCache(p) as c:
        assert c.get_many(["k"], 1) == {"k": [1.0]}


def test_cache_many_keys_batches(tmp_path: Path) -> None:
    with EmbeddingCache(tmp_path / "c.sqlite3") as c:
        c.put_many([(f"k{i}", [float(i)]) for i in range(1200)])
        assert len(c.get_many([f"k{i}" for i in range(1200)], 1)) == 1200


def test_cached_embedder_hits_and_misses(tmp_path: Path) -> None:
    fake = FakeEmbedder()
    with EmbeddingCache(tmp_path / "c.sqlite3") as c:
        ce = CachedEmbedder(fake, c, "fake@1")
        first = ce.embed_passages(["a", "b"])
        assert first == [pytest.approx(fake_vector("passage: a")), pytest.approx(fake_vector("passage: b"))]
        assert (ce.stats.hits, ce.stats.misses) == (0, 2)
        again = ce.embed_passages(["b", "c", "a"])
        assert again[0] == first[1] and again[2] == first[0]
        assert (ce.stats.hits, ce.stats.misses) == (2, 3)
        assert fake.calls[-1] == ("passages", ["c"])  # only the miss reached the model
        assert ce.spec is FAKE_SPEC


def test_cached_embedder_query_and_passage_are_separate_entries(tmp_path: Path) -> None:
    fake = FakeEmbedder()
    with EmbeddingCache(tmp_path / "c.sqlite3") as c:
        ce = CachedEmbedder(fake, c, "fake@1")
        p = ce.embed_passages(["same"])
        q = ce.embed_queries(["same"])
        assert p != q
        assert ce.stats.misses == 2


def test_cached_embedder_namespace_isolates_models(tmp_path: Path) -> None:
    with EmbeddingCache(tmp_path / "c.sqlite3") as c:
        CachedEmbedder(FakeEmbedder(), c, "fake@1").embed_passages(["x"])
        other = CachedEmbedder(FakeEmbedder(), c, "fake@2")
        other.embed_passages(["x"])
        assert other.stats.misses == 1


def test_cached_embedder_cold_recomputes_and_refreshes(tmp_path: Path) -> None:
    fake = FakeEmbedder()
    with EmbeddingCache(tmp_path / "c.sqlite3") as c:
        c.put_many([(cache_key("fake@1", "passage: x"), [1.0, 0.0, 0.0, 0.0])])  # stale vector
        cold = CachedEmbedder(fake, c, "fake@1", read=False)
        key = cache_key("fake@1", "passage: x")
        assert cold.embed_passages(["x"]) == [pytest.approx(fake_vector("passage: x"))]
        assert cold.stats.misses == 1
        assert c.get_many([key], 4)[key] == pytest.approx(fake_vector("passage: x"))


def test_cached_embedder_rejects_bad_model_output(tmp_path: Path) -> None:
    class Broken(FakeEmbedder):
        def embed_passages(self, texts):  # type: ignore[no-untyped-def]
            return [[1.0, 0.0]] * len(texts)  # wrong dim

    with EmbeddingCache(tmp_path / "c.sqlite3") as c:
        ce = CachedEmbedder(Broken(), c, "fake@1")
        with pytest.raises(EmbedError, match="dim"):
            ce.embed_passages(["x"])
        assert len(c) == 0  # nothing cached


def test_cached_embedder_empty(tmp_path: Path) -> None:
    with EmbeddingCache(tmp_path / "c.sqlite3") as c:
        assert CachedEmbedder(FakeEmbedder(), c, "n").embed_passages([]) == []
