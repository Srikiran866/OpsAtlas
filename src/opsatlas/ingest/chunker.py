"""Structure-aware chunking (ADR 0001).

1. One chunk per ``##`` section; the title section (text under ``#`` before the first
   ``##``) is a section too. Sections with an empty body produce no chunk.
2. A section is cut into blocks: table (GFM, leading pipe optional), fenced code
   (closed only by the same fence character and at least the same length; an unclosed
   fence runs to the end of the section), list (with nested items and continuation
   lines), paragraph. A paragraph ending in ':' directly before a list is
   kept with that list.
3. Sections that fit ``max_tokens`` stay whole. Longer sections are packed greedily
   block by block. Tables and code blocks are atomic: never split, even when a single
   table is larger than ``max_tokens`` (the chunk is then over-long by design). An
   over-long list is split only between top-level items; an over-long paragraph only
   between sentences.
4. Each later part of a split section starts with up to ``overlap_tokens`` of trailing
   prose (whole paragraphs or sentences) from the previous part. Tables and lists are
   never repeated as overlap.
5. Every chunk text starts with ``# <title>`` and ``## <section>`` so it is
   self-describing for retrieval; the heading line counts toward ``tokens``.

Chunk ids are ``sha256(doc_id \\x1f section \\x1f part_index)[:16]``: stable across runs
and independent of other documents or sections.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import asdict, dataclass
from typing import Any, Literal

from opsatlas.config import ChunkingConfig
from opsatlas.ingest.markdown import is_table_row, is_table_start, open_fence
from opsatlas.ingest.parser import Document, Section
from opsatlas.ingest.tokens import TOKENS_PER_WORD, count_tokens

BlockKind = Literal["paragraph", "table", "code", "list"]

_LIST_ITEM = re.compile(r"^(\s*)([-*+]|\d+[.)])\s+")
_TOP_ITEM = re.compile(r"^([-*+]|\d+[.)])\s+")
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=\S)")
_WORD = re.compile(r"\S+")


@dataclass(frozen=True)
class Block:
    kind: BlockKind
    text: str
    group: int  # pieces of one source paragraph share a group and are re-joined with a space

    @property
    def words(self) -> int:
        return len(_WORD.findall(self.text))


@dataclass(frozen=True)
class Chunk:
    chunk_id: str
    doc_id: str
    section: str
    doc_type: str
    sensitivity: str
    owner_team: str
    allowed_roles: tuple[str, ...]
    version: str
    updated_at: str
    text: str
    tokens: int

    def to_json(self) -> dict[str, Any]:
        d = asdict(self)
        d["allowed_roles"] = list(self.allowed_roles)
        return d


def make_chunk_id(doc_id: str, section: str, index: int) -> str:
    """Stable id from doc id, section heading and part index within the section."""
    key = f"{doc_id}\x1f{section}\x1f{index}".encode()
    return hashlib.sha256(key).hexdigest()[:16]


def split_blocks(body: str) -> list[Block]:
    """Cut a section body into structural blocks (see module docstring)."""
    lines = body.splitlines()
    blocks: list[Block] = []
    i, n = 0, len(lines)
    while i < n:
        line = lines[i]
        if not line.strip():
            i += 1
            continue
        start = i
        kind: BlockKind
        fence = open_fence(line)
        if fence is not None:
            kind = "code"
            i += 1
            while i < n and not fence.closes(lines[i]):
                i += 1
            i = min(i + 1, n)  # include the closing fence; an unclosed fence runs to the end
        elif is_table_start(lines, i):
            kind = "table"
            i += 1
            while i < n and is_table_row(lines[i]) and open_fence(lines[i]) is None:
                i += 1
        elif _LIST_ITEM.match(line):
            kind = "list"
            i += 1
            while i < n:
                cur = lines[i]
                if cur.strip() and (_LIST_ITEM.match(cur) or cur[:1].isspace()):
                    i += 1
                    continue
                if not cur.strip():
                    j = i
                    while j < n and not lines[j].strip():
                        j += 1
                    if j < n and (_LIST_ITEM.match(lines[j]) or lines[j][:1].isspace()):
                        i = j
                        continue
                break
        else:
            kind = "paragraph"
            i += 1
            while i < n:
                cur = lines[i]
                if not cur.strip() or open_fence(cur) or is_table_start(lines, i) or _LIST_ITEM.match(cur):
                    break
                i += 1
        text = "\n".join(lines[start:i]).rstrip()
        blocks.append(Block(kind, text, len(blocks)))
    return _bind_list_intros(blocks)


def _bind_list_intros(blocks: list[Block]) -> list[Block]:
    """Merge a paragraph ending in ':' into the list that directly follows it."""
    out: list[Block] = []
    for b in blocks:
        if b.kind == "list" and out and out[-1].kind == "paragraph" and out[-1].text.endswith(":"):
            intro = out.pop()
            b = Block("list", f"{intro.text}\n{b.text}", intro.group)
        out.append(b)
    return [Block(b.kind, b.text, i) for i, b in enumerate(out)]


def _split_list(block: Block, budget_words: int) -> list[Block]:
    """Split a list between top-level items into pieces of at most ``budget_words``."""
    items: list[list[str]] = []
    for line in block.text.splitlines():
        if not items or _TOP_ITEM.match(line):
            items.append([line])
        else:
            items[-1].append(line)
    pieces: list[Block] = []
    cur: list[str] = []
    for item in items:
        candidate = cur + item
        if cur and len(_WORD.findall("\n".join(candidate))) > budget_words:
            pieces.append(Block("list", "\n".join(cur), block.group))
            cur = list(item)
        else:
            cur = candidate
    if cur:
        pieces.append(Block("list", "\n".join(cur), block.group))
    return pieces


def _split_paragraph(block: Block) -> list[Block]:
    sentences = _SENTENCE_END.split(block.text.replace("\n", " "))
    return [Block("paragraph", s, block.group) for s in sentences if s.strip()]


def _refine(blocks: list[Block], budget_words: int) -> list[Block]:
    """Break over-budget lists and paragraphs into smaller pieces; keep tables/code."""
    out: list[Block] = []
    for b in blocks:
        if b.words <= budget_words or b.kind in ("table", "code"):
            out.append(b)
        elif b.kind == "list":
            out.extend(_split_list(b, budget_words))
        else:
            out.extend(_split_paragraph(b))
    return out


def _overlap(prev: list[Block], limit_words: int) -> list[Block]:
    """Trailing prose of ``prev`` with at most ``limit_words`` words."""
    taken: list[Block] = []
    left = limit_words
    for b in reversed(prev):
        if b.kind != "paragraph" or left <= 0:
            break
        if b.words <= left:
            taken.insert(0, b)
            left -= b.words
            continue
        tail: list[Block] = []
        for s in reversed(_split_paragraph(b)):
            if s.words > left:
                break
            tail.insert(0, s)
            left -= s.words
        taken = tail + taken
        break
    return taken


def _join(blocks: list[Block]) -> str:
    parts: list[str] = []
    prev_group: int | None = None
    for b in blocks:
        if parts and b.group == prev_group and b.kind == "paragraph":
            parts[-1] = f"{parts[-1]} {b.text}"
        else:
            parts.append(b.text)
        prev_group = b.group
    return "\n\n".join(parts)


def pack_section(body: str, budget_tokens: int, overlap_tokens: int) -> list[str]:
    """Return the body texts of the parts of one section (without heading prefix)."""
    if not body.strip():
        return []
    if count_tokens(body) <= budget_tokens:
        return [body.strip()]
    budget_words = max(1, int(budget_tokens / TOKENS_PER_WORD))
    overlap_words = int(overlap_tokens / TOKENS_PER_WORD)
    blocks = _refine(split_blocks(body), budget_words)
    parts: list[list[Block]] = []
    cur: list[Block] = []
    cur_words = 0
    for b in blocks:
        if cur and cur_words + b.words > budget_words:
            parts.append(cur)
            cur = _overlap(cur, min(overlap_words, budget_words - b.words))
            cur_words = sum(x.words for x in cur)
        cur.append(b)
        cur_words += b.words
    if cur:
        parts.append(cur)
    return [_join(p) for p in parts]


def heading_prefix(doc: Document, section: Section) -> str:
    if section.is_title:
        return f"# {doc.title}"
    return f"# {doc.title}\n## {section.heading}"


def chunk_document(doc: Document, allowed_roles: tuple[str, ...], cfg: ChunkingConfig) -> list[Chunk]:
    """Chunk one parsed document. ``allowed_roles`` must come from opsatlas.ingest.acl."""
    chunks: list[Chunk] = []
    for section in doc.sections:
        prefix = heading_prefix(doc, section)
        budget = max(1, cfg.max_tokens - count_tokens(prefix))
        for index, body in enumerate(pack_section(section.body, budget, cfg.overlap_tokens)):
            text = f"{prefix}\n\n{body}"
            chunks.append(
                Chunk(
                    chunk_id=make_chunk_id(doc.doc_id, section.heading, index),
                    doc_id=doc.doc_id,
                    section=section.heading,
                    doc_type=doc.doc_type,
                    sensitivity=doc.sensitivity,
                    owner_team=doc.owner_team,
                    allowed_roles=allowed_roles,
                    version=doc.version,
                    updated_at=doc.updated_at,
                    text=text,
                    tokens=count_tokens(text),
                )
            )
    return chunks
