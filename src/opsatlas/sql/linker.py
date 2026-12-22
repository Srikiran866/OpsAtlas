"""Schema linking: rank a role's catalog tables for a question (T-031).

Score per table = dense cosine(question, table document) + ``keyword_weight`` * keyword score, where

* the table document is ``"<table words>: <comment>. Columns: <column words>"`` embedded once per
  catalog with the product embedder (arctic-embed-s, APR-006) on the passage side;
* the keyword score counts question terms that name the table (weight 2) or one of its columns
  (weight 1), after lower-casing, splitting ``snake_case`` and a light plural stem, then divides by
  the best table's count so it lies in [0, 1] (0 for every table when nothing matches).

Only tables in the role's catalog are ranked, so the linker can never suggest a forbidden table.
``linking_recall`` measures recall@k against the tables in ``expected_sql`` (used by the tester).
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass

import sqlglot
from sqlglot import exp

from opsatlas.config import SqlConfig
from opsatlas.embed.base import Embedder, Vector
from opsatlas.sql.catalog import Catalog, TableInfo

NAME_TERM_WEIGHT = 2.0  # a question word naming the table counts double a column-name match
COLUMN_TERM_WEIGHT = 1.0
_WORD = re.compile(r"[a-z0-9]+")
_STOP = frozenset(
    {
        "a", "an", "and", "are", "as", "at", "by", "do", "does", "for", "from", "how", "i", "id", "in", "is", "it",
        "many", "me", "much", "of", "on", "or", "our", "show", "the", "to", "was", "we", "were", "what", "when",
        "which", "who", "with",
    }
)  # fmt: skip


class LinkerError(ValueError):
    """Raised on an empty catalog, a bad k, or a vector of the wrong shape."""


def stem(word: str) -> str:
    """Very light English plural stem: ``incidents`` -> ``incident``, ``policies`` -> ``policy``."""
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 3 and word.endswith("s") and not word.endswith("ss"):
        return word[:-1]
    return word


def terms(text: str) -> set[str]:
    """Stemmed content words; ``snake_case`` and hyphenated words are split."""
    return {stem(w) for w in _WORD.findall(text.lower().replace("_", " ")) if w not in _STOP}


def table_document(table: TableInfo) -> str:
    words = table.name.replace("_", " ")
    cols = ", ".join(c.name.replace("_", " ") for c in table.columns)
    comment = f": {table.comment}" if table.comment else ""
    return f"{words}{comment}. Columns: {cols}"


def keyword_scores(question: str, catalog: Catalog) -> dict[str, float]:
    """Max-normalised keyword score per table (all 0.0 when no table term occurs in the question)."""
    q = terms(question)
    raw: dict[str, float] = {}
    for t in catalog.tables.values():
        name_hits = len(q & terms(t.name))
        col_terms: set[str] = set()
        for c in t.columns:
            col_terms |= terms(c.name)
        raw[t.name] = NAME_TERM_WEIGHT * name_hits + COLUMN_TERM_WEIGHT * len(q & col_terms)
    top = max(raw.values(), default=0.0)
    return {k: (v / top if top > 0 else 0.0) for k, v in raw.items()}


def _dot(a: Vector, b: Vector) -> float:
    if len(a) != len(b):
        raise LinkerError(f"vector dims differ: {len(a)} vs {len(b)}")
    return math.fsum(x * y for x, y in zip(a, b, strict=True))


@dataclass(frozen=True)
class LinkedTable:
    name: str
    score: float
    dense: float
    keyword: float


class SchemaLinker:
    """Ranks the tables of one role's catalog for a question."""

    def __init__(self, catalog: Catalog, embedder: Embedder, *, keyword_weight: float, top_k: int) -> None:
        if not catalog.tables:
            raise LinkerError(f"catalog of {catalog.role} has no tables")
        if top_k < 1:
            raise LinkerError(f"top_k must be >= 1, got {top_k}")
        if keyword_weight < 0:
            raise LinkerError(f"keyword_weight must be >= 0, got {keyword_weight}")
        self.catalog = catalog
        self.top_k = top_k
        self.keyword_weight = keyword_weight
        self._embedder = embedder
        self._names = catalog.table_names()
        docs = [table_document(catalog.tables[n]) for n in self._names]
        self._vectors = dict(zip(self._names, embedder.embed_passages(docs), strict=True))

    def rank(self, question: str) -> list[LinkedTable]:
        """Every catalog table, best first; ties broken by table name for determinism."""
        (qv,) = self._embedder.embed_queries([question])
        kw = keyword_scores(question, self.catalog)
        out = []
        for name in self._names:
            dense = _dot(qv, self._vectors[name])
            out.append(LinkedTable(name, dense + self.keyword_weight * kw[name], dense, kw[name]))
        return sorted(out, key=lambda t: (-t.score, t.name))

    def link(self, question: str, k: int | None = None) -> list[LinkedTable]:
        k = self.top_k if k is None else k
        if k < 1:
            raise LinkerError(f"k must be >= 1, got {k}")
        return self.rank(question)[:k]


def tables_in_sql(sql: str) -> frozenset[str]:
    """Base tables referenced by a query (CTE names excluded), lower-cased."""
    tree = sqlglot.parse_one(sql, read="postgres")
    ctes = {c.alias_or_name.lower() for c in tree.find_all(exp.CTE)}
    return frozenset(t.name.lower() for t in tree.find_all(exp.Table) if t.name and t.name.lower() not in ctes)


@dataclass(frozen=True)
class LinkItem:
    item_id: str
    role: str
    question: str
    expected: frozenset[str]


@dataclass(frozen=True)
class ItemRecall:
    item_id: str
    role: str
    k: int
    ranked: tuple[str, ...]
    expected: frozenset[str]

    @property
    def found(self) -> frozenset[str]:
        return self.expected & frozenset(self.ranked[: self.k])

    @property
    def recall(self) -> float:
        return len(self.found) / len(self.expected) if self.expected else 1.0

    @property
    def all_found(self) -> bool:
        return self.found == self.expected


def link_items_from_golden(rows: Iterable[Mapping[str, object]]) -> list[LinkItem]:
    """Answerable golden_sql items with the tables of their ``expected_sql``."""
    out = []
    for r in rows:
        if r.get("answerable") is True and isinstance(r.get("expected_sql"), str):
            expected = tables_in_sql(str(r["expected_sql"]))
            out.append(LinkItem(str(r["id"]), str(r["role"]), str(r["question"]), expected))
    return out


def linking_recall(
    items: Sequence[LinkItem], rank: Callable[[str, str], Sequence[str]], ks: Iterable[int]
) -> dict[int, list[ItemRecall]]:
    """Per-item recall@k. ``rank(role, question)`` returns table names best first (one call per item)."""
    ks = sorted(set(ks))
    if not ks or ks[0] < 1:
        raise LinkerError(f"ks must be non-empty positive integers, got {ks}")
    ranked = {it.item_id: tuple(rank(it.role, it.question)) for it in items}
    return {k: [ItemRecall(it.item_id, it.role, k, ranked[it.item_id], it.expected) for it in items] for k in ks}


def summarise(per_item: Sequence[ItemRecall]) -> tuple[float, float]:
    """(mean table recall, share of items with every expected table found)."""
    if not per_item:
        raise LinkerError("no items")
    n = len(per_item)
    return sum(r.recall for r in per_item) / n, sum(r.all_found for r in per_item) / n


def linker_for(catalog: Catalog, embedder: Embedder, cfg: SqlConfig) -> SchemaLinker:
    """Linker with the configured ``sql.linker_top_k`` and ``sql.linker_keyword_weight``."""
    return SchemaLinker(catalog, embedder, keyword_weight=cfg.linker_keyword_weight, top_k=cfg.linker_top_k)
