"""Build the bundled input of the laptop check (``laptop_snapshot.json``, review test-step3-r1).

The laptop check (opsatlas.tools.laptop_check) must run on the dev laptop with Ollama only: no
Postgres, no embedding model, no third-party Python packages. So everything the generator would build
is frozen here, on the dev VM, into one JSON file next to this module:

* the pinned models to measure (tag, digest, size, think flag, the ``/api/create`` body of a derived
  text-only tag) from ``config/llm.yaml``;
* the generation options (temperature, seed, num_ctx, num_predict, timeout) from
  ``config/thresholds.yaml`` (``llm`` section);
* for each of the ``LAPTOP_ITEMS`` golden questions: the exact chat messages ``SqlGenerator`` builds
  (system prompt with the persona role's linked schema, few-shot turns, the question) after the
  product linker (``sql.linker_top_k``) picked the tables; and
* each role's catalog (table/column names, types, comments) so a unit test can rebuild every message
  list from the snapshot and fail when the prompt, examples or hints change without a rebuild.

Only question text and visible schema go into the file; expected SQL and results stay in
``data/sql/golden_sql.jsonl``.

    PGHOST=/tmp/pg python3 -m opsatlas.tools.laptop_snapshot [--out src/opsatlas/tools/laptop_snapshot.json]
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from opsatlas.config import LlmConfig, load_llm_config, load_sql_config
from opsatlas.llm.client import DEFAULT_LLM_PATH, LlmPins, Message, derive_request, load_pins
from opsatlas.sql.catalog import Catalog, ColumnInfo, TableInfo

HERE = Path(__file__).resolve().parent
DEFAULT_SNAPSHOT = HERE / "laptop_snapshot.json"
SCHEMA_VERSION = 1
GOLDEN = Path("data/sql/golden_sql.jsonl")
# 20 fixed golden items: every 8th item from SQL-001 (spread over roles and difficulty), the five items
# that hit num_predict in the bake-off (F4: 057, 076, 113, 114, 115), SQL-089/090 (easy false refusal /
# F3-type), and three unanswerable items (014 refused, 054 and 093 for refusal behaviour).
# 8 finance, 6 sre, 6 support; 8 easy / 6 medium / 6 hard by the golden labels.
LAPTOP_ITEMS: tuple[str, ...] = (
    "SQL-001", "SQL-009", "SQL-014", "SQL-017", "SQL-025", "SQL-033", "SQL-041", "SQL-054", "SQL-057", "SQL-065",
    "SQL-073", "SQL-076", "SQL-089", "SQL-090", "SQL-093", "SQL-097", "SQL-105", "SQL-113", "SQL-114", "SQL-115",
)  # fmt: skip
# Measured on the laptop: the text-only build the product would run, then the bake-off tag for comparison.
LAPTOP_MODELS: tuple[str, ...] = ("qwen3.5:4b-text", "qwen3.5:4b")
EXAMPLE_PERSONA_NOTE = "messages are built for the item's golden persona (employee and team id in the last turn)"


def catalog_to_json(catalog: Catalog) -> dict[str, Any]:
    return {
        "role": catalog.role,
        "tables": [
            {
                "name": t.name,
                "comment": t.comment,
                "columns": [{"name": c.name, "type": c.data_type, "comment": c.comment} for c in t.columns],
            }
            for t in (catalog.tables[n] for n in catalog.table_names())
        ],
    }


def catalog_from_json(raw: Mapping[str, Any]) -> Catalog:
    tables = {
        str(t["name"]): TableInfo(
            str(t["name"]),
            tuple(ColumnInfo(str(c["name"]), str(c["type"]), c.get("comment")) for c in t["columns"]),
            t.get("comment"),
        )
        for t in raw["tables"]
    }
    return Catalog(str(raw["role"]), tables)


def messages_to_json(messages: Sequence[Message]) -> list[dict[str, str]]:
    return [m.as_dict() for m in messages]


def prompt_digest(items: Sequence[Mapping[str, Any]]) -> str:
    """sha256 over every item's messages: one value to compare runs made from different snapshots."""
    h = hashlib.sha256()
    for it in items:
        h.update(json.dumps(it["messages"], sort_keys=True, ensure_ascii=False).encode("utf-8"))
    return h.hexdigest()


def models_block(pins: LlmPins, tags: Sequence[str]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for tag in tags:
        pin = pins.pin(tag)
        out[tag] = {
            "digest": pin.digest,
            "size_bytes": pin.size_bytes,
            "think": pin.think,
            "base": pin.derive.base if pin.derive else None,
            "create": derive_request(pin) if pin.derive else None,
        }
        if pin.derive:
            base = pins.pin(pin.derive.base)
            out.setdefault(base.tag, {"digest": base.digest, "size_bytes": base.size_bytes, "think": base.think})
    for spec in out.values():
        spec.setdefault("base", None)
        spec.setdefault("create", None)
    return out


def options_block(cfg: LlmConfig) -> dict[str, Any]:
    return {
        "options": {
            "temperature": cfg.temperature,
            "seed": cfg.seed,
            "num_ctx": cfg.num_ctx,
            "num_predict": cfg.num_predict,
        },
        "timeout_s": cfg.timeout_s,
    }


def build_snapshot(
    items: Sequence[Mapping[str, Any]],
    catalogs: Mapping[str, Catalog],
    messages: Mapping[str, Sequence[Message]],
    linked: Mapping[str, Sequence[str]],
    *,
    pins: LlmPins,
    cfg: LlmConfig,
    models: Sequence[str] = LAPTOP_MODELS,
) -> dict[str, Any]:
    """Pure assembly of the snapshot (the DB and embedder work happens in ``main``)."""
    rows = [
        {
            "id": str(it["id"]),
            "role": str(it["role"]),
            "persona": str(it["persona"]),
            "question": str(it["question"]),
            "linked_tables": list(linked[str(it["id"])]),
            "messages": messages_to_json(messages[str(it["id"])]),
        }
        for it in items
    ]
    return {
        "schema_version": SCHEMA_VERSION,
        "generated_by": "python3 -m opsatlas.tools.laptop_snapshot",
        "note": EXAMPLE_PERSONA_NOTE,
        "models_to_run": list(models),
        "models": models_block(pins, models),
        **options_block(cfg),
        "prompt_sha256": prompt_digest(rows),
        "catalogs": {role: catalog_to_json(c) for role, c in sorted(catalogs.items())},
        "items": rows,
    }


def main(argv: Sequence[str] | None = None) -> int:  # pragma: no cover - needs Postgres and the embedder
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    ap.add_argument("--out", type=Path, default=DEFAULT_SNAPSHOT)
    ap.add_argument("--llm-config", type=Path, default=DEFAULT_LLM_PATH)
    args = ap.parse_args(argv)

    from opsatlas.embed.fastembed_impl import FastEmbedder
    from opsatlas.embed.registry import get_spec
    from opsatlas.llm.fake import FakeProvider
    from opsatlas.sql.catalog import load_catalog, load_roles
    from opsatlas.sql.generator import SqlGenerator
    from opsatlas.sql.linker import linker_for
    from opsatlas.store.session import DbTarget, load_persona_contexts, open_persona_session

    by_id = {}
    for line in GOLDEN.read_text(encoding="utf-8").splitlines():
        if line.strip():
            row = json.loads(line)
            by_id[row["id"]] = row
    items = [by_id[i] for i in LAPTOP_ITEMS]
    sql_cfg, llm_cfg, pins = load_sql_config(), load_llm_config(), load_pins(args.llm_config)
    gen = SqlGenerator(FakeProvider(["unused"]), allowed_functions=sql_cfg.allowed_functions)
    roles_raw, personas, target = load_roles(), load_persona_contexts(), DbTarget.from_env()
    embedder = FastEmbedder(get_spec("arctic-embed-s"))
    catalogs: dict[str, Catalog] = {}
    messages: dict[str, list[Message]] = {}
    linked: dict[str, list[str]] = {}
    for it in items:
        persona = personas[it["persona"]]
        if persona.role not in catalogs:
            conn = open_persona_session(persona, target=target, statement_timeout_ms=sql_cfg.statement_timeout_ms)
            try:
                catalogs[persona.role] = load_catalog(conn, persona.role, persona.login_role, roles_raw)
            finally:
                conn.close()
        cat = catalogs[persona.role]
        tables = [t.name for t in linker_for(cat, embedder, sql_cfg).link(it["question"])]
        linked[it["id"]] = tables
        messages[it["id"]] = gen.build_messages(it["question"], persona, cat, tables)
    snap = build_snapshot(items, catalogs, messages, linked, pins=pins, cfg=llm_cfg)
    args.out.write_text(json.dumps(snap, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"wrote {args.out}: {len(items)} items, prompt_sha256 {snap['prompt_sha256'][:12]}")
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
