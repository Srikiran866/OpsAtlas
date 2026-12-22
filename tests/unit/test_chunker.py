import itertools
import re

import pytest

from opsatlas.config import ChunkingConfig
from opsatlas.ingest.acl import AccessRules
from opsatlas.ingest.chunker import (
    Chunk,
    _overlap,
    _split_list,
    chunk_document,
    make_chunk_id,
    pack_section,
    split_blocks,
)
from opsatlas.ingest.parser import Document, parse_file, parse_text
from opsatlas.ingest.run import ingest_paths, list_docs
from opsatlas.ingest.tokens import count_tokens

from .conftest import CORPUS

FM = """---
doc_id: X-001
title: "Doc"
doc_type: runbook
owner_team: tm_sre
allowed_roles: [sre_engineer]
sensitivity: internal
version: "1.0"
updated_at: "2026-01-02"
---
"""
ROLES = ("sre_engineer",)
SMALL = ChunkingConfig(max_tokens=60, overlap_tokens=12)


def _doc(body: str) -> Document:
    return parse_text(FM + body)


def _body(c: Chunk) -> str:
    return c.text.split("\n\n", 1)[1]


def _tables(text: str) -> list[str]:
    return [m.group(0).rstrip("\n") for m in re.finditer(r"(?m)(^[ \t]*\|.*(?:\n|$))+", text)]


# ---- empty sections -----------------------------------------------------------------


def test_empty_section_and_empty_title_produce_no_chunk(repo_cfg: ChunkingConfig) -> None:
    chunks = chunk_document(_doc("# Doc\n\n## Empty\n\n## Full\ntext here\n## Blank\n   \n"), ROLES, repo_cfg)
    assert [c.section for c in chunks] == ["Full"]
    assert pack_section("", 100, 10) == []
    assert pack_section(" \n\n ", 100, 10) == []


def test_title_section_becomes_a_chunk(repo_cfg: ChunkingConfig) -> None:
    chunks = chunk_document(_doc("# Doc\n**Owner:** SRE\n## A\nx\n"), ROLES, repo_cfg)
    assert chunks[0].section == "Doc"
    assert chunks[0].text == "# Doc\n\n**Owner:** SRE"
    assert chunks[1].text == "# Doc\n## A\n\nx"


# ---- chunk fields -------------------------------------------------------------------


def test_chunk_carries_all_fields(repo_cfg: ChunkingConfig) -> None:
    (c,) = chunk_document(_doc("# Doc\n## A\nsome text\n"), ROLES, repo_cfg)
    assert set(c.to_json()) == {
        "chunk_id", "doc_id", "section", "doc_type", "sensitivity", "owner_team",
        "allowed_roles", "version", "updated_at", "text", "tokens",
    }  # fmt: skip
    assert c.to_json()["allowed_roles"] == ["sre_engineer"]
    assert (c.doc_id, c.doc_type, c.sensitivity, c.owner_team, c.version, c.updated_at) == (
        "X-001", "runbook", "internal", "tm_sre", "1.0", "2026-01-02",
    )  # fmt: skip
    assert c.tokens == count_tokens(c.text)
    assert c.chunk_id == make_chunk_id("X-001", "A", 0)


def test_chunk_id_is_a_pinned_stable_hash() -> None:
    assert make_chunk_id("RB-001", "Symptoms", 0) == make_chunk_id("RB-001", "Symptoms", 0)
    assert re.fullmatch(r"[0-9a-f]{16}", make_chunk_id("RB-001", "Symptoms", 0))
    assert make_chunk_id("RB-001", "Symptoms", 0) == "dff6dbd77615072a"
    assert len({make_chunk_id("a", "b", 0), make_chunk_id("a", "b", 1), make_chunk_id("ab", "", 0)}) == 3


# ---- blocks: tables and lists ---------------------------------------------------------


def test_table_at_end_of_doc_without_newline(repo_cfg: ChunkingConfig) -> None:
    body = "# Doc\n## A\nIntro.\n\n| a | b |\n|---|---|\n| 1 | 2 |"
    blocks = split_blocks("Intro.\n\n| a | b |\n|---|---|\n| 1 | 2 |")
    assert [b.kind for b in blocks] == ["paragraph", "table"]
    (c,) = chunk_document(_doc(body), ROLES, repo_cfg)
    assert c.text.endswith("| a | b |\n|---|---|\n| 1 | 2 |")


def test_table_at_end_of_long_section_stays_whole() -> None:
    table = "| k | v |\n|---|---|\n" + "\n".join(f"| key{i} | value number {i} |" for i in range(12))
    prose = "\n\n".join(f"Sentence {i} with several words to fill." for i in range(8))
    chunks = chunk_document(_doc(f"# Doc\n## A\n{prose}\n\n{table}"), ROLES, SMALL)
    holding = [c for c in chunks if "| key0 |" in c.text]
    assert len(holding) == 1 and table in holding[0].text
    assert sum("|---|" in c.text for c in chunks) == 1  # table not repeated as overlap


def test_oversized_table_is_never_split() -> None:
    table = "| k | v |\n|---|---|\n" + "\n".join(f"| key{i} | value number {i} |" for i in range(40))
    chunks = chunk_document(_doc(f"# Doc\n## A\n{table}\n"), ROLES, SMALL)
    assert len(chunks) == 1
    assert chunks[0].tokens > SMALL.max_tokens
    assert _body(chunks[0]) == table


def test_nested_lists_are_one_block() -> None:
    text = (
        "1. first\n   - sub a\n   - sub b\n     deeper continuation\n"
        "2. second\n\n   para inside item 2\n3. third\n\nAfter."
    )
    blocks = split_blocks(text)
    assert [b.kind for b in blocks] == ["list", "paragraph"]
    assert blocks[0].text.endswith("3. third")
    assert "para inside item 2" in blocks[0].text


def test_over_long_list_splits_only_between_top_level_items() -> None:
    items = "\n".join(f"{i}. step {i} do the thing\n   - detail {i} a\n   - detail {i} b" for i in range(1, 9))
    (block,) = split_blocks(items)
    pieces = _split_list(block, budget_words=20)
    assert len(pieces) > 1
    for p in pieces:
        assert re.match(r"^\d+\. ", p.text)  # each piece starts at a top-level item
    joined = "\n".join(p.text for p in pieces)
    assert joined == block.text
    for i in range(1, 9):  # a step and its nested details are in the same piece
        assert sum(f"{i}. step {i}" in p.text and f"detail {i} b" in p.text for p in pieces) == 1


def test_numbered_list_keeps_its_intro_and_heading() -> None:
    blocks = split_blocks("Do this:\n1. a\n2. b\n\nOther text.")
    assert [b.kind for b in blocks] == ["list", "paragraph"]
    assert blocks[0].text.startswith("Do this:\n1. a")
    prose = "\n\n".join(f"Filler sentence number {i} with words." for i in range(10))
    steps = "Follow these steps:\n" + "\n".join(f"{i}. step {i} text" for i in range(1, 6))
    chunks = chunk_document(_doc(f"# Doc\n## Procedure\n{prose}\n\n{steps}\n"), ROLES, SMALL)
    holding = [c for c in chunks if "1. step 1" in c.text]
    assert len(holding) == 1
    assert holding[0].text.startswith("# Doc\n## Procedure\n\n")
    assert steps in holding[0].text


def test_code_fence_is_atomic() -> None:
    blocks = split_blocks("Run:\n\n```\n| not a table\n1. not a list\n```\ntext")
    assert [b.kind for b in blocks] == ["paragraph", "code", "paragraph"]


# ---- over-long sections and overlap -----------------------------------------------------


def test_over_long_section_is_split_with_overlap() -> None:
    paras = [f"Paragraph {i} states fact number {i} in nine words." for i in range(20)]
    cfg = ChunkingConfig(max_tokens=60, overlap_tokens=16)  # 16 tokens = 12 words: one 9-word paragraph fits
    chunks = chunk_document(_doc("# Doc\n## Long\n" + "\n\n".join(paras) + "\n"), ROLES, cfg)
    assert len(chunks) > 2
    assert all(c.tokens <= cfg.max_tokens for c in chunks)
    assert len({c.chunk_id for c in chunks}) == len(chunks)
    assert [c.chunk_id for c in chunks] == [make_chunk_id("X-001", "Long", i) for i in range(len(chunks))]
    for p in paras:  # nothing lost
        assert any(p in c.text for c in chunks)
    for prev, nxt in itertools.pairwise(chunks):  # each later part starts with prev's tail
        first = _body(nxt).split("\n\n")[0]
        assert _body(prev).endswith(first)  # overlap is the previous part's last paragraph
        assert first in paras
        assert count_tokens(first) <= cfg.overlap_tokens


def test_overlap_skipped_when_no_whole_sentence_fits() -> None:
    paras = [f"Paragraph {i} states fact number {i} using exactly twelve plain words here." for i in range(20)]
    chunks = chunk_document(_doc("# Doc\n## Long\n" + "\n\n".join(paras) + "\n"), ROLES, SMALL)
    assert len(chunks) > 1
    # a 12-token overlap is shorter than one sentence, so no overlap: every paragraph exactly once
    assert sum(sum(p in c.text for c in chunks) for p in paras) == len(paras)


def test_zero_overlap() -> None:
    paras = [f"Paragraph {i} says fact {i} in exactly nine words here." for i in range(20)]
    cfg = ChunkingConfig(max_tokens=60, overlap_tokens=0)
    chunks = chunk_document(_doc("# Doc\n## Long\n" + "\n\n".join(paras) + "\n"), ROLES, cfg)
    total = sum(sum(p in c.text for c in chunks) for p in paras)
    assert total == len(paras)  # every paragraph exactly once


def test_long_paragraph_splits_between_sentences() -> None:
    para = " ".join(f"Sentence {i} has a handful of words." for i in range(30))
    parts = pack_section(para, budget_tokens=50, overlap_tokens=10)
    assert len(parts) > 1
    for part in parts:
        assert count_tokens(part) <= 50
        assert part.endswith(".")


def test_overlap_takes_trailing_sentences_and_skips_non_prose() -> None:
    blocks = split_blocks("Alpha one. Beta two words. Gamma three more words.")
    tail = _overlap(blocks, limit_words=4)
    assert [b.text for b in tail] == ["Gamma three more words."]
    assert _overlap(split_blocks("| a |\n|---|"), limit_words=50) == []
    assert _overlap(split_blocks("- a\n- b"), limit_words=50) == []
    assert _overlap(blocks, limit_words=0) == []


# ---- whole corpus -----------------------------------------------------------------------


@pytest.fixture(scope="module")
def corpus_chunks(rules: AccessRules, repo_cfg: ChunkingConfig) -> list[Chunk]:
    return ingest_paths(list_docs(CORPUS), rules, repo_cfg)[1]


WHOLE_TABLE_DOCS = sorted(p for p in CORPUS.glob("*.md") if "whole_table" in parse_file(p).front_matter["hazards"])


def test_there_are_28_whole_table_docs() -> None:
    assert len(WHOLE_TABLE_DOCS) == 28


@pytest.mark.parametrize("cfg", [None, ChunkingConfig(40, 8)], ids=["repo_cfg", "tiny_cfg"])
def test_no_table_is_ever_split_in_whole_table_docs(
    cfg: ChunkingConfig | None, rules: AccessRules, repo_cfg: ChunkingConfig
) -> None:
    use = cfg or repo_cfg
    n_tables = 0
    for path in WHOLE_TABLE_DOCS:
        doc = parse_file(path)
        chunks = chunk_document(doc, doc.allowed_roles, use)
        for section in doc.sections:
            for table in _tables(section.body):
                n_tables += 1
                holders = [c for c in chunks if c.section == section.heading and table in c.text]
                assert len(holders) == 1, f"{doc.doc_id} / {section.heading}: table split or repeated"
    assert n_tables >= 28


def test_every_corpus_table_lands_in_exactly_one_chunk(corpus_chunks: list[Chunk]) -> None:
    by_doc: dict[str, list[Chunk]] = {}
    for c in corpus_chunks:
        by_doc.setdefault(c.doc_id, []).append(c)
    count = 0
    for path in sorted(CORPUS.glob("*.md")):
        doc = parse_file(path)
        for section in doc.sections:
            for table in _tables(section.body):
                count += 1
                assert sum(table in c.text for c in by_doc[doc.doc_id]) == 1
    assert count > 0


def test_corpus_chunks_respect_max_except_atomic_tables(corpus_chunks: list[Chunk], repo_cfg: ChunkingConfig) -> None:
    for c in corpus_chunks:
        if c.tokens > repo_cfg.max_tokens:
            assert split_blocks(_body(c))[0].kind == "table" and len(split_blocks(_body(c))) == 1


def test_stable_ids_across_two_runs(rules: AccessRules, repo_cfg: ChunkingConfig, corpus_chunks: list[Chunk]) -> None:
    again = ingest_paths(list_docs(CORPUS), rules, repo_cfg)[1]
    assert [c.chunk_id for c in again] == [c.chunk_id for c in corpus_chunks]
    assert again == corpus_chunks


# ---- T-015b: GFM tables without leading pipes (F1) and fences (F2) ------------------


@pytest.mark.parametrize(
    "table",
    [
        "Name | Code\n---|---\nA | 1\nB | 2",
        "Name | Code |\n:--- | ---: |\nA | 1 |",
        "| Name | Code\n|:-:|---\n| A | 1",
        "a|b\n-|-\n1|2",
    ],
)
def test_pipeless_gfm_table_is_one_table_block(table: str) -> None:
    blocks = split_blocks(f"Intro text.\n{table}\n\nAfter.")
    assert [b.kind for b in blocks] == ["paragraph", "table", "paragraph"]
    assert blocks[1].text == table


def test_pipeless_table_over_budget_is_never_split() -> None:
    table = "Name | Code\n---|---\n" + "\n".join(f"Row{i} has text. More text | C{i}" for i in range(60))
    parts = pack_section(f"Lead in.\n\n{table}\n\nTail.", budget_tokens=100, overlap_tokens=16)
    holding = [p for p in parts if "Row0 has" in p]
    assert len(holding) == 1 and table in holding[0]
    assert sum("Row59 has" in p for p in parts) == 1


def test_pipe_line_without_delimiter_row_is_paragraph() -> None:
    assert [b.kind for b in split_blocks("a | b\nc | d")] == ["paragraph"]
    assert [b.kind for b in split_blocks("a | b\n\n---|---")] == ["paragraph", "paragraph"]


def test_pipeless_table_ends_at_line_without_pipe() -> None:
    blocks = split_blocks("x | y\n--|--\n1 | 2\nplain line")
    assert [(b.kind, b.text) for b in blocks] == [("table", "x | y\n--|--\n1 | 2"), ("paragraph", "plain line")]


@pytest.mark.parametrize(
    "code",
    [
        "~~~\n```\n## inner\n```\n~~~",
        "````\n```\ninner\n````",
        "```sh\n| a | b |\n|---|---|\n```",
    ],
)
def test_fence_matched_by_char_and_length(code: str) -> None:
    blocks = split_blocks(f"{code}\nafter")
    assert [(b.kind, b.text) for b in blocks] == [("code", code), ("paragraph", "after")]


def test_unclosed_fence_runs_to_end_of_section() -> None:
    blocks = split_blocks("Text.\n```\ncode\n\n- not a list")
    assert [b.kind for b in blocks] == ["paragraph", "code"]
    assert blocks[1].text.endswith("- not a list")


def test_adversarial_doc_chunks_without_error(repo_cfg: ChunkingConfig) -> None:
    body = "# Doc\n## C#\nName | Code\n---|---\nA | 1\n## C\n~~~\n```\n## inner\n```\n~~~\n"
    chunks = chunk_document(_doc(body), ROLES, repo_cfg)
    assert [c.section for c in chunks] == ["C#", "C"]
    assert "## inner" in chunks[1].text
