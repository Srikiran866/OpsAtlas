"""Laptop check for the Step 3 SQL model (review test-step3-r1, APR-009 runtime plan step 2).

Answers one question with numbers: does the pinned SQL model fit and run on the dev laptop
(GTX 1650 Ti 4 GB, 8 GB RAM, Windows + WSL2), and how fast? Standard library only; no Postgres, no
embedding model and no pip install needed. The 20 golden questions come with their full prompts
(linked schema, few-shot turns) in ``laptop_snapshot.json`` next to this file, built on the dev VM by
``python3 -m opsatlas.tools.laptop_snapshot``; only the LLM is exercised.

Usage (WSL2 shell, repo root, Ollama running and reachable; start it with ``ollama serve`` if needed)::

    python3 src/opsatlas/tools/laptop_check.py --out laptop-check.json

Then paste the whole ``laptop-check.json`` back. Options: ``--base-url`` (default ``$OLLAMA_HOST`` or
http://127.0.0.1:11434), ``--models`` (default from the snapshot: qwen3.5:4b-text, then qwen3.5:4b),
``--no-pull`` (fail instead of downloading a missing model), ``--limit N`` (first N questions only).

What it does, per model:

1. makes sure the model is installed at the pinned digest: pulls the base tag (~3.3 GB once) and builds
   the text-only tag from its weights with ``POST /api/create`` (no download, no vision projector).
   A base model with a different digest is refused; a derived tag whose manifest digest differs (other
   Ollama version) is reported as ``digest_match: false`` and still measured, because its weights come
   from the verified base;
2. unloads every model, records the idle GPU memory, then runs the questions one by one with the
   product's settings (temperature 0, fixed seed, ``num_ctx``, ``num_predict``, ``think``);
3. samples GPU memory (``nvidia-smi``) and Ollama's resident memory (Linux ``/proc`` if Ollama runs in
   WSL, ``tasklist.exe`` if it runs on Windows) every 0.5 s;
4. reads ``/api/ps`` and ``ollama ps`` after loading and after the run: the model fully fits the GPU
   when ``size_vram == size`` (``ollama ps`` PROCESSOR column ``100% GPU``).

Reported: peak VRAM used and its increase over idle, peak Ollama RAM, cold load time, generation
tokens/s, prompt tokens/s, p50/p95 latency per question, how many replies were truncated at
``num_predict``, the fit verdict, and each raw reply (to score offline with the guard).
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

# Runs without the project installed, on whatever python3 the laptop has (Ubuntu 20.04 WSL: 3.8, 22.04:
# 3.10). Keep this file 3.8-compatible: annotations are strings (``from __future__ import annotations``),
# generic aliases live under TYPE_CHECKING, and UTC is ``timezone.utc`` (``datetime.UTC`` is 3.11+).
# tests/unit/test_laptop_check.py enforces this. (Python <= 3.6 stops at the __future__ import.)
MIN_PYTHON = (3, 8)
_UTC = timezone.utc  # noqa: UP017 - datetime.UTC does not exist before 3.11


def require_python(version: Sequence[int] = tuple(sys.version_info[:2])) -> None:
    """Exit with a clear message on an interpreter older than ``MIN_PYTHON``."""
    if tuple(version[:2]) < MIN_PYTHON:
        found = ".".join(str(v) for v in version[:2])
        need = ".".join(str(v) for v in MIN_PYTHON)
        raise SystemExit(
            f"laptop_check.py needs Python {need} or newer; this is Python {found}. "
            "Install a newer python3 (e.g. `sudo apt install python3.10`) and run it with that."
        )


require_python()

HERE = Path(__file__).resolve().parent
DEFAULT_SNAPSHOT = HERE / "laptop_snapshot.json"
DEFAULT_BASE_URL = "http://127.0.0.1:11434"
SUPPORTED_SNAPSHOT = 1
SAMPLE_INTERVAL_S = 0.5
PULL_TIMEOUT_S = 4 * 3600
MAX_REPLY_CHARS = 4000
OLLAMA_PROCESSES = frozenset({"ollama", "llama-server", "ollama_llama_se", "ollama_runner"})
WINDOWS_PROCESS_PREFIXES = ("ollama", "llama-server")
WSL_NVIDIA_SMI = "/usr/lib/wsl/lib/nvidia-smi"
GPU_QUERY = ["--query-gpu=name,memory.total,memory.used,driver_version", "--format=csv,noheader,nounits"]

if TYPE_CHECKING:  # subscripted abc / PEP 604 aliases are not evaluable at runtime on 3.8
    # (method, url, json body or None, timeout seconds) -> parsed JSON object
    Transport = Callable[[str, str, Mapping[str, Any] | None, float], dict[str, Any]]
    # argv -> stdout text, or None when the command is missing or failed
    Runner = Callable[[Sequence[str]], str | None]


class CheckError(RuntimeError):
    """The check cannot continue (Ollama unreachable, pin mismatch, bad snapshot)."""


def http_json(method: str, url: str, body: Mapping[str, Any] | None, timeout: float) -> dict[str, Any]:
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, method=method, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # local Ollama URL from the command line
        parsed = json.loads(resp.read().decode("utf-8"))
    if not isinstance(parsed, dict):
        raise CheckError(f"expected a JSON object from {url}")
    return parsed


def run_command(argv: Sequence[str]) -> str | None:
    try:
        done = subprocess.run(list(argv), capture_output=True, text=True, timeout=20, check=False)
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout if done.returncode == 0 else None


# -- GPU and memory probes ----------------------------------------------------------------------


def find_nvidia_smi() -> str | None:
    found = shutil.which("nvidia-smi")
    if found:
        return found
    return WSL_NVIDIA_SMI if Path(WSL_NVIDIA_SMI).exists() else None


def parse_gpu_query(text: str) -> list[dict[str, Any]]:
    """Rows of ``nvidia-smi --query-gpu=name,memory.total,memory.used,driver_version`` (csv, no units)."""
    gpus: list[dict[str, Any]] = []
    for row in csv.reader(io.StringIO(text)):
        cells = [c.strip() for c in row]
        if len(cells) < 4:
            continue
        try:
            gpus.append({"name": cells[0], "total_mb": int(cells[1]), "used_mb": int(cells[2]), "driver": cells[3]})
        except ValueError:
            continue
    return gpus


def gpu_used_mb(runner: Runner, smi: str | None) -> int | None:
    if smi is None:
        return None
    out = runner([smi, *GPU_QUERY])
    gpus = parse_gpu_query(out) if out else []
    return max(g["used_mb"] for g in gpus) if gpus else None


def proc_rss_mb(proc: Path = Path("/proc"), names: frozenset[str] = OLLAMA_PROCESSES) -> float | None:
    """Summed VmRSS of Ollama processes visible in ``proc``; None when there are none (or no /proc)."""
    total_kb, found = 0, False
    for d in proc.glob("[0-9]*"):
        try:
            if (d / "comm").read_text(encoding="utf-8").strip() not in names:
                continue
            for line in (d / "status").read_text(encoding="utf-8").splitlines():
                if line.startswith("VmRSS:"):
                    total_kb += int(line.split()[1])
                    found = True
                    break
        except (OSError, ValueError, IndexError):
            continue
    return total_kb / 1024 if found else None


def parse_tasklist(text: str, prefixes: Iterable[str] = WINDOWS_PROCESS_PREFIXES) -> float | None:
    """Summed "Mem Usage" (MB) of matching images in ``tasklist.exe /FO CSV /NH`` output."""
    wanted = tuple(p.lower() for p in prefixes)
    total_kb, found = 0, False
    for row in csv.reader(io.StringIO(text)):
        if len(row) < 5 or not row[0].lower().startswith(wanted):
            continue
        digits = re.sub(r"[^0-9]", "", row[4])
        if digits:
            total_kb += int(digits)
            found = True
    return total_kb / 1024 if found else None


def ollama_ram_mb(runner: Runner, proc: Path = Path("/proc")) -> tuple[float | None, str]:
    """Ollama's resident memory and where it was read: WSL/Linux processes first, then Windows."""
    linux = proc_rss_mb(proc)
    if linux is not None:
        return linux, "proc"
    out = runner(["tasklist.exe", "/FO", "CSV", "/NH"])
    if out:
        win = parse_tasklist(out)
        if win is not None:
            return win, "tasklist.exe"
    return None, "unavailable"


@dataclass
class Sampler:
    """Background peaks of GPU memory used and Ollama RAM."""

    runner: Runner
    smi: str | None
    proc: Path = Path("/proc")
    interval_s: float = SAMPLE_INTERVAL_S
    peak_vram_mb: int | None = None
    peak_ram_mb: float | None = None
    ram_source: str = "unavailable"
    samples: int = 0
    _stop: threading.Event = field(default_factory=threading.Event)
    _thread: threading.Thread | None = None

    def sample(self) -> None:
        vram = gpu_used_mb(self.runner, self.smi)
        ram, source = ollama_ram_mb(self.runner, self.proc)
        if vram is not None:
            self.peak_vram_mb = max(vram, self.peak_vram_mb or 0)
        if ram is not None:
            self.peak_ram_mb = max(ram, self.peak_ram_mb or 0.0)
            self.ram_source = source
        self.samples += 1

    def _loop(self) -> None:
        while not self._stop.is_set():
            self.sample()
            self._stop.wait(self.interval_s)

    def __enter__(self) -> Sampler:
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join()
        self.sample()


# -- Ollama -------------------------------------------------------------------------------------


@dataclass
class Ollama:
    base_url: str
    transport: Transport = http_json
    runner: Runner = run_command

    def call(
        self, method: str, path: str, body: Mapping[str, Any] | None = None, timeout: float = 60
    ) -> dict[str, Any]:
        try:
            return self.transport(method, f"{self.base_url.rstrip('/')}{path}", body, timeout)
        except urllib.error.HTTPError as exc:
            raise CheckError(f"{method} {path}: HTTP {exc.code} {exc.read().decode('utf-8', 'replace')[:200]}") from exc
        except (urllib.error.URLError, OSError) as exc:
            raise CheckError(f"cannot reach Ollama at {self.base_url} ({exc}); start it with `ollama serve`") from exc

    def version(self) -> str:
        return str(self.call("GET", "/api/version").get("version", "?"))

    def installed(self) -> dict[str, str]:
        models = self.call("GET", "/api/tags").get("models") or []
        return {str(m.get("name")): str(m.get("digest", "")) for m in models if isinstance(m, Mapping)}

    def running(self) -> list[dict[str, Any]]:
        models = self.call("GET", "/api/ps").get("models") or []
        return [dict(m) for m in models if isinstance(m, Mapping)]

    def unload_all(self) -> None:
        for m in self.running():
            self.call("POST", "/api/generate", {"model": m.get("name") or m.get("model"), "keep_alive": 0})

    def pull(self, tag: str) -> None:
        print(f"pulling {tag} (one-time download) ...", file=sys.stderr, flush=True)
        reply = self.call("POST", "/api/pull", {"model": tag, "stream": False}, timeout=PULL_TIMEOUT_S)
        if reply.get("status") != "success":
            raise CheckError(f"pull {tag} failed: {reply}")

    def create(self, body: Mapping[str, Any]) -> None:
        reply = self.call("POST", "/api/create", body, timeout=600)
        if reply.get("status") != "success":
            raise CheckError(f"create {body.get('model')} failed: {reply}")

    def chat(self, body: Mapping[str, Any], timeout: float) -> dict[str, Any]:
        return self.call("POST", "/api/chat", body, timeout=timeout)

    def ps_cli(self) -> str | None:
        for exe in ("ollama", "ollama.exe"):
            out = self.runner([exe, "ps"])
            if out is not None:
                return out
        return None


def processor_column(ps_text: str | None, tag: str) -> str | None:
    """The PROCESSOR cell of ``tag`` in ``ollama ps`` output (e.g. ``100% GPU``, ``28%/72% CPU/GPU``)."""
    if not ps_text:
        return None
    lines = ps_text.splitlines()
    if not lines or "PROCESSOR" not in lines[0]:
        return None
    header = lines[0]
    start = header.index("PROCESSOR")
    nxt = [m.start() for m in re.finditer(r"\S+", header) if m.start() > start]
    end = nxt[0] if nxt else None
    for line in lines[1:]:
        if line.split() and line.split()[0] == tag:
            return line[start:end].strip() or None
    return None


def gpu_fit(running: Sequence[Mapping[str, Any]], tag: str) -> dict[str, Any]:
    """``/api/ps`` entry of ``tag``: total size, size in VRAM, the share on GPU and the full-fit verdict."""
    for m in running:
        if tag in (m.get("name"), m.get("model")):
            size, vram = int(m.get("size") or 0), int(m.get("size_vram") or 0)
            return {
                "loaded": True,
                "size_mb": round(size / 1024**2),
                "size_vram_mb": round(vram / 1024**2),
                "gpu_share": round(vram / size, 4) if size else 0.0,
                "fully_on_gpu": size > 0 and vram >= size,
                "context_length": m.get("context_length"),
            }
    return {"loaded": False, "fully_on_gpu": False}


def ensure_model(ollama: Ollama, tag: str, models: Mapping[str, Mapping[str, Any]], *, pull: bool) -> dict[str, Any]:
    """Install ``tag`` at its pin (pull the base, create a derived tag). Raises on a base digest mismatch."""
    spec = models[tag]
    base = spec.get("base")
    if base:
        ensure_model(ollama, str(base), models, pull=pull)
        ollama.create(spec["create"])
    else:
        have = ollama.installed().get(tag)
        if have != spec["digest"]:
            if not pull:
                raise CheckError(f"{tag} is not installed at the pinned digest and --no-pull was given")
            ollama.pull(tag)
    digest = ollama.installed().get(tag, "")
    match = digest == spec["digest"]
    if not match and not base:
        raise CheckError(f"{tag}: installed digest {digest[:12]} differs from the pin {str(spec['digest'])[:12]}")
    return {"tag": tag, "digest": digest, "pinned_digest": spec["digest"], "digest_match": match, "derived_from": base}


# -- the run ------------------------------------------------------------------------------------

_CLOSED_QUERY_FENCE = re.compile(r"```[A-Za-z]*\s*\(?\s*(?:with|select)\b.*?```", re.IGNORECASE | re.DOTALL)


def classify(text: str) -> str:
    """Coarse reply shape for the summary (the real scoring uses opsatlas.sql.generator.extract_sql)."""
    if _CLOSED_QUERY_FENCE.search(text):
        return "sql"
    if text.lstrip(" *_`#>\"'").startswith("CANNOT_ANSWER"):
        return "cannot_answer"
    return "other"


def percentile(values: Sequence[float], p: float) -> float:
    """Nearest-rank on the sorted values, the same rule as opsatlas.sql.predict."""
    s = sorted(values)
    return s[min(len(s) - 1, round(p * (len(s) - 1)))] if s else 0.0


def _ns_ms(raw: Mapping[str, Any], key: str) -> float:
    v = raw.get(key, 0)
    return float(v) / 1e6 if isinstance(v, (int, float)) and not isinstance(v, bool) else 0.0


def chat_body(item: Mapping[str, Any], tag: str, think: bool | None, options: Mapping[str, Any]) -> dict[str, Any]:
    body: dict[str, Any] = {"model": tag, "messages": item["messages"], "stream": False, "options": dict(options)}
    if think is not None:
        body["think"] = think
    return body


def run_item(
    ollama: Ollama, item: Mapping[str, Any], tag: str, think: bool | None, snap: Mapping[str, Any]
) -> dict[str, Any]:
    start = time.perf_counter()
    raw = ollama.chat(chat_body(item, tag, think, snap["options"]), timeout=float(snap["timeout_s"]) * 2)
    wall = (time.perf_counter() - start) * 1000
    msg = raw.get("message") if isinstance(raw.get("message"), Mapping) else {}
    text = str(msg.get("content", "")) if isinstance(msg, Mapping) else ""
    thinking = str(msg.get("thinking") or "") if isinstance(msg, Mapping) else ""
    return {
        "id": item["id"],
        "wall_ms": round(wall, 1),
        "load_ms": round(_ns_ms(raw, "load_duration"), 1),
        "prompt_tokens": int(raw.get("prompt_eval_count") or 0),
        "prompt_eval_ms": round(_ns_ms(raw, "prompt_eval_duration"), 1),
        "completion_tokens": int(raw.get("eval_count") or 0),
        "eval_ms": round(_ns_ms(raw, "eval_duration"), 1),
        "done_reason": str(raw.get("done_reason", "")),
        "thinking_chars": len(thinking),
        "shape": classify(text),
        "reply": text[:MAX_REPLY_CHARS],
    }


def summarise(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    walls = [float(r["wall_ms"]) for r in rows]
    gen_tok = sum(int(r["completion_tokens"]) for r in rows)
    gen_ms = sum(float(r["eval_ms"]) for r in rows)
    pr_tok = sum(int(r["prompt_tokens"]) for r in rows)
    pr_ms = sum(float(r["prompt_eval_ms"]) for r in rows)
    shapes: dict[str, int] = {}
    for r in rows:
        shapes[str(r["shape"])] = shapes.get(str(r["shape"]), 0) + 1
    return {
        "questions": len(rows),
        "latency_ms_p50": round(percentile(walls, 0.5), 1),
        "latency_ms_p95": round(percentile(walls, 0.95), 1),
        "latency_ms_max": round(max(walls), 1) if walls else 0.0,
        "gen_tokens_per_s": round(gen_tok / (gen_ms / 1000), 2) if gen_ms > 0 else 0.0,
        "prompt_tokens_per_s": round(pr_tok / (pr_ms / 1000), 1) if pr_ms > 0 else 0.0,
        "completion_tokens_max": max((int(r["completion_tokens"]) for r in rows), default=0),
        "truncated_at_num_predict": sum(1 for r in rows if r["done_reason"] == "length"),
        "replies_with_thinking": sum(1 for r in rows if int(r["thinking_chars"]) > 0),
        "reply_shapes": dict(sorted(shapes.items())),
    }


def run_model(
    ollama: Ollama,
    tag: str,
    snap: Mapping[str, Any],
    items: Sequence[Mapping[str, Any]],
    *,
    smi: str | None,
    proc: Path,
) -> dict[str, Any]:
    think = snap["models"][tag].get("think")
    ollama.unload_all()
    time.sleep(2)
    idle_vram = gpu_used_mb(ollama.runner, smi)
    idle_ram, _ = ollama_ram_mb(ollama.runner, proc)
    rows: list[dict[str, Any]] = []
    with Sampler(ollama.runner, smi, proc) as sampler:
        cold = run_item(ollama, items[0], tag, think, snap)  # loads the model; not counted in latency
        fit_loaded = gpu_fit(ollama.running(), tag)
        ps_loaded = processor_column(ollama.ps_cli(), tag)
        for i, item in enumerate(items, start=1):
            row = run_item(ollama, item, tag, think, snap)
            rows.append(row)
            secs, toks = row["wall_ms"] / 1000, row["completion_tokens"]
            print(f"  {tag} {i:2d}/{len(items)} {row['id']} {secs:.1f}s {toks} tok {row['shape']}", file=sys.stderr)
        fit_after = gpu_fit(ollama.running(), tag)
        ps_after = processor_column(ollama.ps_cli(), tag)
    peak = sampler.peak_vram_mb
    return {
        "model": tag,
        "think": think,
        "cold_load_ms": cold["load_ms"],
        "cold_first_call_ms": cold["wall_ms"],
        "gpu_fit_after_load": fit_loaded,
        "gpu_fit_after_run": fit_after,
        "ollama_ps_processor_after_load": ps_loaded,
        "ollama_ps_processor_after_run": ps_after,
        "fully_on_gpu": bool(fit_loaded.get("fully_on_gpu")) and bool(fit_after.get("fully_on_gpu")),
        "vram_idle_mb": idle_vram,
        "vram_peak_mb": peak,
        "vram_model_mb": (peak - idle_vram) if peak is not None and idle_vram is not None else None,
        "ollama_ram_idle_mb": round(idle_ram, 1) if idle_ram is not None else None,
        "ollama_ram_peak_mb": round(sampler.peak_ram_mb, 1) if sampler.peak_ram_mb is not None else None,
        "ollama_ram_source": sampler.ram_source,
        "samples": sampler.samples,
        "summary": summarise(rows),
        "items": rows,
    }


def meminfo_mb(path: Path = Path("/proc/meminfo")) -> dict[str, int]:
    out: dict[str, int] = {}
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            key, _, rest = line.partition(":")
            if key in ("MemTotal", "MemAvailable", "SwapTotal") and rest.split():
                out[key] = int(rest.split()[0]) // 1024
    except OSError:
        pass
    return out


def system_info(ollama: Ollama, runner: Runner, smi: str | None) -> dict[str, Any]:
    gpus = parse_gpu_query(runner([smi, *GPU_QUERY]) or "") if smi else []
    try:
        wsl = "microsoft" in Path("/proc/version").read_text(encoding="utf-8").lower()
    except OSError:
        wsl = False
    return {
        "platform": platform.platform(),
        "python": platform.python_version(),
        "cpu_count": os.cpu_count(),
        "wsl": wsl,
        "memory_mb": meminfo_mb(),
        "ollama_version": ollama.version(),
        "nvidia_smi": smi,
        "gpus": gpus,
    }


def load_snapshot(path: Path) -> dict[str, Any]:
    snap = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(snap, dict) or snap.get("schema_version") != SUPPORTED_SNAPSHOT:
        raise CheckError(f"{path}: unsupported snapshot (schema_version {SUPPORTED_SNAPSHOT} expected)")
    for key in ("models", "models_to_run", "options", "timeout_s", "items", "prompt_sha256"):
        if key not in snap:
            raise CheckError(f"{path}: snapshot lacks {key!r}")
    return snap


def main(
    argv: Sequence[str] | None = None,
    *,
    transport: Transport = http_json,
    runner: Runner = run_command,
    proc: Path = Path("/proc"),
    smi: str | None = None,
) -> int:
    ap = argparse.ArgumentParser(description="OpsAtlas laptop check: SQL model fit and speed (stdlib only).")
    ap.add_argument("--out", type=Path, default=Path("laptop-check.json"))
    ap.add_argument("--snapshot", type=Path, default=DEFAULT_SNAPSHOT)
    ap.add_argument("--base-url", default=ollama_host_url(os.environ.get("OLLAMA_HOST", "")))
    ap.add_argument("--models", help="comma-separated tags from the snapshot (default: the snapshot's list)")
    ap.add_argument("--no-pull", action="store_true", help="fail instead of downloading a missing model")
    ap.add_argument("--limit", type=int, help="run only the first N questions")
    args = ap.parse_args(argv)

    snap = load_snapshot(args.snapshot)
    tags = [t.strip() for t in args.models.split(",")] if args.models else list(snap["models_to_run"])
    unknown = [t for t in tags if t not in snap["models"]]
    if unknown:
        ap.error(f"models {unknown} are not in the snapshot (have {sorted(snap['models'])})")
    items = list(snap["items"])[: args.limit] if args.limit else list(snap["items"])
    if not items:
        ap.error("no questions to run")
    smi_path = smi if smi is not None else find_nvidia_smi()
    ollama = Ollama(args.base_url, transport, runner)
    started = datetime.now(_UTC).isoformat(timespec="seconds")
    report: dict[str, Any] = {
        "kind": "opsatlas-laptop-check",
        "started_utc": started,
        "base_url": args.base_url,
        "snapshot_prompt_sha256": snap["prompt_sha256"],
        "options": snap["options"],
        "installs": [],
        "runs": [],
        "errors": [],
    }
    try:
        report["system"] = system_info(ollama, runner, smi_path)
    except CheckError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    for tag in tags:
        try:
            report["installs"].append(ensure_model(ollama, tag, snap["models"], pull=not args.no_pull))
            print(f"running {len(items)} questions on {tag} ...", file=sys.stderr, flush=True)
            report["runs"].append(run_model(ollama, tag, snap, items, smi=smi_path, proc=proc))
        except CheckError as exc:
            report["errors"].append({"model": tag, "error": str(exc)})
            print(f"ERROR {tag}: {exc}", file=sys.stderr)
    report["finished_utc"] = datetime.now(_UTC).isoformat(timespec="seconds")
    args.out.write_text(json.dumps(report, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    for run in report["runs"]:
        s = run["summary"]
        print(
            f"{run['model']}: fully_on_gpu={run['fully_on_gpu']} ({run['ollama_ps_processor_after_run']}), "
            f"VRAM peak {run['vram_peak_mb']} MB (model {run['vram_model_mb']} MB), "
            f"Ollama RAM peak {run['ollama_ram_peak_mb']} MB, {s['gen_tokens_per_s']} tok/s, "
            f"p50/p95 {s['latency_ms_p50'] / 1000:.1f}/{s['latency_ms_p95'] / 1000:.1f} s, "
            f"truncated {s['truncated_at_num_predict']}"
        )
    print(f"\nWrote {args.out.resolve()}. Paste the whole file back to the OpsAtlas session.")
    return 1 if report["errors"] else 0


def ollama_host_url(host: str) -> str:
    """Client URL from ``$OLLAMA_HOST`` (which may be a server bind address such as ``0.0.0.0:11434``)."""
    host = host.strip()
    if not host:
        return DEFAULT_BASE_URL
    url = host if host.startswith(("http://", "https://")) else f"http://{host}"
    url = url.replace("://0.0.0.0", "://127.0.0.1")
    return url if re.search(r":\d+$", url.rstrip("/")) else f"{url.rstrip('/')}:11434"


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
