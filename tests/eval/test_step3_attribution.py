"""eval/step3_attribution.py prompt-variant check against the product system prompt (review test-step3-r3)."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from eval import step3_attribution as A  # noqa: E402

PROMPT = (ROOT / "src/opsatlas/sql/prompts/system.txt").read_text(encoding="utf-8")


def test_production_prompt_is_bakeoff_wording() -> None:
    """r2 F4 revert (784a6be): the product prompt carries the bake-off line, not the 98831e7 lines."""
    assert A.OLD_LINES in PROMPT and A.NEW_LINES not in PROMPT


def test_variants_swap_only_the_cannot_answer_lines() -> None:
    old, new = A.system_variant(PROMPT, old=True), A.system_variant(PROMPT, old=False)
    assert old == PROMPT
    assert A.NEW_LINES in new and A.OLD_LINES not in new
    assert new.replace(A.NEW_LINES, A.OLD_LINES) == PROMPT
    assert A.system_variant(new, old=True) == PROMPT


def test_variant_refuses_unknown_prompt() -> None:
    with pytest.raises(ValueError):
        A.system_variant("no such lines\n", old=True)
    with pytest.raises(ValueError):
        A.system_variant(A.OLD_LINES + A.NEW_LINES, old=True)
