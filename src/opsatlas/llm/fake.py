"""Deterministic in-process ``LlmProvider`` for tests (T-034)."""

from __future__ import annotations

from collections.abc import Callable, Sequence

from opsatlas.llm.client import Completion, LlmError, Message


class FakeProvider:
    """Replies from a script: a list of texts (consumed in order) or a function of the messages.

    Every call is recorded in ``calls``. Token counts are whitespace word counts so tests can check
    that the tool sums them.
    """

    def __init__(
        self,
        replies: Sequence[str] | Callable[[Sequence[Message]], str],
        *,
        model: str = "fake:1",
        eval_ms: float = 10.0,
    ) -> None:
        self._script = list(replies) if not callable(replies) else None
        self._fn = replies if callable(replies) else None
        self._model = model
        self._eval_ms = eval_ms
        self.calls: list[list[Message]] = []

    @property
    def model(self) -> str:
        return self._model

    def chat(self, messages: Sequence[Message]) -> Completion:
        self.calls.append(list(messages))
        if self._fn is not None:
            text = self._fn(messages)
        elif self._script:
            text = self._script.pop(0)
        else:
            raise LlmError("fake provider has no scripted reply left")
        prompt_tokens = sum(len(m.content.split()) for m in messages)
        return Completion(
            text=text,
            model=self._model,
            prompt_tokens=prompt_tokens,
            completion_tokens=len(text.split()),
            total_ms=self._eval_ms,
            eval_ms=self._eval_ms,
            wall_ms=self._eval_ms,
            done_reason="stop",
        )
