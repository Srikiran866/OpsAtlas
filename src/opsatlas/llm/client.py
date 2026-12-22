"""Local LLM runtime (T-034, ADR 0008): a provider protocol, the Ollama implementation and model pins.

* ``LlmProvider`` is what the SQL generator depends on: ``chat(messages) -> Completion``.
* ``OllamaProvider`` talks to a local Ollama server over HTTP with the standard library only
  (``urllib``), sends temperature, seed, ``num_ctx`` and ``num_predict`` from ``config/thresholds.yaml``
  (``llm`` section), retries transport failures, and returns the text with token counts and timings.
* ``ModelPin`` (``config/llm.yaml``) pins a model by tag AND digest. ``OllamaProvider.verify`` asks the
  server for the tag's digest and raises ``ModelPinError`` on any mismatch; ``chat`` verifies once
  before the first request, so an unverified model is never used.
* A pin may carry ``derive`` (``DerivedModel``): the tag is then built locally from a blob of an already
  pinned base model with ``POST /api/create`` (``derive_request``). Used for the text-only build of
  qwen3.5:4b that leaves out its vision projector (review test-step3-r1 F4, ADR 0008 addendum).
* ``FakeProvider`` (opsatlas.llm.fake) implements the protocol for tests.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, Protocol

import yaml

from opsatlas.config import LlmConfig

DEFAULT_LLM_PATH = Path("config/llm.yaml")
Role = Literal["system", "user", "assistant"]
_ROLES = frozenset({"system", "user", "assistant"})
_NS_PER_MS = 1_000_000
BACKOFF_S = (1.0, 2.0, 4.0)


class LlmError(RuntimeError):
    """Base class for runtime errors of the LLM layer."""


class LlmUnavailableError(LlmError):
    """The server could not be reached or kept failing after the configured retries."""


class LlmRequestError(LlmError):
    """The server rejected the request (HTTP 4xx) or returned a malformed reply; never retried."""


class ModelPinError(LlmError):
    """The model is not pinned, not installed, or its digest differs from the pin."""


@dataclass(frozen=True)
class Message:
    role: Role
    content: str

    def __post_init__(self) -> None:
        if self.role not in _ROLES:
            raise ValueError(f"unknown message role {self.role!r}")

    def as_dict(self) -> dict[str, str]:
        return {"role": self.role, "content": self.content}


@dataclass(frozen=True)
class Completion:
    """One model reply with the counters needed for latency and throughput reporting."""

    text: str
    model: str
    prompt_tokens: int
    completion_tokens: int
    total_ms: float
    load_ms: float = 0.0
    prompt_eval_ms: float = 0.0
    eval_ms: float = 0.0
    wall_ms: float = 0.0
    done_reason: str = ""

    @property
    def tokens_per_s(self) -> float:
        """Generation speed (eval_count / eval_duration); 0.0 when the server reported no eval time."""
        return self.completion_tokens / (self.eval_ms / 1000) if self.eval_ms > 0 else 0.0

    @property
    def truncated(self) -> bool:
        """True when generation stopped at ``num_predict`` rather than at a natural end."""
        return self.done_reason == "length"


class LlmProvider(Protocol):
    @property
    def model(self) -> str: ...

    def chat(self, messages: Sequence[Message]) -> Completion: ...


def _is_hex64(value: str) -> bool:
    return len(value) == 64 and all(c in "0123456789abcdef" for c in value)


@dataclass(frozen=True)
class DerivedModel:
    """Recipe for a tag built locally from one blob of a pinned base model (``POST /api/create``)."""

    base: str
    model_blob: str  # "sha256:<64 hex>"
    template: str
    renderer: str
    parser: str
    parameters: Mapping[str, float | int | str]

    def __post_init__(self) -> None:
        algo, _, hexpart = self.model_blob.partition(":")
        if algo != "sha256" or not _is_hex64(hexpart):
            raise ModelPinError(f"derive.model_blob must be 'sha256:<64 hex>', got {self.model_blob!r}")
        if not self.base or ":" not in self.base:
            raise ModelPinError(f"derive.base must be a pinned 'name:tag', got {self.base!r}")


@dataclass(frozen=True)
class ModelPin:
    tag: str
    digest: str
    size_bytes: int
    think: bool | None = None  # None: model has no thinking mode, the field is not sent
    derive: DerivedModel | None = None

    def __post_init__(self) -> None:
        if not self.tag or ":" not in self.tag:
            raise ModelPinError(f"model tag must be 'name:tag', got {self.tag!r}")
        if not _is_hex64(self.digest):
            raise ModelPinError(f"{self.tag}: digest must be 64 lowercase hex characters")
        if self.size_bytes <= 0:
            raise ModelPinError(f"{self.tag}: size_bytes must be > 0")


def derive_request(pin: ModelPin) -> dict[str, Any]:
    """``POST /api/create`` body that builds ``pin.tag`` from its base model's blob.

    The file key is fixed (``model.gguf``) because Ollama records it in the manifest, so it is part of
    the digest the pin checks.
    """
    if pin.derive is None:
        raise ModelPinError(f"{pin.tag} has no derive recipe")
    d = pin.derive
    return {
        "model": pin.tag,
        "files": {"model.gguf": d.model_blob},
        "template": d.template,
        "renderer": d.renderer,
        "parser": d.parser,
        "parameters": dict(d.parameters),
        "stream": False,
    }


def _parse_derive(tag: str, raw: object) -> DerivedModel | None:
    if raw is None:
        return None
    if not isinstance(raw, Mapping):
        raise ModelPinError(f"models.{tag}.derive must be a mapping")
    try:
        params = raw.get("parameters", {})
        if not isinstance(params, Mapping) or not all(
            isinstance(v, (int, float, str)) and not isinstance(v, bool) for v in params.values()
        ):
            raise ModelPinError(f"models.{tag}.derive.parameters must map names to numbers or strings")
        return DerivedModel(
            base=str(raw["base"]),
            model_blob=str(raw["model_blob"]),
            template=str(raw["template"]),
            renderer=str(raw["renderer"]),
            parser=str(raw["parser"]),
            parameters={str(k): v for k, v in params.items()},
        )
    except KeyError as exc:
        raise ModelPinError(f"models.{tag}.derive is missing {exc}") from exc


@dataclass(frozen=True)
class LlmPins:
    provider: str
    base_url: str
    active: str
    models: Mapping[str, ModelPin]

    def pin(self, tag: str | None = None) -> ModelPin:
        key = self.active if tag is None else tag
        if key not in self.models:
            raise ModelPinError(f"model {key!r} is not pinned in config/llm.yaml (pinned: {sorted(self.models)})")
        return self.models[key]


def pins_from_mapping(raw: Mapping[str, Any]) -> LlmPins:
    """Parse ``config/llm.yaml``; fails closed on any missing or malformed field."""
    try:
        provider, base_url, active, models = raw["provider"], raw["base_url"], raw["active"], raw["models"]
    except (KeyError, TypeError) as exc:
        raise ModelPinError(f"llm config is missing a required key: {exc}") from exc
    if provider != "ollama":
        raise ModelPinError(f"unsupported provider {provider!r}")
    if not isinstance(base_url, str) or not base_url.startswith(("http://", "https://")):
        raise ModelPinError(f"base_url must be an http(s) URL, got {base_url!r}")
    if not isinstance(models, Mapping) or not models:
        raise ModelPinError("llm config has no models")
    pins: dict[str, ModelPin] = {}
    for tag, spec in models.items():
        if not isinstance(spec, Mapping):
            raise ModelPinError(f"models.{tag} must be a mapping")
        think = spec.get("think")
        if think is not None and not isinstance(think, bool):
            raise ModelPinError(f"models.{tag}.think must be true, false or null")
        size = spec.get("size_bytes")
        if not isinstance(size, int) or isinstance(size, bool):
            raise ModelPinError(f"models.{tag}.size_bytes must be an integer")
        pins[str(tag)] = ModelPin(
            str(tag), str(spec.get("digest", "")), size, think, _parse_derive(str(tag), spec.get("derive"))
        )
    if active not in pins:
        raise ModelPinError(f"active model {active!r} is not in models")
    for pin in pins.values():
        if pin.derive is not None and (pin.derive.base not in pins or pins[pin.derive.base].derive is not None):
            raise ModelPinError(f"{pin.tag}: derive.base {pin.derive.base!r} must be a pinned, non-derived model")
    return LlmPins(str(provider), base_url.rstrip("/"), str(active), pins)


def load_pins(path: Path = DEFAULT_LLM_PATH) -> LlmPins:
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ModelPinError(f"llm config not found: {path}") from exc
    if not isinstance(raw, Mapping):
        raise ModelPinError(f"{path} is not a mapping")
    return pins_from_mapping(raw)


class HttpStatusError(Exception):
    """Raised by a transport for a non-2xx reply."""

    def __init__(self, status: int, body: str) -> None:
        super().__init__(f"HTTP {status}: {body[:200]}")
        self.status = status
        self.body = body


# (method, url, json body or None, timeout seconds) -> parsed JSON object
Transport = Callable[[str, str, Mapping[str, Any] | None, float], Mapping[str, Any]]


def urllib_transport(method: str, url: str, body: Mapping[str, Any] | None, timeout: float) -> Mapping[str, Any]:
    data = None if body is None else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, method=method, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # URL comes from config/llm.yaml
            payload = resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        raise HttpStatusError(exc.code, exc.read().decode("utf-8", "replace")) from exc
    parsed = json.loads(payload)
    if not isinstance(parsed, dict):
        raise LlmRequestError(f"expected a JSON object from {url}")
    return parsed


def _ms(raw: Mapping[str, Any], key: str) -> float:
    v = raw.get(key, 0)
    return float(v) / _NS_PER_MS if isinstance(v, (int, float)) and not isinstance(v, bool) else 0.0


def _count(raw: Mapping[str, Any], key: str) -> int:
    v = raw.get(key, 0)
    return int(v) if isinstance(v, int) and not isinstance(v, bool) else 0


class OllamaProvider:
    """``LlmProvider`` over Ollama's ``/api/chat`` (non-streaming)."""

    def __init__(
        self,
        pin: ModelPin,
        cfg: LlmConfig,
        *,
        base_url: str,
        transport: Transport = urllib_transport,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.pin = pin
        self.cfg = cfg
        self.base_url = base_url.rstrip("/")
        self._transport = transport
        self._sleep = sleep
        self._verified = False

    @property
    def model(self) -> str:
        return self.pin.tag

    def _request(self, method: str, path: str, body: Mapping[str, Any] | None) -> Mapping[str, Any]:
        url = f"{self.base_url}{path}"
        last: Exception | None = None
        for attempt in range(self.cfg.retries + 1):
            if attempt:
                self._sleep(BACKOFF_S[min(attempt - 1, len(BACKOFF_S) - 1)])
            try:
                return self._transport(method, url, body, float(self.cfg.timeout_s))
            except HttpStatusError as exc:
                if exc.status < 500:
                    raise LlmRequestError(f"{method} {path}: {exc}") from exc
                last = exc
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
                last = exc
            except json.JSONDecodeError as exc:
                raise LlmRequestError(f"{method} {path}: reply is not JSON") from exc
        raise LlmUnavailableError(f"{method} {path} failed after {self.cfg.retries + 1} attempts: {last}")

    def installed_digest(self) -> str | None:
        """Digest the server reports for the pinned tag, or None when the tag is not installed."""
        tags = self._request("GET", "/api/tags", None)
        models = tags.get("models")
        if not isinstance(models, list):
            raise LlmRequestError("/api/tags reply has no models list")
        for m in models:
            if isinstance(m, Mapping) and self.pin.tag in (m.get("name"), m.get("model")):
                digest = m.get("digest")
                return str(digest) if digest else None
        return None

    def verify(self) -> None:
        """Raise ``ModelPinError`` unless the server has the pinned tag at the pinned digest."""
        digest = self.installed_digest()
        if digest is None:
            raise ModelPinError(f"{self.pin.tag} is not installed on {self.base_url}")
        if digest != self.pin.digest:
            raise ModelPinError(
                f"{self.pin.tag}: installed digest {digest[:12]} differs from the pin {self.pin.digest[:12]}; refusing"
            )
        self._verified = True

    def create_derived(self) -> None:
        """Build a derived pin's tag on the server (``derive_request``), then verify its digest.

        The base model must already be installed (its blob is reused, nothing is downloaded).
        """
        reply = self._request("POST", "/api/create", derive_request(self.pin))
        if reply.get("status") != "success":
            raise LlmRequestError(f"/api/create for {self.pin.tag} did not succeed: {dict(reply)!r}"[:300])
        self.verify()

    def request_body(self, messages: Sequence[Message]) -> dict[str, Any]:
        body: dict[str, Any] = {
            "model": self.pin.tag,
            "messages": [m.as_dict() for m in messages],
            "stream": False,
            "options": {
                "temperature": self.cfg.temperature,
                "seed": self.cfg.seed,
                "num_ctx": self.cfg.num_ctx,
                "num_predict": self.cfg.num_predict,
            },
        }
        if self.pin.think is not None:
            body["think"] = self.pin.think
        return body

    def chat(self, messages: Sequence[Message]) -> Completion:
        if not messages:
            raise ValueError("chat needs at least one message")
        if not self._verified:
            self.verify()
        start = time.perf_counter()
        raw = self._request("POST", "/api/chat", self.request_body(messages))
        wall = (time.perf_counter() - start) * 1000
        msg = raw.get("message")
        if not isinstance(msg, Mapping) or not isinstance(msg.get("content"), str):
            raise LlmRequestError("/api/chat reply has no message content")
        return Completion(
            text=str(msg["content"]),
            model=str(raw.get("model", self.pin.tag)),
            prompt_tokens=_count(raw, "prompt_eval_count"),
            completion_tokens=_count(raw, "eval_count"),
            total_ms=_ms(raw, "total_duration"),
            load_ms=_ms(raw, "load_duration"),
            prompt_eval_ms=_ms(raw, "prompt_eval_duration"),
            eval_ms=_ms(raw, "eval_duration"),
            wall_ms=wall,
            done_reason=str(raw.get("done_reason", "")),
        )


def provider_from_config(
    cfg: LlmConfig, *, pins: LlmPins, tag: str | None = None, transport: Transport = urllib_transport
) -> OllamaProvider:
    """The pinned provider for ``tag`` (default: the active model). Verifies the digest now."""
    provider = OllamaProvider(pins.pin(tag), cfg, base_url=pins.base_url, transport=transport)
    provider.verify()
    return provider
