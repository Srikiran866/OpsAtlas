"""Approximate token counting.

tokens = round(whitespace-separated words * 1.3)

This is the same estimator the corpus statistics use (data/docs/corpus_stats.json,
``tokens_words_x1_3``), so chunk sizes are directly comparable with the measured
section-length distribution. It is an approximation of WordPiece/BPE counts; the real
tokenizer of the chosen embedding model is measured in T-017.
"""

from __future__ import annotations

import re

_WORD = re.compile(r"\S+")
TOKENS_PER_WORD = 1.3


def count_tokens(text: str) -> int:
    """Return the approximate token count of ``text`` (0 for empty or blank text)."""
    return round(len(_WORD.findall(text)) * TOKENS_PER_WORD)
