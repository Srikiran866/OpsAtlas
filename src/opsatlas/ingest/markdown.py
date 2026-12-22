"""Line-level Markdown recognisers shared by the parser and the chunker.

Only the constructs the ingest pipeline needs, following CommonMark / GFM where it matters:

- Fenced code (CommonMark 4.5): an opening fence is 3+ backticks or 3+ tildes; a backtick
  fence's info string may not contain a backtick. The fence closes only on a line of the
  same character, at least as long as the opener, with nothing but whitespace after it.
  Indentation is accepted at any depth (fences inside list items), which is more lenient
  than CommonMark's 0-3 spaces and errs on the side of treating text as code.
- ATX headings (CommonMark 4.2): 0-3 spaces of indentation, ``#`` or ``##``, then at least
  one space or tab. An optional closing ``#`` sequence counts only when preceded by a space
  or tab, so ``## C#`` is the heading ``C#``.
- GFM tables: a header line containing ``|`` followed by a delimiter row (cells of
  ``:?-+:?`` separated by ``|``), with or without leading and trailing pipes. A line that
  starts with ``|`` is also treated as a table line (legacy rule of ADR 0001).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_FENCE_OPEN = re.compile(r"^\s*(?P<fence>`{3,}|~{3,})(?P<info>.*)$")
_FENCE_CLOSE = re.compile(r"^\s*(?P<fence>`{3,}|~{3,})\s*$")
_ATX = re.compile(r"^ {0,3}(?P<level>#{1,2})[ \t]+(?P<text>.*?)(?:[ \t]+#+)?[ \t]*$")
_DELIM_CELL = re.compile(r"^\s*:?-+:?\s*$")


@dataclass(frozen=True)
class Fence:
    """An open code fence: its character (`` ` `` or ``~``) and length."""

    char: str
    length: int

    def closes(self, line: str) -> bool:
        """True if ``line`` closes this fence (same char, at least as long, no info)."""
        m = _FENCE_CLOSE.match(line)
        if not m:
            return False
        run = m.group("fence")
        return run[0] == self.char and len(run) >= self.length


def open_fence(line: str) -> Fence | None:
    """Return the fence ``line`` opens, or None if it is not an opening fence."""
    m = _FENCE_OPEN.match(line)
    if not m:
        return None
    run = m.group("fence")
    if run[0] == "`" and "`" in m.group("info"):
        return None
    return Fence(run[0], len(run))


def atx_heading(line: str) -> tuple[int, str] | None:
    """Return (level, text) for a ``#`` or ``##`` heading line, else None.

    Empty heading text (``## `` or ``## ##``) is not a heading for the corpus format.
    """
    m = _ATX.match(line)
    if not m:
        return None
    text = m.group("text").strip()
    if not text.strip("#"):  # '## ' or '## ##': an empty heading (closing sequence only)
        return None
    return len(m.group("level")), text


def is_delimiter_row(line: str) -> bool:
    """True for a GFM table delimiter row such as ``---|:--:`` or ``| --- | --- |``."""
    s = line.strip()
    if "|" not in s or "-" not in s:
        return False
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|"):
        s = s[:-1]
    return all(_DELIM_CELL.match(cell) for cell in s.split("|"))


def is_table_start(lines: list[str], i: int) -> bool:
    """True if ``lines[i]`` starts a table: a ``|``-led line, or a header line with a
    ``|`` directly followed by a delimiter row (GFM, leading pipe optional)."""
    line = lines[i]
    if line.lstrip().startswith("|"):
        return True
    return "|" in line and i + 1 < len(lines) and is_delimiter_row(lines[i + 1])


def is_table_row(line: str) -> bool:
    """True if ``line`` continues a table: non-blank and contains ``|``."""
    return bool(line.strip()) and "|" in line
