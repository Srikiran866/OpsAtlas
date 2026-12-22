"""opsatlas.sql.predict helpers (bake-off runner): RSS sampling, prediction rows, summary."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path

import pytest

from opsatlas.sql import predict
from opsatlas.sql.tool import Attempt, ToolResult, ToolStatus


def _proc(tmp_path: Path, pid: int, comm: str, rss_kb: int | None) -> None:
    d = tmp_path / str(pid)
    d.mkdir()
    (d / "comm").write_text(comm + "\n", encoding="utf-8")
    status = "Name:\tx\n" + (f"VmRSS:\t{rss_kb} kB\n" if rss_kb is not None else "")
    (d / "status").write_text(status, encoding="utf-8")


def test_process_rss_sums_matching_processes(tmp_path: Path) -> None:
    _proc(tmp_path, 1, "ollama", 1024)
    _proc(tmp_path, 2, "llama-server", 2048)
    _proc(tmp_path, 3, "python3", 999_999)
    _proc(tmp_path, 4, "ollama", None)  # kernel thread style: no VmRSS
    (tmp_path / "5").mkdir()  # vanished process: no files
    (tmp_path / "self").mkdir()
    assert predict.process_rss_mb(predict.OLLAMA_PROCESSES, tmp_path) == pytest.approx(3.0)
    assert predict.process_rss_mb(frozenset({"nothing"}), tmp_path) == 0.0


def test_peak_sampler_records_a_maximum(monkeypatch: pytest.MonkeyPatch) -> None:
    values = iter([5.0, 9.0, 3.0] + [0.0] * 10_000)
    monkeypatch.setattr(predict, "process_rss_mb", lambda names, proc=predict.PROC: next(values))
    with predict.PeakSampler(frozenset({"x"}), interval_s=0.001) as s:
        while s.peak_mb < 9.0:
            pass
    assert s.peak_mb == 9.0


def _result(status: ToolStatus, rows: tuple[tuple[object, ...], ...] = ()) -> ToolResult:
    a = Attempt(1, "executed", prompt_tokens=100, completion_tokens=20, eval_ms=1000.0, llm_ms=1500.0)
    return ToolResult(
        status, "q", "sa_pay_01", "support_agent", ("tickets",), (a,), sql="SELECT 1", columns=("a", "b", "c"),
        rows=rows, total_ms=2000.0, model="m:1", timings={"link_ms": 1.0},
    )  # fmt: skip


def test_prediction_row_is_json_serialisable() -> None:
    when = datetime(2026, 1, 2, 3, 4, tzinfo=UTC)
    res = _result(ToolStatus.OK, ((Decimal("1.50"), date(2026, 1, 2), when),))
    row = predict.prediction_row({"id": "SQL-001"}, res)
    assert row["result"]["rows"] == [[1.5, "2026-01-02", when.isoformat()]]
    assert row["status"] == "ok" and row["refusal"] is False and row["attempts"][0]["completion_tokens"] == 20
    json.dumps(row)
    refusal = predict.prediction_row({"id": "SQL-014"}, _result(ToolStatus.CANNOT_ANSWER))
    assert refusal["refusal"] is True and "error" in refusal["result"]


def test_summarise() -> None:
    rows = [predict.prediction_row({"id": str(i)}, _result(ToolStatus.OK)) for i in range(3)]
    rows[0]["total_ms"] = 1000.0
    s = predict.summarise(rows, model="m:1", digest="d", peak_rss_mb=12.5)
    assert s["items"] == 3 and s["status_counts"] == {"ok": 3}
    assert s["latency_ms_p50"] == 2000.0 and s["latency_ms_p95"] == 2000.0
    assert s["latency_ms_mean"] == pytest.approx(5000 / 3)
    assert s["gen_tokens_per_s"] == pytest.approx(20.0) and s["peak_ollama_rss_mb"] == 12.5
    empty = predict.summarise([], model="m", digest="d", peak_rss_mb=0.0)
    assert empty["items"] == 0 and empty["latency_ms_p95"] == 0.0 and empty["gen_tokens_per_s"] == 0.0


def test_unknown_ids_are_rejected(tmp_path: Path) -> None:
    items = tmp_path / "i.jsonl"
    items.write_text('{"id": "A"}\n', encoding="utf-8")
    with pytest.raises(SystemExit):
        predict.main(["--items", str(items), "--ids", "B", "--out", str(tmp_path / "o.jsonl")])
