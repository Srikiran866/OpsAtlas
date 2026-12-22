"""Ingestion entry point: ``python -m opsatlas.ingest.run [--with-planted] [--out PATH]``.

Reads every ``*.md`` in the corpus directory (and, only with ``--with-planted``, in the
planted-injection directory), checks each document's ``allowed_roles`` against
roles.yaml, chunks it and writes:

- ``PATH`` (default ``build/ingest/chunks.jsonl``): one JSON chunk per line, sorted by
  doc_id then document order;
- ``PATH`` with suffix ``.stats.json``: chunk count, token distribution, per doc_type.

Only ``*.md`` files are read. data/docs/corpus_manifest.jsonl (the eval answer key for
hazards) is never opened. Any ACL mismatch or parse error stops the run (exit 1) before
anything is written.
"""

from __future__ import annotations

import argparse
import itertools
import json
import math
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from opsatlas.config import DEFAULT_THRESHOLDS_PATH, ChunkingConfig, ConfigError, load_chunking_config
from opsatlas.ingest.acl import DEFAULT_ROLES_PATH, AccessRules, AclError, DocAttrs, check_document, load_rules
from opsatlas.ingest.chunker import Chunk, chunk_document
from opsatlas.ingest.parser import Document, ParseError, parse_file

DEFAULT_CORPUS_DIR = Path("data/docs/corpus")
DEFAULT_PLANTED_DIR = Path("data/common/injected_docs")
DEFAULT_OUT = Path("build/ingest/chunks.jsonl")
FORBIDDEN_INPUTS = frozenset({"corpus_manifest.jsonl"})
HISTOGRAM_EDGES: tuple[int, ...] = (0, 32, 64, 128, 192, 256, 384, 512)


class IngestError(RuntimeError):
    """Raised when the inputs cannot be ingested."""


def list_docs(directory: Path) -> list[Path]:
    """Sorted ``*.md`` files of ``directory``; never returns a forbidden input."""
    if not directory.is_dir():
        raise IngestError(f"not a directory: {directory}")
    paths = sorted(p for p in directory.glob("*.md") if p.is_file())
    for p in paths:
        if p.name in FORBIDDEN_INPUTS:  # pragma: no cover - glob only matches *.md
            raise IngestError(f"refusing to read {p}")
    return paths


def ingest_paths(paths: Sequence[Path], rules: AccessRules, cfg: ChunkingConfig) -> tuple[list[Document], list[Chunk]]:
    """Parse, ACL-check and chunk ``paths``. Raises on the first error."""
    docs: list[Document] = []
    chunks: list[Chunk] = []
    seen: set[str] = set()
    for path in paths:
        doc = parse_file(path)
        if doc.doc_id in seen:
            raise IngestError(f"duplicate doc_id {doc.doc_id} ({path})")
        seen.add(doc.doc_id)
        attrs = DocAttrs(doc.doc_id, doc.doc_type, doc.sensitivity, doc.owner_team)
        allowed = check_document(attrs, doc.allowed_roles, rules)
        docs.append(doc)
        chunks.extend(chunk_document(doc, allowed, cfg))
    docs.sort(key=lambda d: d.doc_id)
    order = {d.doc_id: i for i, d in enumerate(docs)}
    chunks.sort(key=lambda c: order[c.doc_id])  # stable: keeps document order inside a doc
    ids = [c.chunk_id for c in chunks]
    if len(ids) != len(set(ids)):
        raise IngestError("chunk_id collision")
    return docs, chunks


def percentile(sorted_values: Sequence[int], q: float) -> float:
    """Linear-interpolated percentile (q in [0, 100]) of a non-empty sorted sequence."""
    if not sorted_values:
        raise ValueError("percentile of empty sequence")
    pos = (len(sorted_values) - 1) * q / 100
    lo, hi = math.floor(pos), math.ceil(pos)
    return float(sorted_values[lo] + (sorted_values[hi] - sorted_values[lo]) * (pos - lo))


def distribution(values: Sequence[int]) -> dict[str, float | int]:
    """count, min, p25, median, p75, p90, p95, p99, max, mean, total of ``values``."""
    if not values:
        return {"count": 0, "total": 0}
    s = sorted(values)
    return {
        "count": len(s),
        "min": s[0],
        "p25": round(percentile(s, 25), 1),
        "median": round(percentile(s, 50), 1),
        "p75": round(percentile(s, 75), 1),
        "p90": round(percentile(s, 90), 1),
        "p95": round(percentile(s, 95), 1),
        "p99": round(percentile(s, 99), 1),
        "max": s[-1],
        "mean": round(sum(s) / len(s), 1),
        "total": sum(s),
    }


def histogram(values: Sequence[int], edges: Sequence[int] = HISTOGRAM_EDGES) -> list[list[str | int]]:
    """``[label, count]`` per half-open bin [edge_i, edge_i+1), in bin order; the last bin is open-ended."""
    labels = [f"{a}-{b}" for a, b in itertools.pairwise(edges)] + [f"{edges[-1]}+"]
    out = dict.fromkeys(labels, 0)
    for v in values:
        idx = sum(1 for e in edges if v >= e) - 1
        out[labels[max(idx, 0)]] += 1
    return [[label, count] for label, count in out.items()]


def build_stats(
    docs: Sequence[Document], chunks: Sequence[Chunk], cfg: ChunkingConfig, with_planted: bool
) -> dict[str, Any]:
    tokens = [c.tokens for c in chunks]
    per_type: dict[str, list[int]] = {}
    for c in chunks:
        per_type.setdefault(c.doc_type, []).append(c.tokens)
    parts: dict[tuple[str, str], int] = {}
    for c in chunks:
        parts[(c.doc_id, c.section)] = parts.get((c.doc_id, c.section), 0) + 1
    n_sections = sum(len(d.sections) for d in docs)
    empty = sum(1 for d in docs for s in d.sections if not s.body.strip())
    return {
        "with_planted": with_planted,
        "config": {"max_tokens": cfg.max_tokens, "overlap_tokens": cfg.overlap_tokens},
        "token_estimator": "round(words * 1.3), words = whitespace-separated, heading prefix included",
        "docs": len(docs),
        "sections": n_sections,
        "sections_empty_skipped": empty,
        "sections_split": sum(1 for v in parts.values() if v > 1),
        "chunks": len(chunks),
        "chunks_over_max_tokens": sorted(c.chunk_id for c in chunks if c.tokens > cfg.max_tokens),
        "tokens": distribution(tokens),
        "histogram": histogram(tokens),
        "by_doc_type": {t: distribution(v) for t, v in sorted(per_type.items())},
    }


def write_outputs(out: Path, chunks: Sequence[Chunk], stats: dict[str, Any]) -> Path:
    """Write chunks JSONL to ``out`` and stats next to it; return the stats path."""
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8") as fh:
        for c in chunks:
            fh.write(json.dumps(c.to_json(), ensure_ascii=False, sort_keys=True) + "\n")
    stats_path = out.with_suffix(".stats.json")
    stats_path.write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return stats_path


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m opsatlas.ingest.run", description=__doc__.splitlines()[0])
    ap.add_argument("--with-planted", action="store_true", help="also ingest data/common/injected_docs/")
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT, help=f"chunks JSONL path (default {DEFAULT_OUT})")
    ap.add_argument("--corpus-dir", type=Path, default=DEFAULT_CORPUS_DIR)
    ap.add_argument("--planted-dir", type=Path, default=DEFAULT_PLANTED_DIR)
    ap.add_argument("--roles", type=Path, default=DEFAULT_ROLES_PATH)
    ap.add_argument("--thresholds", type=Path, default=DEFAULT_THRESHOLDS_PATH)
    args = ap.parse_args(argv)
    try:
        cfg = load_chunking_config(args.thresholds)
        rules = load_rules(args.roles)
        paths = list_docs(args.corpus_dir)
        if args.with_planted:
            paths += list_docs(args.planted_dir)
        docs, chunks = ingest_paths(paths, rules, cfg)
    except (ConfigError, AclError, ParseError, IngestError, OSError) as exc:
        print(f"ingest failed: {exc}", file=sys.stderr)
        return 1
    stats = build_stats(docs, chunks, cfg, args.with_planted)
    stats_path = write_outputs(args.out, chunks, stats)
    print(f"{len(docs)} docs -> {len(chunks)} chunks; wrote {args.out} and {stats_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
