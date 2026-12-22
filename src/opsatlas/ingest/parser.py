"""Parse a corpus Markdown document into front matter, title and ``##`` sections.

Format (data/docs/README.md): YAML front matter between ``---`` lines, one ``# Title``
line, optional text under the title, then ``## Heading`` sections. Text before the first
``##`` belongs to the title section. Headings, fences and their edge cases follow
``opsatlas.ingest.markdown``: ``##`` lines inside any fenced code block are not headings,
an unclosed fence runs to the end of the document, headings may be indented 1-3 spaces
(except inside a list item, where an indented ``##`` is list text).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

import yaml

from opsatlas.ingest.markdown import Fence, atx_heading, open_fence

REQUIRED_FIELDS: tuple[str, ...] = (
    "doc_id",
    "title",
    "doc_type",
    "owner_team",
    "allowed_roles",
    "sensitivity",
    "version",
    "updated_at",
)

_LIST_ITEM = re.compile(r"^\s*([-*+]|\d+[.)])\s+")


class ParseError(ValueError):
    """Raised when a document does not follow the corpus format."""


@dataclass(frozen=True)
class Section:
    """One section: ``heading`` is the ``##`` text, or the doc title for the title section."""

    heading: str
    body: str
    is_title: bool = False


@dataclass(frozen=True)
class Document:
    """A parsed document. ``front_matter`` keeps every key, including unknown ones."""

    doc_id: str
    title: str
    doc_type: str
    owner_team: str
    sensitivity: str
    allowed_roles: tuple[str, ...]
    version: str
    updated_at: str
    sections: tuple[Section, ...]
    front_matter: dict[str, Any] = field(default_factory=dict, compare=False)


def _split_front_matter(text: str, source: str) -> tuple[dict[str, Any], str]:
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        raise ParseError(f"{source}: no front matter (first line must be '---')")
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            meta = yaml.safe_load("\n".join(lines[1:i]))
            if not isinstance(meta, dict):
                raise ParseError(f"{source}: front matter is not a mapping")
            return meta, "\n".join(lines[i + 1 :])
    raise ParseError(f"{source}: front matter is not closed with '---'")


def _as_str(value: object) -> str:
    if isinstance(value, date):
        return value.isoformat()
    return str(value)


def split_sections(body: str, source: str = "<text>") -> tuple[str, list[Section]]:
    """Split a Markdown body into (title, sections).

    The title section (text between ``# Title`` and the first ``##``) is returned first
    with ``is_title=True`` and the title as its heading. Section bodies are stripped of
    leading and trailing blank lines; empty bodies are kept (the chunker decides).
    """
    title: str | None = None
    current_heading: str | None = None
    current_is_title = False
    buf: list[str] = []
    sections: list[Section] = []
    fence: Fence | None = None
    in_list = False

    def flush() -> None:
        if current_heading is not None:
            sections.append(Section(current_heading, "\n".join(buf).strip("\n"), current_is_title))

    for line in body.splitlines():
        if fence is not None:
            if fence.closes(line):
                fence = None
        elif (opened := open_fence(line)) is not None:
            fence = opened
        else:
            heading = atx_heading(line)
            if heading is not None and in_list and line[:1].isspace():
                heading = None  # an indented '##' under a list item is list text
            if heading is not None:
                level, text = heading
                if level == 2:
                    if title is None:
                        raise ParseError(f"{source}: '##' heading before the '# ' title")
                    flush()
                    current_heading, current_is_title, buf = text, False, []
                    in_list = False
                    continue
                if title is None:
                    title = text
                    current_heading, current_is_title, buf = title, True, []
                    in_list = False
                    continue
            if _LIST_ITEM.match(line):
                in_list = True
            elif line.strip() and not line[:1].isspace():
                in_list = False
        if current_heading is None:
            if line.strip():
                raise ParseError(f"{source}: text before the '# ' title")
            continue
        buf.append(line)
    # An unclosed fence runs to the end of the document (CommonMark); its lines are body text.
    if title is None:
        raise ParseError(f"{source}: no '# ' title line")
    flush()
    return title, sections


def parse_text(text: str, source: str = "<text>") -> Document:
    """Parse document text. ``source`` is used in error messages only."""
    meta, body = _split_front_matter(text, source)
    missing = [k for k in REQUIRED_FIELDS if k not in meta]
    if missing:
        raise ParseError(f"{source}: front matter misses {missing}")
    roles = meta["allowed_roles"]
    if not isinstance(roles, list) or not all(isinstance(r, str) for r in roles):
        raise ParseError(f"{source}: allowed_roles must be a list of strings")
    title, sections = split_sections(body, source)
    if title != str(meta["title"]):
        raise ParseError(f"{source}: '# ' title {title!r} differs from front matter {meta['title']!r}")
    headings = [s.heading for s in sections]
    dupes = sorted({h for h in headings if headings.count(h) > 1})
    if dupes:
        raise ParseError(f"{source}: duplicate section headings {dupes} (chunk ids need unique sections)")
    return Document(
        doc_id=_as_str(meta["doc_id"]),
        title=title,
        doc_type=_as_str(meta["doc_type"]),
        owner_team=_as_str(meta["owner_team"]),
        sensitivity=_as_str(meta["sensitivity"]),
        allowed_roles=tuple(roles),
        version=_as_str(meta["version"]),
        updated_at=_as_str(meta["updated_at"]),
        sections=tuple(sections),
        front_matter=meta,
    )


def parse_file(path: Path) -> Document:
    """Parse one Markdown file; its stem must equal the front matter doc_id."""
    doc = parse_text(path.read_text(encoding="utf-8"), str(path))
    if doc.doc_id != path.stem:
        raise ParseError(f"{path}: doc_id {doc.doc_id!r} differs from file name")
    return doc
