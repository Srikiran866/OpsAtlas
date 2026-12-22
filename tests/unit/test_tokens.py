from opsatlas.ingest.tokens import count_tokens


def test_empty_and_blank_are_zero() -> None:
    assert count_tokens("") == 0
    assert count_tokens("  \n\t ") == 0


def test_words_times_1_3_rounded() -> None:
    assert count_tokens("one two three") == 4  # 3.9
    assert count_tokens("a " * 10) == 13
    assert count_tokens("| a | b |") == 6  # 5 words (pipes count, like corpus_stats.json) * 1.3 = 6.5 -> 6
