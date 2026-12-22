"""Run the SQL tool over golden-style items and write one prediction per line (T-034/T-036 bake-off runner).

This module only PRODUCES predictions (status, SQL, rows, attempts, timings, tokens); scoring against
``expected_result`` is the tester's job (eval/answer_match.py, eval/run.py).

    python -m opsatlas.sql.predict --model qwen2.5-coder:3b --out /tmp/pred.jsonl \
        [--items data/sql/golden_sql.jsonl] [--ids SQL-001,SQL-014] [--max-repairs 2]

Needs the local Postgres (PGHOST, default /tmp/pg) with the persona login roles, the arctic-embed-s model
in build/models/fastembed, and Ollama with the pinned model (config/llm.yaml; digest is verified).
The last line of stdout is a JSON summary: items, mean/p50/p95 latency, generation tokens/s and the
peak resident memory of the Ollama server + model runner processes sampled every 200 ms (Linux /proc).
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import threading
from collections import Counter
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import asdict
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from opsatlas.config import load_llm_config, load_repair_max_retries, load_sql_config
from opsatlas.llm.client import DEFAULT_LLM_PATH, load_pins, provider_from_config
from opsatlas.sql.catalog import load_catalog, load_roles
from opsatlas.sql.executor import ExecutorLimits
from opsatlas.sql.generator import SqlGenerator
from opsatlas.sql.guard import guard_for
from opsatlas.sql.linker import linker_for
from opsatlas.sql.tool import SqlTool, ToolResult, bind_executor
from opsatlas.store.session import DbTarget, load_persona_contexts, open_persona_session

DEFAULT_ITEMS = Path("data/sql/golden_sql.jsonl")
PROC = Path("/proc")
SAMPLE_INTERVAL_S = 0.2


# Ollama's server plus its model runner (llama-server on Ollama 0.40; older builds use the names below).
OLLAMA_PROCESSES = frozenset({"ollama", "llama-server", "ollama_llama_se", "ollama_runner"})


def process_rss_mb(names: frozenset[str], proc: Path = PROC) -> float:
    """Summed VmRSS (MB) of every process whose ``comm`` is in ``names``; 0.0 if none or no /proc."""
    total_kb = 0
    for d in proc.glob("[0-9]*"):
        try:
            if (d / "comm").read_text(encoding="utf-8").strip() not in names:
                continue
            for line in (d / "status").read_text(encoding="utf-8").splitlines():
                if line.startswith("VmRSS:"):
                    total_kb += int(line.split()[1])
                    break
        except (OSError, ValueError, IndexError):
            continue
    return total_kb / 1024


class PeakSampler:
    """Background sampler of ``process_rss_mb(names)``; ``peak_mb`` holds the maximum seen."""

    def __init__(self, names: frozenset[str], interval_s: float = SAMPLE_INTERVAL_S) -> None:
        self.names = names
        self.interval_s = interval_s
        self.peak_mb = 0.0
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)

    def _loop(self) -> None:
        while not self._stop.is_set():
            self.peak_mb = max(self.peak_mb, process_rss_mb(self.names))
            self._stop.wait(self.interval_s)

    def __enter__(self) -> PeakSampler:
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._stop.set()
        self._thread.join()


def _jsonable(v: object) -> object:
    if isinstance(v, Decimal):
        return float(v)
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    return v


def prediction_row(item: Mapping[str, Any], res: ToolResult) -> dict[str, Any]:
    out = res.as_result()
    if "rows" in out:
        out["rows"] = [[_jsonable(v) for v in r] for r in out["rows"]]
    return {
        "id": item.get("id"),
        "persona": res.persona_id,
        "role": res.role,
        "model": res.model,
        "status": res.status.value,
        "refusal": res.status.is_refusal,
        "sql": res.sql,
        "result": out,
        "truncated": res.truncated,
        "refusal_reason": res.refusal_reason,
        "linked_tables": list(res.linked_tables),
        "attempts": [asdict(a) for a in res.attempts],
        "repairs_used": res.repairs_used,
        "total_ms": res.total_ms,
        "timings": res.timings,
        "prompt_tokens": res.prompt_tokens,
        "completion_tokens": res.completion_tokens,
        "tokens_per_s": res.tokens_per_s,
    }


def summarise(rows: Sequence[Mapping[str, Any]], *, model: str, digest: str, peak_rss_mb: float) -> dict[str, Any]:
    lat = sorted(float(r["total_ms"]) for r in rows)
    gen_tokens = sum(sum(a["completion_tokens"] for a in r["attempts"]) for r in rows)
    eval_ms = sum(sum(a["eval_ms"] for a in r["attempts"]) for r in rows)

    def pct(p: float) -> float:
        return lat[min(len(lat) - 1, round(p * (len(lat) - 1)))] if lat else 0.0

    return {
        "model": model,
        "digest": digest,
        "items": len(rows),
        "status_counts": dict(sorted(Counter(str(r["status"]) for r in rows).items())),
        "latency_ms_mean": statistics.fmean(lat) if lat else 0.0,
        "latency_ms_p50": pct(0.5),
        "latency_ms_p95": pct(0.95),
        "gen_tokens_per_s": gen_tokens / (eval_ms / 1000) if eval_ms > 0 else 0.0,
        "repairs_used": sum(int(r["repairs_used"]) for r in rows),
        "peak_ollama_rss_mb": peak_rss_mb,
    }


@contextmanager
def _closing_all(conns: dict[str, Any]) -> Iterator[dict[str, Any]]:
    try:
        yield conns
    finally:
        for c in conns.values():
            c.close()


def main(argv: Sequence[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    ap.add_argument("--model", help="pinned tag from config/llm.yaml (default: its 'active' model)")
    ap.add_argument("--items", type=Path, default=DEFAULT_ITEMS)
    ap.add_argument("--ids", help="comma-separated item ids (default: all)")
    ap.add_argument("--max-repairs", type=int, help="override sql.repair_max_retries (ablation N=0/1/2)")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--llm-config", type=Path, default=DEFAULT_LLM_PATH)
    args = ap.parse_args(argv)

    from opsatlas.embed.fastembed_impl import FastEmbedder  # heavy import, only for real runs
    from opsatlas.embed.registry import get_spec

    items = [json.loads(ln) for ln in args.items.read_text(encoding="utf-8").splitlines() if ln.strip()]
    if args.ids:
        wanted = [i.strip() for i in args.ids.split(",") if i.strip()]
        by_id = {it["id"]: it for it in items}
        missing = [i for i in wanted if i not in by_id]
        if missing:
            ap.error(f"unknown ids {missing}")
        items = [by_id[i] for i in wanted]

    sql_cfg, llm_cfg = load_sql_config(), load_llm_config()
    max_repairs = load_repair_max_retries() if args.max_repairs is None else args.max_repairs
    pins = load_pins(args.llm_config)
    provider = provider_from_config(llm_cfg, pins=pins, tag=args.model)
    generator = SqlGenerator(provider, allowed_functions=sql_cfg.allowed_functions)
    roles_raw = load_roles()
    personas = load_persona_contexts()
    target = DbTarget.from_env()
    limits = ExecutorLimits.from_config(sql_cfg)
    embedder = FastEmbedder(get_spec("arctic-embed-s"))
    tools: dict[str, SqlTool] = {}
    rows: list[dict[str, Any]] = []
    args.out.parent.mkdir(parents=True, exist_ok=True)
    sampler = PeakSampler(OLLAMA_PROCESSES)
    with _closing_all({}) as conns, sampler, args.out.open("w", encoding="utf-8") as fh:
        for item in items:
            persona = personas[item["persona"]]
            if persona.persona_id not in conns:
                conns[persona.persona_id] = open_persona_session(
                    persona, target=target, statement_timeout_ms=sql_cfg.statement_timeout_ms
                )
            conn = conns[persona.persona_id]
            if persona.role not in tools:
                catalog = load_catalog(conn, persona.role, persona.login_role, roles_raw)
                conn.rollback()
                tools[persona.role] = SqlTool(
                    catalog=catalog,
                    linker=linker_for(catalog, embedder, sql_cfg),
                    generator=generator,
                    guard=guard_for(catalog, sql_cfg, roles_raw),
                    max_repairs=max_repairs,
                )
            res = tools[persona.role].run(item["question"], persona, bind_executor(conn, persona, limits))
            row = prediction_row(item, res)
            rows.append(row)
            fh.write(json.dumps(row, default=str) + "\n")
            fh.flush()
            line = f"{row['id']} {row['status']} {row['total_ms']:.0f} ms repairs={row['repairs_used']}"
            print(line, file=sys.stderr)
    summary = summarise(rows, model=provider.model, digest=provider.pin.digest, peak_rss_mb=sampler.peak_mb)
    summary["max_repairs"] = max_repairs
    print(json.dumps(summary))
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
