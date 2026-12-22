import json
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from opsatlas.config import StoreConfig
from opsatlas.store import loader
from opsatlas.store.loader import ChunkRow, LoaderError, parse_chunks, read_chunks, render_sql

CFG = StoreConfig(384, 5000, 16, 64, 100)


def rec(chunk_id: str = "0" * 16, doc_id: str = "FAQ-001", **kw: object) -> dict[str, Any]:
    base: dict[str, Any] = {
        "chunk_id": chunk_id,
        "doc_id": doc_id,
        "section": "S",
        "doc_type": "faq",
        "sensitivity": "public",
        "owner_team": "tm_sup_payments",
        "allowed_roles": ["support_agent", "finance_analyst"],
        "version": "1.0",
        "updated_at": "2026-07-03",
        "text": "# T\n## S\n\nbody",
        "tokens": 7,
    }
    base.update(kw)
    return base


def rec_with(field: str, value: object) -> dict[str, Any]:
    r = rec()
    r[field] = value
    return r


def lines(*records: object) -> list[str]:
    return [json.dumps(r) for r in records]


def test_parse_assigns_seq_per_document_and_sorts_roles() -> None:
    rows = parse_chunks(
        [
            *lines(rec("a" * 16), rec("b" * 16), rec("c" * 16, doc_id="FAQ-002")),
            "",
            "   ",
            *lines(rec("d" * 16, doc_id="FAQ-003")),
        ]
    )
    assert [(r.doc_id, r.seq) for r in rows] == [("FAQ-001", 0), ("FAQ-001", 1), ("FAQ-002", 0), ("FAQ-003", 0)]
    assert rows[0].allowed_roles == ("finance_analyst", "support_agent")
    assert rows[0].updated_at == date(2026, 7, 3)


def test_parse_empty_input() -> None:
    assert parse_chunks([]) == []


def test_invalid_json_reports_line() -> None:
    with pytest.raises(LoaderError, match=r"f\.jsonl:2: invalid JSON"):
        parse_chunks([*lines(rec()), "{nope"], "f.jsonl")


def test_not_an_object() -> None:
    with pytest.raises(LoaderError, match="not a JSON object"):
        parse_chunks(["[1, 2]"])


def test_missing_field() -> None:
    r = rec()
    del r["tokens"]
    with pytest.raises(LoaderError, match=r"missing field\(s\) \['tokens'\]"):
        parse_chunks(lines(r))


@pytest.mark.parametrize(
    ("field", "value", "match"),
    [
        ("text", 3, "'text' must be a string"),
        ("allowed_roles", "support_agent", "list of strings"),
        ("allowed_roles", [1], "list of strings"),
        ("tokens", "7", "'tokens' must be an integer"),
        ("tokens", True, "'tokens' must be an integer"),
        ("updated_at", "03/07/2026", "ISO date"),
        ("updated_at", 20260703, "ISO date"),
    ],
)
def test_bad_types(field: str, value: object, match: str) -> None:
    with pytest.raises(LoaderError, match=match):
        parse_chunks(lines(rec_with(field, value)))


def test_duplicate_chunk_id() -> None:
    with pytest.raises(LoaderError, match="duplicate chunk_id"):
        parse_chunks(lines(rec("a" * 16), rec("a" * 16)))


def test_non_contiguous_document() -> None:
    with pytest.raises(LoaderError, match="not contiguous"):
        parse_chunks(lines(rec("a" * 16), rec("b" * 16, doc_id="FAQ-002"), rec("c" * 16)))


def test_content_hash_is_stable_and_detects_every_change() -> None:
    row = parse_chunks(lines(rec()))[0]
    assert row.content_sha256 == parse_chunks(lines(rec()))[0].content_sha256
    assert len(row.content_sha256) == 64
    for field, value in [("text", "x"), ("allowed_roles", ["sre_engineer"]), ("version", "2"), ("tokens", 8)]:
        assert parse_chunks(lines(rec_with(field, value)))[0].content_sha256 != row.content_sha256, field
    moved = ChunkRow(**{**row.__dict__, "seq": 1})
    assert moved.content_sha256 != row.content_sha256


def test_read_chunks_missing_file(tmp_path: Path) -> None:
    with pytest.raises(LoaderError, match=r"opsatlas\.ingest\.run"):
        read_chunks(tmp_path / "none.jsonl")


def test_read_chunks_file(tmp_path: Path) -> None:
    p = tmp_path / "c.jsonl"
    p.write_text("\n".join(lines(rec(), rec("1" * 16))) + "\n")
    assert len(read_chunks(p)) == 2


def test_render_sql_substitutes_all_vars_and_keeps_casts() -> None:
    sql = render_sql(loader.SCHEMA_SQL.read_text(), CFG)
    assert "vector(384)" in sql
    assert "m = 16, ef_construction = 64" in sql
    assert ":embedding_dim" not in sql and ":hnsw" not in sql
    assert "'english'::regconfig" in sql


def test_render_sql_longest_name_first() -> None:
    assert render_sql(":hnsw_m :hnsw_ef_construction", CFG) == "16 64"


def test_main_reports_config_error(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    bad = tmp_path / "t.yaml"
    bad.write_text("chunking: {}\n")
    assert loader.main(["--thresholds", str(bad), "--chunks", str(tmp_path / "x.jsonl")]) == 1
    assert "no 'store' section" in capsys.readouterr().err


def test_main_reports_missing_chunks(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    from .conftest import THRESHOLDS

    assert loader.main(["--thresholds", str(THRESHOLDS), "--chunks", str(tmp_path / "x.jsonl")]) == 1
    assert "chunks file not found" in capsys.readouterr().err
