import pytest

from opsatlas.ingest.markdown import (
    Fence,
    atx_heading,
    is_delimiter_row,
    is_table_row,
    is_table_start,
    open_fence,
)


@pytest.mark.parametrize(
    ("line", "fence"),
    [
        ("```", Fence("`", 3)),
        ("````python", Fence("`", 4)),
        ("  ~~~ info `with` ticks", Fence("~", 3)),
        ("~~~~~", Fence("~", 5)),
    ],
)
def test_open_fence(line: str, fence: Fence) -> None:
    assert open_fence(line) == fence


@pytest.mark.parametrize("line", ["``", "~~", "```a`b", "text ```", "", "`~`"])
def test_not_a_fence(line: str) -> None:
    assert open_fence(line) is None


def test_fence_closes() -> None:
    f = Fence("`", 4)
    assert f.closes("````") and f.closes("  `````  ")
    assert not f.closes("```")
    assert not f.closes("~~~~")
    assert not f.closes("```` info")
    assert Fence("~", 3).closes("~~~")
    assert not Fence("~", 3).closes("```")


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("# T", (1, "T")),
        ("## C#", (2, "C#")),
        ("## A ##", (2, "A")),
        ("##\tTab", (2, "Tab")),
        ("   ## x", (2, "x")),
        ("### sub", None),
        ("    ## code", None),
        ("##A", None),
        ("## ", None),
        ("## ##", None),
        ("- ## dash", None),
    ],
)
def test_atx_heading(line: str, expected: tuple[int, str] | None) -> None:
    assert atx_heading(line) == expected


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("---|---", True),
        ("| --- | :-: |", True),
        (":--|--:", True),
        ("|---|", True),
        ("---", False),
        ("--- text | ---", False),
        ("a | b", False),
        ("|  |", False),
        ("", False),
    ],
)
def test_is_delimiter_row(line: str, expected: bool) -> None:
    assert is_delimiter_row(line) is expected


def test_is_table_start_and_row() -> None:
    assert is_table_start(["| a"], 0)
    assert is_table_start(["a | b", "--|--"], 0)
    assert not is_table_start(["a | b"], 0)
    assert not is_table_start(["a b", "--|--"], 0)
    assert is_table_row("1 | 2") and not is_table_row("plain") and not is_table_row("   ")
