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
        ("# T\n```\nopen\n", "unclosed"),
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
