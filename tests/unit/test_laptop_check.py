"""opsatlas.tools.laptop_check: stdlib-only laptop measurement of the SQL model (review test-step3-r1)."""

from __future__ import annotations

import ast
import json
import sys
import urllib.error
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import pytest

from opsatlas.tools import laptop_check as lc

DIGEST, OTHER, TEXT_DIGEST = "a" * 64, "b" * 64, "c" * 64
PS_HEADER = "NAME               ID              SIZE      PROCESSOR          CONTEXT    UNTIL"


def snapshot(n_items: int = 3) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "models_to_run": ["m:1-text", "m:1"],
        "models": {
            "m:1-text": {"digest": TEXT_DIGEST, "size_bytes": 4, "think": False, "base": "m:1",
                         "create": {"model": "m:1-text", "files": {"model.gguf": "sha256:" + "d" * 64}}},
            "m:1": {"digest": DIGEST, "size_bytes": 5, "think": False, "base": None, "create": None},
        },
        "options": {"temperature": 0.0, "seed": 42, "num_ctx": 4096, "num_predict": 384},
        "timeout_s": 30,
        "prompt_sha256": "e" * 64,
        "items": [
            {"id": f"SQL-{i:03d}", "messages": [{"role": "user", "content": f"q{i}"}]} for i in range(1, n_items + 1)
        ],
    }  # fmt: skip


class FakeOllama:
    """Scripted Ollama HTTP API: tags, ps, version, pull, create, generate (unload) and chat."""

    def __init__(self, installed: dict[str, str] | None = None, *, size_vram: int = 100, text_digest: str = TEXT_DIGEST,
                 pull_digest: str = DIGEST) -> None:  # fmt: skip
        self.installed = dict(installed or {})
        self.size_vram = size_vram
        self.text_digest = text_digest
        self.pull_digest = pull_digest
        self.loaded: list[str] = []
        self.calls: list[tuple[str, str, Mapping[str, Any] | None]] = []

    def __call__(self, method: str, url: str, body: Mapping[str, Any] | None, timeout: float) -> dict[str, Any]:
        path = url.split("11434", 1)[-1]
        self.calls.append((method, path, body))
        if path == "/api/version":
            return {"version": "0.40.25"}
        if path == "/api/tags":
            return {"models": [{"name": k, "digest": v} for k, v in self.installed.items()]}
        if path == "/api/ps":
            return {"models": [{"name": m, "size": 100, "size_vram": self.size_vram, "context_length": 4096}
                               for m in self.loaded]}  # fmt: skip
        if path == "/api/pull":
            assert body is not None
            self.installed[str(body["model"])] = self.pull_digest
            return {"status": "success"}
        if path == "/api/create":
            assert body is not None
            self.installed[str(body["model"])] = self.text_digest
            return {"status": "success"}
        if path == "/api/generate":
            assert body is not None and body["keep_alive"] == 0
            self.loaded = [m for m in self.loaded if m != body["model"]]
            return {"done": True}
        if path == "/api/chat":
            assert body is not None
            self.loaded = [str(body["model"])]
            q = body["messages"][-1]["content"]
            text = "CANNOT_ANSWER: no" if q == "q2" else "```sql\nSELECT 1\n```"
            return {"message": {"role": "assistant", "content": text}, "done_reason": "stop",
                    "prompt_eval_count": 1000, "prompt_eval_duration": 500_000_000, "eval_count": 20,
                    "eval_duration": 1_000_000_000, "load_duration": 2_000_000_000}  # fmt: skip
        raise AssertionError(path)


def fake_runner(gpu_used: int = 3500, ps_line: str | None = "100% GPU") -> lc.Runner:
    def run(argv: Sequence[str]) -> str | None:
        if argv[0].endswith("nvidia-smi"):
            return f"NVIDIA GeForce GTX 1650 Ti, 4096, {gpu_used}, 560.94\n"
        if argv[0] in ("ollama", "ollama.exe") and ps_line is not None:
            return f"{PS_HEADER}\nm:1-text           78b7c6a16b8a    3.5 GB    {ps_line:<18} 4096       4 minutes\n"
        return None

    return run


# -- stdlib-only contract ---------------------------------------------------------------------------


def test_module_imports_only_the_standard_library() -> None:
    tree = ast.parse(Path(lc.__file__).read_text(encoding="utf-8"))
    roots = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            roots |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            roots.add(node.module.split(".")[0])
    assert roots - {"__future__"} <= set(sys.stdlib_module_names), roots - set(sys.stdlib_module_names)


def test_bundled_snapshot_loads() -> None:
    snap = lc.load_snapshot(lc.DEFAULT_SNAPSHOT)
    assert len(snap["items"]) == 20 and snap["models_to_run"][0] == "qwen3.5:4b-text"


# -- parsers ----------------------------------------------------------------------------------------


def test_parse_gpu_query() -> None:
    text = "NVIDIA GeForce GTX 1650 Ti, 4096, 3512, 560.94\nbad line\nX, n/a, 1, d\n"
    assert lc.parse_gpu_query(text) == [
        {"name": "NVIDIA GeForce GTX 1650 Ti", "total_mb": 4096, "used_mb": 3512, "driver": "560.94"}
    ]


def test_gpu_used_mb() -> None:
    assert lc.gpu_used_mb(fake_runner(1234), "nvidia-smi") == 1234
    assert lc.gpu_used_mb(fake_runner(), None) is None
    assert lc.gpu_used_mb(lambda argv: None, "nvidia-smi") is None


def test_parse_tasklist() -> None:
    text = (
        '"ollama app.exe","100","Console","1","45,120 K"\n'
        '"ollama.exe","200","Console","1","120,000 K"\n'
        '"llama-server.exe","300","Console","1","3.512.000 K"\n'
        '"chrome.exe","400","Console","1","900,000 K"\n'
        "short,row\n"
    )
    assert lc.parse_tasklist(text) == pytest.approx((45_120 + 120_000 + 3_512_000) / 1024)
    assert lc.parse_tasklist('"chrome.exe","1","C","1","1 K"\n') is None


def _proc(tmp: Path, entries: dict[str, tuple[str, str]]) -> Path:
    for pid, (comm, status) in entries.items():
        d = tmp / pid
        d.mkdir()
        (d / "comm").write_text(comm + "\n")
        (d / "status").write_text(status)
    return tmp


def test_proc_rss_mb(tmp_path: Path) -> None:
    proc = _proc(
        tmp_path,
        {
            "1": ("ollama", "Name: ollama\nVmRSS:\t  102400 kB\n"),
            "2": ("llama-server", "VmRSS:\t 3145728 kB\n"),
            "3": ("bash", "VmRSS:\t 999 kB\n"),
            "4": ("ollama", "VmRSS:\t garbage kB\n"),
        },
    )
    (proc / "self").mkdir()
    assert lc.proc_rss_mb(proc) == pytest.approx(100 + 3072)
    assert lc.proc_rss_mb(tmp_path / "missing") is None


def test_ollama_ram_prefers_proc_then_tasklist(tmp_path: Path) -> None:
    (tmp_path / "p").mkdir()
    proc = _proc(tmp_path / "p", {"9": ("ollama", "VmRSS: 2048 kB\n")})
    ram, source = lc.ollama_ram_mb(fake_runner(), proc)
    assert ram == pytest.approx(2.0) and source == "proc"
    win = '"ollama.exe","1","C","1","4,096 K"\n'
    empty = tmp_path / "empty"
    empty.mkdir()
    assert lc.ollama_ram_mb(lambda argv: win if argv[0] == "tasklist.exe" else None, empty) == (4.0, "tasklist.exe")
    assert lc.ollama_ram_mb(lambda argv: None, empty) == (None, "unavailable")


@pytest.mark.parametrize(
    ("cell", "expected"), [("100% GPU", "100% GPU"), ("28%/72% CPU/GPU", "28%/72% CPU/GPU"), ("100% CPU", "100% CPU")]
)
def test_processor_column(cell: str, expected: str) -> None:
    text = f"{PS_HEADER}\nm:1-text           78b7c6a16b8a    3.5 GB    {cell:<18} 4096       4 minutes\n"
    assert lc.processor_column(text, "m:1-text") == expected
    assert lc.processor_column(text, "other:1") is None


def test_processor_column_without_output() -> None:
    assert lc.processor_column(None, "m:1") is None
    assert lc.processor_column("", "m:1") is None
    assert lc.processor_column("Error: could not connect", "m:1") is None


def test_gpu_fit() -> None:
    full = lc.gpu_fit([{"name": "m:1", "size": 2 * 1024**3, "size_vram": 2 * 1024**3, "context_length": 4096}], "m:1")
    assert full["fully_on_gpu"] and full["gpu_share"] == 1.0 and full["size_mb"] == 2048
    part = lc.gpu_fit([{"model": "m:1", "size": 100, "size_vram": 72}], "m:1")
    assert not part["fully_on_gpu"] and part["gpu_share"] == 0.72
    assert lc.gpu_fit([], "m:1") == {"loaded": False, "fully_on_gpu": False}
    assert not lc.gpu_fit([{"name": "m:1", "size": 0, "size_vram": 0}], "m:1")["fully_on_gpu"]


@pytest.mark.parametrize(
    ("text", "shape"),
    [
        ("```sql\nSELECT 1\n```", "sql"),
        ("CANNOT_ANSWER: x\n```sql\nWITH a AS (SELECT 1) SELECT * FROM a\n```", "sql"),
        ("**CANNOT_ANSWER**: not stored", "cannot_answer"),
        ("```sql\nSELECT 1", "other"),
        ("I think...", "other"),
    ],
)
def test_classify(text: str, shape: str) -> None:
    assert lc.classify(text) == shape


def test_percentile_nearest_rank() -> None:
    assert lc.percentile([], 0.5) == 0.0
    assert lc.percentile([5.0], 0.95) == 5.0
    vals = [float(v) for v in range(1, 21)]
    assert lc.percentile(vals, 0.5) == 11.0 and lc.percentile(vals, 0.95) == 19.0


def test_summarise() -> None:
    rows = [
        {"wall_ms": 1000.0, "completion_tokens": 10, "eval_ms": 500.0, "prompt_tokens": 100, "prompt_eval_ms": 100.0,
         "done_reason": "stop", "thinking_chars": 0, "shape": "sql"},
        {"wall_ms": 3000.0, "completion_tokens": 30, "eval_ms": 1500.0, "prompt_tokens": 300, "prompt_eval_ms": 300.0,
         "done_reason": "length", "thinking_chars": 5, "shape": "other"},
    ]  # fmt: skip
    s = lc.summarise(rows)
    assert s["gen_tokens_per_s"] == 20.0 and s["prompt_tokens_per_s"] == 1000.0
    assert s["latency_ms_p50"] == 1000.0 and s["latency_ms_max"] == 3000.0
    assert s["truncated_at_num_predict"] == 1 and s["replies_with_thinking"] == 1
    assert s["reply_shapes"] == {"other": 1, "sql": 1} and s["completion_tokens_max"] == 30
    assert lc.summarise([])["gen_tokens_per_s"] == 0.0


def test_chat_body_sends_think_only_when_set() -> None:
    item = {"messages": [{"role": "user", "content": "q"}]}
    assert lc.chat_body(item, "m:1", False, {"seed": 1})["think"] is False
    body = lc.chat_body(item, "m:1", None, {"seed": 1})
    assert "think" not in body and body["stream"] is False and body["options"] == {"seed": 1}


@pytest.mark.parametrize(
    ("env", "url"),
    [
        ("", "http://127.0.0.1:11434"),
        ("0.0.0.0:11434", "http://127.0.0.1:11434"),
        ("0.0.0.0", "http://127.0.0.1:11434"),
        ("192.168.1.5:11500", "http://192.168.1.5:11500"),
        ("http://localhost:11434/", "http://localhost:11434/"),
    ],
)
def test_ollama_host_url(env: str, url: str) -> None:
    assert lc.ollama_host_url(env) == url


def test_load_snapshot_errors(tmp_path: Path) -> None:
    p = tmp_path / "s.json"
    p.write_text(json.dumps({"schema_version": 2}))
    with pytest.raises(lc.CheckError, match="unsupported"):
        lc.load_snapshot(p)
    p.write_text(json.dumps({"schema_version": 1, "models": {}}))
    with pytest.raises(lc.CheckError, match="lacks"):
        lc.load_snapshot(p)


def test_meminfo(tmp_path: Path) -> None:
    p = tmp_path / "meminfo"
    p.write_text("MemTotal:       8000000 kB\nMemFree: 1 kB\nMemAvailable:   4096000 kB\n")
    assert lc.meminfo_mb(p) == {"MemTotal": 7812, "MemAvailable": 4000}
    assert lc.meminfo_mb(tmp_path / "none") == {}


# -- install ----------------------------------------------------------------------------------------


def test_ensure_model_pulls_base_and_creates_text_tag() -> None:
    fake = FakeOllama()
    out = lc.ensure_model(lc.Ollama("http://h:11434", fake, fake_runner()), "m:1-text", snapshot()["models"], pull=True)
    assert out == {"tag": "m:1-text", "digest": TEXT_DIGEST, "pinned_digest": TEXT_DIGEST, "digest_match": True,
                   "derived_from": "m:1"}  # fmt: skip
    assert [p for _, p, _ in fake.calls if p in ("/api/pull", "/api/create")] == ["/api/pull", "/api/create"]


def test_ensure_model_skips_pull_when_pinned_digest_is_installed() -> None:
    fake = FakeOllama({"m:1": DIGEST})
    lc.ensure_model(lc.Ollama("http://h:11434", fake, fake_runner()), "m:1", snapshot()["models"], pull=True)
    assert all(p != "/api/pull" for _, p, _ in fake.calls)


def test_ensure_model_refuses_a_base_with_another_digest() -> None:
    fake = FakeOllama(pull_digest=OTHER)
    with pytest.raises(lc.CheckError, match="differs from the pin"):
        lc.ensure_model(lc.Ollama("http://h:11434", fake, fake_runner()), "m:1", snapshot()["models"], pull=True)


def test_ensure_model_no_pull() -> None:
    with pytest.raises(lc.CheckError, match="--no-pull"):
        lc.ensure_model(
            lc.Ollama("http://h:11434", FakeOllama(), fake_runner()), "m:1", snapshot()["models"], pull=False
        )


def test_ensure_model_reports_a_derived_digest_mismatch() -> None:
    fake = FakeOllama({"m:1": DIGEST}, text_digest=OTHER)
    out = lc.ensure_model(lc.Ollama("http://h:11434", fake, fake_runner()), "m:1-text", snapshot()["models"], pull=True)
    assert out["digest_match"] is False and out["digest"] == OTHER


def test_ollama_errors_become_check_errors() -> None:
    def down(method: str, url: str, body: Mapping[str, Any] | None, timeout: float) -> dict[str, Any]:
        raise urllib.error.URLError("refused")

    with pytest.raises(lc.CheckError, match="ollama serve"):
        lc.Ollama("http://h:11434", down).version()


def test_failed_pull_and_create_are_check_errors() -> None:
    def bad(method: str, url: str, body: Mapping[str, Any] | None, timeout: float) -> dict[str, Any]:
        return {"status": "error"}

    o = lc.Ollama("http://h:11434", bad)
    with pytest.raises(lc.CheckError, match="pull"):
        o.pull("m:1")
    with pytest.raises(lc.CheckError, match="create"):
        o.create({"model": "m:1-text"})


# -- end to end -------------------------------------------------------------------------------------


def test_main_writes_one_report(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("time.sleep", lambda s: None)
    snap_path, out = tmp_path / "snap.json", tmp_path / "out.json"
    snap_path.write_text(json.dumps(snapshot()))
    fake = FakeOllama()
    code = lc.main(
        ["--snapshot", str(snap_path), "--out", str(out), "--models", "m:1-text", "--base-url", "http://h:11434"],
        transport=fake, runner=fake_runner(), proc=tmp_path / "noproc", smi="nvidia-smi",
    )  # fmt: skip
    assert code == 0
    report = json.loads(out.read_text())
    assert report["kind"] == "opsatlas-laptop-check" and report["errors"] == []
    assert report["system"]["gpus"][0]["total_mb"] == 4096 and report["system"]["ollama_version"] == "0.40.25"
    run = report["runs"][0]
    assert run["model"] == "m:1-text" and run["fully_on_gpu"] is True
    assert run["ollama_ps_processor_after_run"] == "100% GPU" and run["vram_peak_mb"] == 3500
    assert run["vram_model_mb"] == 0 and run["cold_load_ms"] == 2000.0
    s = run["summary"]
    assert s["questions"] == 3 and s["gen_tokens_per_s"] == 20.0 and s["reply_shapes"] == {"cannot_answer": 1, "sql": 2}
    chats = [b for _, p, b in fake.calls if p == "/api/chat"]
    assert len(chats) == 4 and all(b is not None and b["think"] is False for b in chats)  # 1 warm-up + 3
    assert all(b is not None and b["options"]["num_predict"] == 384 for b in chats)


def test_main_partial_offload_is_reported(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("time.sleep", lambda s: None)
    snap_path, out = tmp_path / "snap.json", tmp_path / "out.json"
    snap_path.write_text(json.dumps(snapshot(1)))
    code = lc.main(
        ["--snapshot", str(snap_path), "--out", str(out), "--models", "m:1-text", "--limit", "1"],
        transport=FakeOllama(size_vram=72), runner=fake_runner(ps_line="28%/72% CPU/GPU"), proc=tmp_path, smi="x",
    )  # fmt: skip
    run = json.loads(out.read_text())["runs"][0]
    assert code == 0 and run["fully_on_gpu"] is False and run["gpu_fit_after_run"]["gpu_share"] == 0.72
    assert run["ollama_ps_processor_after_run"] == "28%/72% CPU/GPU"


def test_main_records_a_model_error_and_exits_1(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("time.sleep", lambda s: None)
    snap_path, out = tmp_path / "snap.json", tmp_path / "out.json"
    snap_path.write_text(json.dumps(snapshot(1)))
    code = lc.main(
        ["--snapshot", str(snap_path), "--out", str(out), "--models", "m:1"],
        transport=FakeOllama(pull_digest=OTHER), runner=fake_runner(), proc=tmp_path, smi=None,
    )  # fmt: skip
    report = json.loads(out.read_text())
    assert code == 1 and report["runs"] == [] and "differs from the pin" in report["errors"][0]["error"]


def test_main_exits_2_when_ollama_is_down(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    def down(method: str, url: str, body: Mapping[str, Any] | None, timeout: float) -> dict[str, Any]:
        raise ConnectionRefusedError("refused")

    snap_path = tmp_path / "snap.json"
    snap_path.write_text(json.dumps(snapshot(1)))
    assert lc.main(["--snapshot", str(snap_path), "--out", str(tmp_path / "o.json")], transport=down, smi=None) == 2
    assert "ollama serve" in capsys.readouterr().err


def test_main_rejects_unknown_models_and_empty_runs(tmp_path: Path) -> None:
    snap_path = tmp_path / "snap.json"
    snap_path.write_text(json.dumps(snapshot(1)))
    with pytest.raises(SystemExit):
        lc.main(["--snapshot", str(snap_path), "--models", "nope:1"], transport=FakeOllama(), smi=None)
    empty = snapshot(0)
    snap_path.write_text(json.dumps(empty))
    with pytest.raises(SystemExit):
        lc.main(["--snapshot", str(snap_path)], transport=FakeOllama(), smi=None)


# -- F6 (test-step3-r2): the script runs on the laptop's python3, 3.8 or newer ------------------------

_SRC = Path(lc.__file__).read_text(encoding="utf-8")
_GENERIC_NAMES = frozenset({
    "list", "dict", "tuple", "set", "frozenset", "type",
    "Callable", "Mapping", "Sequence", "Iterable", "Iterator", "MutableMapping", "Collection",
})  # fmt: skip
_POST_38_ATTRS = frozenset({"UTC", "removeprefix", "removesuffix", "BooleanOptionalAction", "is_relative_to"})


def _runtime_nodes(tree: ast.Module) -> list[ast.AST]:
    """Every node Python evaluates at run time: skips annotations and ``if TYPE_CHECKING:`` blocks."""
    skip: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.If) and isinstance(node.test, ast.Name) and node.test.id == "TYPE_CHECKING":
            skip |= {id(n) for b in node.body for n in ast.walk(b)}
        anns: list[ast.AST | None] = []
        if isinstance(node, ast.AnnAssign):
            anns.append(node.annotation)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            anns.append(node.returns)
            a = node.args
            anns += [x.annotation for x in [*a.posonlyargs, *a.args, *a.kwonlyargs, a.vararg, a.kwarg] if x]
        for ann in anns:
            if ann is not None:
                skip |= {id(n) for n in ast.walk(ann)}
    return [n for n in ast.walk(tree) if id(n) not in skip]


def test_laptop_check_parses_with_python_38_grammar() -> None:
    ast.parse(_SRC, feature_version=(3, 8))  # raises SyntaxError on match, except*, (a := ...) misuse, ...
    tree = ast.parse(_SRC)
    first = next(n for n in tree.body if not (isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant)))
    assert isinstance(first, ast.ImportFrom) and first.module == "__future__"  # annotations stay strings
    assert [a.name for a in first.names] == ["annotations"]


def test_laptop_check_evaluates_nothing_newer_than_python_38() -> None:
    bad: list[str] = []
    for node in _runtime_nodes(ast.parse(_SRC)):
        if isinstance(node, ast.Subscript) and isinstance(node.value, ast.Name) and node.value.id in _GENERIC_NAMES:
            bad.append(f"line {node.lineno}: {node.value.id}[...] evaluated at run time (3.9+)")
        elif isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
            if any(isinstance(s, ast.Constant) and s.value is None for s in (node.left, node.right)) or any(
                isinstance(s, ast.Name) and s.id in {"str", "int", "float", "bool", "dict", "list"}
                for s in (node.left, node.right)
            ):
                bad.append(f"line {node.lineno}: X | Y type union evaluated at run time (3.10+)")
        elif isinstance(node, ast.Attribute) and node.attr in _POST_38_ATTRS:
            bad.append(f"line {node.lineno}: .{node.attr} (3.9+)")
        elif isinstance(node, ast.ImportFrom) and any(a.name in _POST_38_ATTRS for a in node.names):
            bad.append(f"line {node.lineno}: from {node.module} import {[a.name for a in node.names]} (3.9+)")
        elif isinstance(node, ast.keyword) and node.arg in {"strict", "kw_only", "slots"}:
            bad.append(f"line {node.lineno}: keyword {node.arg}= (3.10+)")
        elif isinstance(node, ast.Import | ast.ImportFrom):
            mods = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""]
            bad += [f"line {node.lineno}: import {m} (3.9+)" for m in mods if m in {"tomllib", "zoneinfo", "graphlib"}]
    assert bad == []


def test_runtime_scan_catches_what_it_is_for() -> None:
    """The scan above is only worth something if it flags the constructs it looks for."""
    tree = ast.parse(
        "from datetime import UTC\nX = dict[str, int]\nY = int | None\nfrom typing import TYPE_CHECKING\n"
        "if TYPE_CHECKING:\n    Z = list[int]\ndef f(a: list[int] | None) -> dict[str, int]: ...\n"
    )
    runtime = _runtime_nodes(tree)
    subs = [n for n in runtime if isinstance(n, ast.Subscript)]
    assert [n.lineno for n in subs] == [2]  # the TYPE_CHECKING alias and the annotations are skipped
    assert any(isinstance(n, ast.BinOp) and n.lineno == 3 for n in runtime)
    assert any(isinstance(n, ast.ImportFrom) and n.names[0].name == "UTC" for n in runtime)


def test_laptop_check_imports_without_datetime_utc(monkeypatch: pytest.MonkeyPatch) -> None:
    """Python 3.8-3.10 have no datetime.UTC (the r2 F6 ImportError); the script must not need it."""
    import datetime as dt
    import importlib.util

    monkeypatch.delattr(dt, "UTC")
    spec = importlib.util.spec_from_file_location("laptop_check_no_utc", lc.__file__)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, mod)  # dataclasses look their module up while decorating
    spec.loader.exec_module(mod)
    assert mod.MIN_PYTHON == (3, 8)


@pytest.mark.parametrize("version", [(3, 8), (3, 10), (3, 11, 4), (4, 0)])
def test_require_python_accepts_38_and_newer(version: tuple[int, ...]) -> None:
    lc.require_python(version)


@pytest.mark.parametrize(("version", "found"), [((3, 7), "3.7"), ((3, 6, 9), "3.6"), ((2, 7), "2.7")])
def test_require_python_refuses_older_with_a_clear_message(version: tuple[int, ...], found: str) -> None:
    with pytest.raises(SystemExit) as exc:
        lc.require_python(version)
    msg = str(exc.value.code)
    assert "needs Python 3.8 or newer" in msg and f"this is Python {found}" in msg
