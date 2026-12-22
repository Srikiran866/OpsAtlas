"""opsatlas.tools.laptop_snapshot: the bundled laptop-check input stays in sync with the product prompt."""

from __future__ import annotations

import json
from typing import Any

import pytest

from opsatlas.config import load_llm_config
from opsatlas.llm.client import load_pins
from opsatlas.llm.fake import FakeProvider
from opsatlas.sql.catalog import Catalog, ColumnInfo, TableInfo
from opsatlas.sql.generator import SqlGenerator
from opsatlas.store.session import load_persona_contexts
from opsatlas.tools import laptop_snapshot as ls

from .conftest import REPO
from .sql_fixtures import contract_catalog, golden_items, sql_cfg

SNAP: dict[str, Any] = json.loads(ls.DEFAULT_SNAPSHOT.read_text(encoding="utf-8"))


def test_bundled_snapshot_lists_the_fixed_items_in_order() -> None:
    assert [it["id"] for it in SNAP["items"]] == list(ls.LAPTOP_ITEMS)
    assert len(ls.LAPTOP_ITEMS) == 20 and len(set(ls.LAPTOP_ITEMS)) == 20
    golden = {g["id"]: g for g in golden_items()}
    for it in SNAP["items"]:
        g = golden[it["id"]]
        assert (it["question"], it["role"], it["persona"]) == (g["question"], g["role"], g["persona"])


def test_snapshot_carries_no_labels() -> None:
    text = ls.DEFAULT_SNAPSHOT.read_text(encoding="utf-8")
    for label in ("expected_sql", "expected_result", "answerable"):
        assert label not in text
    golden = {g["id"]: g for g in golden_items()}
    for it in SNAP["items"]:
        if golden[it["id"]].get("expected_sql"):
            assert golden[it["id"]]["expected_sql"] not in text


def test_messages_equal_what_the_generator_builds_now() -> None:
    """Fails when the prompt, the few-shot pool or the value hints change without rebuilding the snapshot."""
    gen = SqlGenerator(FakeProvider(["x"]), allowed_functions=sql_cfg().allowed_functions)
    personas = load_persona_contexts()
    catalogs = {role: ls.catalog_from_json(raw) for role, raw in SNAP["catalogs"].items()}
    for it in SNAP["items"]:
        msgs = gen.build_messages(it["question"], personas[it["persona"]], catalogs[it["role"]], it["linked_tables"])
        assert ls.messages_to_json(msgs) == it["messages"], it["id"]
    assert SNAP["prompt_sha256"] == ls.prompt_digest(SNAP["items"])


@pytest.mark.parametrize("role", sorted(SNAP["catalogs"]))
def test_snapshot_catalogs_equal_the_role_contract(role: str) -> None:
    """Same tables and columns as roles.yaml allows the role: nothing hidden is bundled."""
    snap_cat = ls.catalog_from_json(SNAP["catalogs"][role])
    contract = contract_catalog(role)
    assert snap_cat.table_names() == contract.table_names()
    for t in contract.table_names():
        assert snap_cat.tables[t].column_names == contract.tables[t].column_names, t


def test_snapshot_models_and_options_match_the_config() -> None:
    pins, cfg = load_pins(REPO / "config" / "llm.yaml"), load_llm_config()
    assert SNAP["models_to_run"] == list(ls.LAPTOP_MODELS)
    for tag, spec in SNAP["models"].items():
        pin = pins.pin(tag)
        assert (spec["digest"], spec["size_bytes"], spec["think"]) == (pin.digest, pin.size_bytes, pin.think)
    assert SNAP["models"]["qwen3.5:4b-text"]["base"] == "qwen3.5:4b"
    assert SNAP["options"] == {
        "temperature": cfg.temperature,
        "seed": cfg.seed,
        "num_ctx": cfg.num_ctx,
        "num_predict": cfg.num_predict,
    }
    assert SNAP["timeout_s"] == cfg.timeout_s


def test_catalog_json_round_trip() -> None:
    cat = Catalog("r", {"t": TableInfo("t", (ColumnInfo("a", "text", "note"), ColumnInfo("b", "integer")), "tc")})
    assert ls.catalog_from_json(ls.catalog_to_json(cat)) == cat


def test_build_snapshot_assembles_items_and_digest() -> None:
    from opsatlas.llm.client import Message

    pins, cfg = load_pins(REPO / "config" / "llm.yaml"), load_llm_config()
    cat = Catalog("r", {"t": TableInfo("t", (ColumnInfo("a", "text"),))})
    items = [{"id": "X-1", "role": "r", "persona": "p", "question": "q?"}]
    msgs = {"X-1": [Message("system", "s"), Message("user", "q?")]}
    snap = ls.build_snapshot(items, {"r": cat}, msgs, {"X-1": ["t"]}, pins=pins, cfg=cfg, models=["qwen3.5:4b"])
    assert snap["items"][0]["messages"] == [{"role": "system", "content": "s"}, {"role": "user", "content": "q?"}]
    assert snap["models"] == {
        "qwen3.5:4b": {
            "digest": pins.pin("qwen3.5:4b").digest,
            "size_bytes": pins.pin("qwen3.5:4b").size_bytes,
            "think": False,
            "base": None,
            "create": None,
        }
    }
    assert snap["prompt_sha256"] == ls.prompt_digest(snap["items"]) and snap["schema_version"] == 1


def test_build_snapshot_adds_the_base_of_a_derived_model() -> None:
    pins, cfg = load_pins(REPO / "config" / "llm.yaml"), load_llm_config()
    snap = ls.build_snapshot([], {}, {}, {}, pins=pins, cfg=cfg, models=["qwen3.5:4b-text"])
    assert set(snap["models"]) == {"qwen3.5:4b-text", "qwen3.5:4b"}
    derive = pins.pin("qwen3.5:4b-text").derive
    assert derive is not None
    assert snap["models"]["qwen3.5:4b-text"]["create"]["files"] == {"model.gguf": derive.model_blob}
    assert snap["models"]["qwen3.5:4b"]["create"] is None
