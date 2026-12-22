"""opsatlas.sql.linker (T-031): keyword + dense table ranking and the recall helper."""

from __future__ import annotations

from collections.abc import Sequence

import pytest

from opsatlas.embed.base import Vector
from opsatlas.sql.catalog import Catalog, ColumnInfo, TableInfo
from opsatlas.sql.linker import (
    ItemRecall,
    LinkerError,
    LinkItem,
    SchemaLinker,
    keyword_scores,
    link_items_from_golden,
    linking_recall,
    stem,
    summarise,
    table_document,
    tables_in_sql,
    terms,
)

from .fake_embed import FakeEmbedder
from .sql_fixtures import ROLE_NAMES, contract_catalog, golden_items


def _cat() -> Catalog:
    return Catalog(
        "r",
        {
            "incidents": TableInfo("incidents", (ColumnInfo("severity", "text"), ColumnInfo("service_id", "text"))),
            "services": TableInfo("services", (ColumnInfo("service_id", "text"), ColumnInfo("tier", "int")), "Svcs."),
            "oncall_shifts": TableInfo("oncall_shifts", (ColumnInfo("pages_received", "int"),)),
        },
    )


class TopicEmbedder(FakeEmbedder):
    """Query and passage vectors chosen by keyword, so the dense ranking is known in advance."""

    AXES = ("incident", "service", "oncall")

    def _vec(self, text: str) -> Vector:
        t = text.lower()
        v = [1.0 if a in t else 0.0 for a in self.AXES] + [0.1]
        n = sum(x * x for x in v) ** 0.5
        return [x / n for x in v]

    def embed_passages(self, texts: Sequence[str]) -> list[Vector]:
        self.calls.append(("passages", list(texts)))
        return [self._vec(t) for t in texts]

    def embed_queries(self, texts: Sequence[str]) -> list[Vector]:
        self.calls.append(("queries", list(texts)))
        return [self._vec(t) for t in texts]


@pytest.mark.parametrize(
    ("word", "out"), [("incidents", "incident"), ("policies", "policy"), ("class", "class"), ("bus", "bus"), ("s", "s")]
)
def test_stem(word: str, out: str) -> None:
    assert stem(word) == out


def test_terms_split_snake_case_and_drop_stop_words() -> None:
    assert terms("How many oncall_shifts were there for the services?") == {"oncall", "shift", "there", "service"}
    assert terms("") == set()


def test_table_document() -> None:
    doc = table_document(_cat().tables["services"])
    assert doc == "services: Svcs.. Columns: service id, tier"
    assert table_document(_cat().tables["oncall_shifts"]) == "oncall shifts. Columns: pages received"


def test_keyword_scores_weight_names_over_columns_and_normalise() -> None:
    s = keyword_scores("severity of incidents per service", _cat())
    # incidents: name 'incident' (2) + columns 'severity','service' (2) = 4; services: name 2 + column 1 = 3
    assert s == {"incidents": 1.0, "services": 0.75, "oncall_shifts": 0.0}
    assert set(keyword_scores("weather today", _cat()).values()) == {0.0}


def test_rank_orders_by_dense_plus_keyword_and_is_deterministic() -> None:
    emb = TopicEmbedder()
    linker = SchemaLinker(_cat(), emb, keyword_weight=0.5, top_k=2)
    ranked = linker.rank("who was oncall last week")
    assert ranked[0].name == "oncall_shifts"
    assert [t.name for t in linker.link("who was oncall last week")] == [t.name for t in ranked[:2]]
    assert linker.rank("who was oncall last week") == ranked
    assert len(linker.link("x", k=10)) == 3  # never more than the catalog
    # table documents are embedded once, at construction
    assert sum(1 for kind, _ in emb.calls if kind == "passages") == 1


def test_keyword_weight_zero_is_dense_only() -> None:
    linker = SchemaLinker(_cat(), TopicEmbedder(), keyword_weight=0.0, top_k=3)
    for t in linker.rank("incident severity"):
        assert t.score == pytest.approx(t.dense)


def test_ties_break_by_name() -> None:
    class Constant(TopicEmbedder):
        def _vec(self, text: str) -> Vector:
            return [0.5, 0.5, 0.5, 0.5]

    linker = SchemaLinker(_cat(), Constant(), keyword_weight=0.0, top_k=3)
    names = [t.name for t in linker.rank("nothing relevant")]
    assert names == sorted(names)


def test_linker_only_ranks_catalog_tables() -> None:
    for role in ROLE_NAMES:
        cat = contract_catalog(role)
        linker = SchemaLinker(cat, FakeEmbedder(), keyword_weight=0.5, top_k=6)
        assert {t.name for t in linker.rank("salary of employees and customer emails and cost")} == set(cat.tables)


@pytest.mark.parametrize("kwargs", [{"keyword_weight": 0.5, "top_k": 0}, {"keyword_weight": -1.0, "top_k": 1}])
def test_linker_rejects_bad_settings(kwargs: dict[str, float]) -> None:
    with pytest.raises(LinkerError):
        SchemaLinker(_cat(), FakeEmbedder(), **kwargs)  # type: ignore[arg-type]


def test_linker_rejects_empty_catalog_and_bad_k() -> None:
    with pytest.raises(LinkerError, match="no tables"):
        SchemaLinker(Catalog("r", {}), FakeEmbedder(), keyword_weight=0.5, top_k=1)
    linker = SchemaLinker(_cat(), FakeEmbedder(), keyword_weight=0.5, top_k=1)
    with pytest.raises(LinkerError):
        linker.link("q", k=0)


def test_dim_mismatch_is_an_error() -> None:
    class Broken(TopicEmbedder):
        def embed_queries(self, texts: Sequence[str]) -> list[Vector]:
            return [[1.0, 0.0] for _ in texts]

    with pytest.raises(LinkerError, match="dims"):
        SchemaLinker(_cat(), Broken(), keyword_weight=0.5, top_k=1).rank("q")


def test_tables_in_sql_excludes_ctes_and_lowercases() -> None:
    sql = "WITH x AS (SELECT * FROM Incidents) SELECT * FROM x JOIN services s ON true"
    assert tables_in_sql(sql) == {"incidents", "services"}
    assert tables_in_sql("SELECT 1") == frozenset()


def test_link_items_from_golden_takes_the_102_answerable() -> None:
    items = link_items_from_golden(golden_items())
    assert len(items) == 102
    assert all(it.expected for it in items)
    for it in items:
        assert it.expected <= set(contract_catalog(it.role).tables), it.item_id


def test_linking_recall_and_summary() -> None:
    items = [
        LinkItem("a", "r", "q1", frozenset({"t1"})),
        LinkItem("b", "r", "q2", frozenset({"t1", "t2"})),
    ]
    order = {"q1": ["t2", "t1"], "q2": ["t1", "t3", "t2"]}
    res = linking_recall(items, lambda role, q: order[q], [2, 1, 2])
    assert sorted(res) == [1, 2]
    assert [r.recall for r in res[1]] == [0.0, 0.5]
    assert summarise(res[1]) == (0.25, 0.0)
    assert summarise(res[2]) == (0.75, 0.5)
    assert res[2][1].found == {"t1"} and not res[2][1].all_found


def test_linking_recall_calls_rank_once_per_item() -> None:
    calls: list[str] = []

    def rank(role: str, q: str) -> list[str]:
        calls.append(q)
        return ["t"]

    linking_recall([LinkItem("a", "r", "q", frozenset({"t"}))], rank, [1, 2, 3])
    assert calls == ["q"]


def test_recall_edge_cases() -> None:
    assert ItemRecall("x", "r", 1, (), frozenset()).recall == 1.0
    with pytest.raises(LinkerError):
        linking_recall([], lambda r, q: [], [])
    with pytest.raises(LinkerError):
        linking_recall([], lambda r, q: [], [0])
    with pytest.raises(LinkerError):
        summarise([])


def test_linker_for_uses_config() -> None:
    from opsatlas.sql.linker import linker_for

    from .sql_fixtures import sql_cfg

    linker = linker_for(_cat(), FakeEmbedder(), sql_cfg())
    assert linker.top_k == sql_cfg().linker_top_k and linker.keyword_weight == sql_cfg().linker_keyword_weight
