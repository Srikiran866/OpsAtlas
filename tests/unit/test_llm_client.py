"""opsatlas.llm.client and opsatlas.llm.fake (T-034)."""

from __future__ import annotations

import json
import threading
import urllib.error
from collections.abc import Iterator, Mapping
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from opsatlas.config import LlmConfig, load_llm_config
from opsatlas.llm.client import (
    Completion,
    DerivedModel,
    HttpStatusError,
    LlmError,
    LlmRequestError,
    LlmUnavailableError,
    Message,
    ModelPin,
    ModelPinError,
    OllamaProvider,
    derive_request,
    load_pins,
    pins_from_mapping,
    provider_from_config,
    urllib_transport,
)
from opsatlas.llm.fake import FakeProvider

from .conftest import REPO, THRESHOLDS

LLM_YAML = REPO / "config" / "llm.yaml"
DIGEST = "a" * 64
OTHER = "b" * 64
CFG = LlmConfig(temperature=0.0, seed=42, num_ctx=4096, num_predict=384, timeout_s=30, retries=2)

CHAT_REPLY = {
    "model": "m:1",
    "message": {"role": "assistant", "content": "SELECT 1"},
    "done_reason": "stop",
    "total_duration": 2_000_000_000,
    "load_duration": 100_000_000,
    "prompt_eval_count": 120,
    "prompt_eval_duration": 500_000_000,
    "eval_count": 20,
    "eval_duration": 1_000_000_000,
}


class ScriptedTransport:
    """Records requests; answers /api/tags with ``digest`` and /api/chat from a queue."""

    def __init__(self, chat: list[object] | None = None, digest: str | None = DIGEST) -> None:
        self.chat = list(chat or [CHAT_REPLY])
        self.digest = digest
        self.calls: list[tuple[str, str, Mapping[str, Any] | None, float]] = []

    def __call__(self, method: str, url: str, body: Mapping[str, Any] | None, timeout: float) -> Mapping[str, Any]:
        self.calls.append((method, url, body, timeout))
        if url.endswith("/api/tags"):
            models = [] if self.digest is None else [{"name": "m:1", "model": "m:1", "digest": self.digest}]
            return {"models": [{"name": "other:1", "digest": OTHER}, *models]}
        nxt = self.chat.pop(0)
        if isinstance(nxt, BaseException):
            raise nxt
        assert isinstance(nxt, dict)
        return nxt


SLEEPS: list[float] = []


def _provider(transport: ScriptedTransport, think: bool | None = None, cfg: LlmConfig = CFG) -> OllamaProvider:
    SLEEPS.clear()
    return OllamaProvider(
        ModelPin("m:1", DIGEST, 10, think), cfg, base_url="http://h:1/", transport=transport, sleep=SLEEPS.append
    )


# -- data types ---------------------------------------------------------------------------------


def test_message_rejects_unknown_role() -> None:
    with pytest.raises(ValueError, match="role"):
        Message("tool", "x")  # type: ignore[arg-type]
    assert Message("user", "hi").as_dict() == {"role": "user", "content": "hi"}


def test_completion_tokens_per_s_and_truncated() -> None:
    c = Completion("x", "m", 10, 20, 1000.0, eval_ms=500.0, done_reason="length")
    assert c.tokens_per_s == pytest.approx(40.0)
    assert c.truncated
    assert Completion("x", "m", 1, 2, 3.0).tokens_per_s == 0.0


@pytest.mark.parametrize(
    ("tag", "digest", "size"),
    [("nocolon", DIGEST, 1), ("m:1", "abc", 1), ("m:1", "A" * 64, 1), ("m:1", DIGEST, 0)],
)
def test_model_pin_validation(tag: str, digest: str, size: int) -> None:
    with pytest.raises(ModelPinError):
        ModelPin(tag, digest, size)


# -- pins file ----------------------------------------------------------------------------------


def _pins_raw(**over: object) -> dict[str, Any]:
    raw: dict[str, Any] = {
        "provider": "ollama",
        "base_url": "http://127.0.0.1:11434",
        "active": "m:1",
        "models": {"m:1": {"digest": DIGEST, "size_bytes": 5, "think": False}},
    }
    raw.update(over)
    return raw


def test_repo_pins_cover_the_three_candidates() -> None:
    pins = load_pins(LLM_YAML)
    assert set(pins.models) == {"qwen3.5:4b", "qwen3.5:4b-text", "qwen2.5-coder:3b", "phi4-mini:3.8b"}
    assert pins.active in pins.models
    assert pins.pin("qwen3.5:4b").think is False  # thinking mode disabled (T-034)
    assert pins.pin("qwen2.5-coder:3b").think is None
    for pin in pins.models.values():
        assert len(pin.digest) == 64
        assert pin.size_bytes < 4 * 1024**3  # every candidate's weights fit a 4 GB card


def test_pins_parse_and_lookup() -> None:
    pins = pins_from_mapping(_pins_raw())
    assert pins.pin().tag == "m:1" and pins.base_url == "http://127.0.0.1:11434"
    with pytest.raises(ModelPinError, match="not pinned"):
        pins.pin("x:1")


@pytest.mark.parametrize(
    ("over", "msg"),
    [
        ({"provider": "openai"}, "provider"),
        ({"base_url": "ftp://x"}, "base_url"),
        ({"active": "x:1"}, "active"),
        ({"models": {}}, "no models"),
        ({"models": {"m:1": "x"}}, "mapping"),
        ({"models": {"m:1": {"digest": DIGEST, "size_bytes": 5, "think": "no"}}}, "think"),
        ({"models": {"m:1": {"digest": DIGEST, "size_bytes": "5"}}}, "size_bytes"),
    ],
)
def test_pins_reject_bad_config(over: dict[str, object], msg: str) -> None:
    with pytest.raises(ModelPinError, match=msg):
        pins_from_mapping(_pins_raw(**over))


def test_pins_missing_key_and_file(tmp_path: Path) -> None:
    raw = _pins_raw()
    del raw["active"]
    with pytest.raises(ModelPinError, match="missing"):
        pins_from_mapping(raw)
    with pytest.raises(ModelPinError, match="not found"):
        load_pins(tmp_path / "none.yaml")
    bad = tmp_path / "bad.yaml"
    bad.write_text("- a\n", encoding="utf-8")
    with pytest.raises(ModelPinError, match="not a mapping"):
        load_pins(bad)


# -- Ollama provider ------------------------------------------------------------------------------


def test_chat_verifies_digest_once_then_returns_counts() -> None:
    t = ScriptedTransport(chat=[CHAT_REPLY, CHAT_REPLY])
    p = _provider(t)
    c = p.chat([Message("user", "q")])
    p.chat([Message("user", "q")])
    assert [u.rsplit("/", 1)[-1] for _, u, _, _ in t.calls] == ["tags", "chat", "chat"]
    assert t.calls[0][1] == "http://h:1/api/tags"
    assert c.text == "SELECT 1" and c.prompt_tokens == 120 and c.completion_tokens == 20
    assert c.total_ms == pytest.approx(2000) and c.eval_ms == pytest.approx(1000) and c.load_ms == pytest.approx(100)
    assert c.tokens_per_s == pytest.approx(20.0) and c.wall_ms >= 0 and not c.truncated


def test_request_body_carries_config_and_think_flag() -> None:
    t = ScriptedTransport()
    body = _provider(t, think=False).request_body([Message("system", "s"), Message("user", "u")])
    assert body["options"] == {"temperature": 0.0, "seed": 42, "num_ctx": 4096, "num_predict": 384}
    assert body["stream"] is False and body["think"] is False and body["model"] == "m:1"
    assert body["messages"][1] == {"role": "user", "content": "u"}
    assert "think" not in _provider(t, think=None).request_body([Message("user", "u")])


def test_timeout_from_config_is_passed_to_transport() -> None:
    t = ScriptedTransport()
    _provider(t).chat([Message("user", "q")])
    assert {timeout for *_, timeout in t.calls} == {30.0}


def test_digest_mismatch_is_refused_and_nothing_is_generated() -> None:
    t = ScriptedTransport(digest=OTHER)
    with pytest.raises(ModelPinError, match="differs"):
        _provider(t).chat([Message("user", "q")])
    assert all(not u.endswith("/api/chat") for _, u, _, _ in t.calls)


def test_missing_model_is_refused() -> None:
    with pytest.raises(ModelPinError, match="not installed"):
        _provider(ScriptedTransport(digest=None)).verify()


def test_tags_reply_without_models_list() -> None:
    def transport(method: str, url: str, body: Mapping[str, Any] | None, timeout: float) -> Mapping[str, Any]:
        return {"oops": 1}

    p = OllamaProvider(ModelPin("m:1", DIGEST, 1), CFG, base_url="http://h", transport=transport)
    with pytest.raises(LlmRequestError, match="models list"):
        p.verify()


def test_transport_errors_are_retried_with_backoff() -> None:
    t = ScriptedTransport(chat=[urllib.error.URLError("refused"), HttpStatusError(503, "busy"), CHAT_REPLY])
    p = _provider(t)
    assert p.chat([Message("user", "q")]).text == "SELECT 1"
    assert SLEEPS == [1.0, 2.0]


def test_gives_up_after_configured_retries() -> None:
    t = ScriptedTransport(chat=[TimeoutError("t")] * 3)
    p = _provider(t)
    with pytest.raises(LlmUnavailableError, match="3 attempts"):
        p.chat([Message("user", "q")])
    assert len(SLEEPS) == 2


def test_zero_retries_means_one_attempt() -> None:
    cfg = LlmConfig(0.0, 1, 4096, 10, 5, 0)
    t = ScriptedTransport(chat=[ConnectionError("x")])
    with pytest.raises(LlmUnavailableError, match="1 attempts"):
        _provider(t, cfg=cfg).chat([Message("user", "q")])


def test_client_errors_are_not_retried() -> None:
    t = ScriptedTransport(chat=[HttpStatusError(404, "model not found"), CHAT_REPLY])
    p = _provider(t)
    with pytest.raises(LlmRequestError, match="404"):
        p.chat([Message("user", "q")])
    assert SLEEPS == []


def test_malformed_chat_reply() -> None:
    t = ScriptedTransport(chat=[{"message": {"role": "assistant"}}])
    with pytest.raises(LlmRequestError, match="no message content"):
        _provider(t).chat([Message("user", "q")])


def test_non_json_reply_is_a_request_error() -> None:
    t = ScriptedTransport(chat=[json.JSONDecodeError("x", "y", 0)])
    with pytest.raises(LlmRequestError, match="not JSON"):
        _provider(t).chat([Message("user", "q")])


def test_empty_messages_rejected() -> None:
    with pytest.raises(ValueError, match="at least one"):
        _provider(ScriptedTransport()).chat([])


def test_missing_counters_default_to_zero() -> None:
    t = ScriptedTransport(chat=[{"message": {"content": "x"}, "eval_count": True}])
    c = _provider(t).chat([Message("user", "q")])
    assert (c.prompt_tokens, c.completion_tokens, c.total_ms, c.model) == (0, 0, 0.0, "m:1")


def test_provider_from_config_verifies_now() -> None:
    pins = pins_from_mapping(_pins_raw())
    t = ScriptedTransport()
    p = provider_from_config(CFG, pins=pins, transport=t)
    assert p.model == "m:1" and len(t.calls) == 1
    with pytest.raises(ModelPinError):
        provider_from_config(CFG, pins=pins, transport=ScriptedTransport(digest=OTHER))


# -- real HTTP through urllib -------------------------------------------------------------------


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:
        return

    def _send(self, code: int, payload: object) -> None:
        data = json.dumps(payload).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        if self.path == "/api/tags":
            self._send(200, {"models": [{"name": "m:1", "digest": DIGEST}]})
        elif self.path == "/list":
            self._send(200, [1, 2])
        else:
            self._send(404, {"error": "nope"})

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self._send(200, {**CHAT_REPLY, "message": {"content": body["messages"][-1]["content"].upper()}})


@pytest.fixture
def server() -> Iterator[str]:
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        yield f"http://127.0.0.1:{srv.server_address[1]}"
    finally:
        srv.shutdown()
        srv.server_close()


def test_urllib_transport_round_trip(server: str) -> None:
    p = OllamaProvider(ModelPin("m:1", DIGEST, 1), CFG, base_url=server)
    assert p.chat([Message("user", "select")]).text == "SELECT"


def test_urllib_transport_http_error_and_non_object(server: str) -> None:
    with pytest.raises(HttpStatusError) as ei:
        urllib_transport("GET", f"{server}/missing", None, 5.0)
    assert ei.value.status == 404
    with pytest.raises(LlmRequestError, match="JSON object"):
        urllib_transport("GET", f"{server}/list", None, 5.0)


def test_unreachable_server_is_unavailable() -> None:
    cfg = LlmConfig(0.0, 1, 4096, 10, 2, 0)
    p = OllamaProvider(ModelPin("m:1", DIGEST, 1), cfg, base_url="http://127.0.0.1:9")
    with pytest.raises(LlmUnavailableError):
        p.verify()


# -- fake provider ------------------------------------------------------------------------------


def test_fake_provider_script_and_function() -> None:
    fake = FakeProvider(["a b", "c"])
    assert fake.chat([Message("user", "x y z")]).prompt_tokens == 3
    assert fake.chat([Message("user", "q")]).text == "c"
    assert len(fake.calls) == 2 and fake.model == "fake:1"
    with pytest.raises(LlmError, match="no scripted reply"):
        fake.chat([Message("user", "q")])
    echo = FakeProvider(lambda msgs: msgs[-1].content)
    c = echo.chat([Message("user", "hello world")])
    assert c.text == "hello world" and c.completion_tokens == 2 and c.tokens_per_s > 0


# -- config ---------------------------------------------------------------------------------------


def test_repo_llm_config() -> None:
    cfg = load_llm_config(THRESHOLDS)
    assert cfg.temperature == 0.0 and isinstance(cfg.seed, int)
    assert cfg.num_predict < cfg.num_ctx


# -- derived (text-only) models: review test-step3-r1 F4 -------------------------------------------

BLOB = "sha256:" + "c" * 64
DERIVE = {
    "base": "m:1",
    "model_blob": BLOB,
    "template": "{{ .Prompt }}",
    "renderer": "qwen3.5",
    "parser": "qwen3.5",
    "parameters": {"top_k": 20, "top_p": 0.95},
}


def _derived_raw(**derive_over: object) -> dict[str, Any]:
    models = {
        "m:1": {"digest": DIGEST, "size_bytes": 5, "think": False},
        "m:1-text": {"digest": OTHER, "size_bytes": 4, "think": False, "derive": {**DERIVE, **derive_over}},
    }
    return _pins_raw(models=models)


def test_derived_pin_parses_and_builds_the_create_request() -> None:
    pin = pins_from_mapping(_derived_raw()).pin("m:1-text")
    assert pin.derive == DerivedModel("m:1", BLOB, "{{ .Prompt }}", "qwen3.5", "qwen3.5", {"top_k": 20, "top_p": 0.95})
    assert derive_request(pin) == {
        "model": "m:1-text",
        "files": {"model.gguf": BLOB},
        "template": "{{ .Prompt }}",
        "renderer": "qwen3.5",
        "parser": "qwen3.5",
        "parameters": {"top_k": 20, "top_p": 0.95},
        "stream": False,
    }


def test_derive_request_needs_a_recipe() -> None:
    with pytest.raises(ModelPinError, match="no derive recipe"):
        derive_request(ModelPin("m:1", DIGEST, 1))


@pytest.mark.parametrize(
    ("over", "msg"),
    [
        ({"model_blob": "sha256:abc"}, "model_blob"),
        ({"model_blob": "md5:" + "c" * 64}, "model_blob"),
        ({"base": "nocolon"}, "derive.base"),
        ({"base": "x:9"}, "pinned, non-derived"),
        ({"parameters": {"a": True}}, "parameters"),
        ({"parameters": ["x"]}, "parameters"),
    ],
)
def test_bad_derive_recipes(over: dict[str, object], msg: str) -> None:
    with pytest.raises(ModelPinError, match=msg):
        pins_from_mapping(_derived_raw(**over))


def test_derive_must_be_a_mapping_with_all_keys() -> None:
    raw = _derived_raw()
    raw["models"]["m:1-text"]["derive"] = "qwen3.5:4b"
    with pytest.raises(ModelPinError, match="must be a mapping"):
        pins_from_mapping(raw)
    raw["models"]["m:1-text"]["derive"] = {k: v for k, v in DERIVE.items() if k != "renderer"}
    with pytest.raises(ModelPinError, match="missing"):
        pins_from_mapping(raw)


def test_derived_base_cannot_itself_be_derived() -> None:
    raw = _derived_raw()
    raw["models"]["m:1-text2"] = {"digest": OTHER, "size_bytes": 4, "derive": {**DERIVE, "base": "m:1-text"}}
    with pytest.raises(ModelPinError, match="non-derived"):
        pins_from_mapping(raw)


def test_create_derived_posts_the_recipe_then_verifies() -> None:
    t = ScriptedTransport(chat=[{"status": "success"}])
    pin = ModelPin("m:1", DIGEST, 10, False, DerivedModel("b:1", BLOB, "t", "r", "p", {}))
    prov = OllamaProvider(pin, CFG, base_url="http://h:1", transport=t)
    prov.create_derived()
    assert [(m, u.rsplit("/", 1)[-1]) for m, u, _, _ in t.calls] == [("POST", "create"), ("GET", "tags")]
    assert t.calls[0][2] == derive_request(pin) and prov._verified


def test_create_derived_failure_is_reported() -> None:
    t = ScriptedTransport(chat=[{"status": "error: blob not found"}])
    pin = ModelPin("m:1", DIGEST, 10, False, DerivedModel("b:1", BLOB, "t", "r", "p", {}))
    with pytest.raises(LlmRequestError, match="did not succeed"):
        OllamaProvider(pin, CFG, base_url="http://h:1", transport=t).create_derived()


def test_create_derived_with_wrong_digest_is_refused() -> None:
    t = ScriptedTransport(chat=[{"status": "success"}], digest=OTHER)
    pin = ModelPin("m:1", DIGEST, 10, False, DerivedModel("b:1", BLOB, "t", "r", "p", {}))
    with pytest.raises(ModelPinError, match="differs from the pin"):
        OllamaProvider(pin, CFG, base_url="http://h:1", transport=t).create_derived()


def test_repo_text_pin_derives_from_the_bakeoff_winner_and_disables_thinking() -> None:
    pins = load_pins(LLM_YAML)
    text = pins.pin("qwen3.5:4b-text")
    assert text.derive is not None and text.derive.base == "qwen3.5:4b"
    assert text.think is False and text.size_bytes < pins.pin("qwen3.5:4b").size_bytes
    assert _provider_for(text).request_body([Message("user", "q")])["think"] is False


def _provider_for(pin: ModelPin) -> OllamaProvider:
    return OllamaProvider(pin, CFG, base_url="http://h:1", transport=ScriptedTransport())
