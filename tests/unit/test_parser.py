from pathlib import Path

import pytest

from opsatlas.ingest.parser import ParseError, parse_file, parse_text, split_sections

from .conftest import CORPUS

FM = """---
doc_id: X-001
title: "T"
doc_type: faq
owner_team: tm_sup_payments
allowed_roles: [support_agent]
sensitivity: internal
version: "1.0"
updated_at: 2026-01-02
---
"""


def test_title_section_and_sections() -> None:
    doc = parse_text(FM + "\n# T\n\nIntro line.\n\n## A\nbody a\n\n## B\n\nbody b\n")
    assert [(s.heading, s.body, s.is_title) for s in doc.sections] == [
        ("T", "Intro line.", True),
        ("A", "body a", False),
        ("B", "body b", False),
    ]
    assert doc.updated_at == "2026-01-02"  # unquoted YAML date becomes ISO string
    assert doc.version == "1.0"
    assert doc.allowed_roles == ("support_agent",)


def test_empty_title_section_is_kept_with_empty_body() -> None:
    _, sections = split_sections("# T\n## A\nx\n")
    assert sections[0].is_title and sections[0].body == ""


def test_h2_inside_code_fence_is_not_a_heading() -> None:
    _, sections = split_sections("# T\n## A\n```\n## not a heading\n```\n")
    assert [s.heading for s in sections] == ["T", "A"]
    assert "## not a heading" in sections[1].body


def test_h3_stays_in_section() -> None:
    _, sections = split_sections("# T\n## A\n### sub\ntext\n")
    assert len(sections) == 2 and "### sub" in sections[1].body


@pytest.mark.parametrize(
    ("body", "msg"),
    [
        ("## A\n# T\n", "before the '# ' title"),
        ("text\n# T\n", "text before"),
        ("## only\n", "before the '# ' title"),
        ("no title at all\n", "text before"),
        ("", "no '# ' title"),
    ],
)
def test_split_sections_errors(body: str, msg: str) -> None:
    with pytest.raises(ParseError, match=msg):
        split_sections(body)


def test_front_matter_errors() -> None:
    with pytest.raises(ParseError, match="no front matter"):
        parse_text("# T\n")
    with pytest.raises(ParseError, match="not closed"):
        parse_text("---\ndoc_id: x\n# T\n")
    with pytest.raises(ParseError, match="not a mapping"):
        parse_text("---\n- a\n---\n# T\n")
    with pytest.raises(ParseError, match="misses"):
        parse_text("---\ndoc_id: x\n---\n# T\n")
    with pytest.raises(ParseError, match="allowed_roles"):
        parse_text(FM.replace("[support_agent]", "support_agent") + "# T\n")


def test_title_mismatch_and_duplicate_headings() -> None:
    with pytest.raises(ParseError, match="differs from front matter"):
        parse_text(FM + "# Other\n## A\nx\n")
    with pytest.raises(ParseError, match="duplicate"):
        parse_text(FM + "# T\n## A\nx\n## A\ny\n")
    with pytest.raises(ParseError, match="duplicate"):
        parse_text(FM + "# T\n## T\nx\n")  # a ## equal to the title would collide with the title section


def test_doc_id_must_match_file_name(tmp_path: Path) -> None:
    p = tmp_path / "X-002.md"
    p.write_text(FM + "# T\n## A\nx\n")
    with pytest.raises(ParseError, match="differs from file name"):
        parse_file(p)
    good = tmp_path / "X-001.md"
    good.write_text(FM + "# T\n## A\nx\n")
    assert parse_file(good).doc_id == "X-001"


def test_whole_corpus_parses_into_693_h2_sections() -> None:
    docs = [parse_file(p) for p in sorted(CORPUS.glob("*.md"))]
    assert len(docs) == 150
    assert sum(1 for d in docs for s in d.sections if not s.is_title) == 693
    assert all(d.sections[0].is_title for d in docs)


# ---- T-015b: fences (F2) and headings (F3) ------------------------------------------


def test_unclosed_fence_runs_to_end_of_document() -> None:
    _, sections = split_sections("# T\n## A\n```\nopen\n## B\nstill code\n")
    assert [s.heading for s in sections] == ["T", "A"]
    assert sections[1].body == "```\nopen\n## B\nstill code"


@pytest.mark.parametrize(
    "body",
    [
        "# T\n## A\n~~~\n```\n## inner\n```\n~~~\n",  # backticks inside a tilde fence
        "# T\n## A\n````\n```\n## inner\n````\n",  # shorter fence inside a longer one
        "# T\n## A\n```python\n## inner\n```\n",  # info string on the opener
        "# T\n## A\n```\n```not-a-closer\n## inner\n```\n",  # closer may not carry text
        "# T\n## A\n~~~~\n## inner\n~~~~~\n",  # longer closer closes
    ],
)
def test_h2_inside_any_fence_is_not_a_heading(body: str) -> None:
    _, sections = split_sections(body)
    assert [s.heading for s in sections] == ["T", "A"]
    assert "## inner" in sections[1].body


def test_fence_closes_and_headings_resume() -> None:
    _, sections = split_sections("# T\n## A\n~~~\n## x\n~~~\n## B\ny\n")
    assert [s.heading for s in sections] == ["T", "A", "B"]


def test_inline_triple_backticks_are_not_a_fence() -> None:
    _, sections = split_sections("# T\n## A\n```code``` inline\n## B\ny\n")
    assert [s.heading for s in sections] == ["T", "A", "B"]


@pytest.mark.parametrize(
    ("line", "heading"),
    [
        ("## C#", "C#"),
        ("## F# notes", "F# notes"),
        ("## A ##", "A"),
        ("## A #####   ", "A"),
        ("## A\t#", "A"),
        (" ## One space", "One space"),
        ("   ## Three spaces", "Three spaces"),
    ],
)
def test_heading_text_edge_cases(line: str, heading: str) -> None:
    _, sections = split_sections(f"# T\n{line}\nbody\n")
    assert sections[-1].heading == heading
    assert sections[-1].body == "body"


def test_c_sharp_next_to_c_is_not_a_duplicate() -> None:
    doc = parse_text(FM + "# T\n## C#\nx\n## C\ny\n")
    assert [s.heading for s in doc.sections] == ["T", "C#", "C"]


@pytest.mark.parametrize(
    "line",
    ["    ## four spaces", "##A", "## ", "## ##", "\t## tab"],
)
def test_not_headings(line: str) -> None:
    _, sections = split_sections(f"# T\n## A\n{line}\n")
    assert [s.heading for s in sections] == ["T", "A"]


def test_indented_h2_in_list_item_is_list_text() -> None:
    _, sections = split_sections("# T\n## A\n- item\n  ## nested\n- ## dash\n\n  ## still item\n")
    assert [s.heading for s in sections] == ["T", "A"]


def test_indented_h2_after_list_ends_is_heading() -> None:
    _, sections = split_sections("# T\n## A\n- item\nplain text\n  ## B\nbody\n")
    assert [s.heading for s in sections] == ["T", "A", "B"]


def test_indented_title_is_recognised() -> None:
    title, sections = split_sections("  # T\n## A\nx\n")
    assert title == "T" and sections[0].is_title
