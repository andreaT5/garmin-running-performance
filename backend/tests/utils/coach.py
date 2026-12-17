"""A scripted stand-in for the Anthropic client (no network, no API key).

It mimics the slice of ``client.beta.messages.stream(...)`` the coach uses:
a context manager that yields stream events and returns a final message whose
content blocks are the SDK's real ``Beta*Block`` types.
"""

import copy
import json
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

from anthropic.types.beta import (
    BetaFallbackBlock,
    BetaTextBlock,
    BetaThinkingBlock,
    BetaToolUseBlock,
)

from app.core.config import settings


def text(value: str) -> BetaTextBlock:
    return BetaTextBlock(type="text", text=value)


def thinking(signature: str = "sig-1") -> BetaThinkingBlock:
    return BetaThinkingBlock(type="thinking", thinking="", signature=signature)


def tool_use(id: str, name: str, input: dict[str, Any]) -> BetaToolUseBlock:
    return BetaToolUseBlock(type="tool_use", id=id, name=name, input=input)


def fallback(src: str = "claude-opus-5-5", dst: str = "claude-opus-5") -> Any:
    return BetaFallbackBlock.model_validate(
        {
            "type": "fallback",
            "from": {"model": src},
            "to": {"model": dst},
            "trigger": {"type": "refusal", "category": "cyber"},
        }
    )


class FakeStream:
    def __init__(self, blocks: list[Any], stop_reason: str, model: str) -> None:
        self.blocks = blocks
        self.message = SimpleNamespace(
            content=blocks,
            stop_reason=stop_reason,
            model=model,
            usage=SimpleNamespace(
                input_tokens=100,
                output_tokens=50,
                cache_creation_input_tokens=0,
                cache_read_input_tokens=900,
            ),
        )

    def __enter__(self) -> FakeStream:
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def __iter__(self) -> Iterator[Any]:
        for block in self.blocks:
            yield SimpleNamespace(type="content_block_start", content_block=block)
            if block.type == "text":
                words = block.text.split(" ")
                for i, word in enumerate(words):
                    chunk = word if i == len(words) - 1 else word + " "
                    yield SimpleNamespace(type="text", text=chunk)

    def get_final_message(self) -> Any:
        return self.message


class FakeMessages:
    def __init__(self) -> None:
        self.script: list[Any] = []
        self.calls: list[dict[str, Any]] = []

    def stream(self, **params: Any) -> Any:
        self.calls.append(copy.deepcopy(params))
        step = self.script.pop(0)
        if isinstance(step, Exception):
            raise step
        return step


class FakeAnthropic:
    def __init__(self) -> None:
        self.beta = SimpleNamespace(messages=FakeMessages())

    @property
    def calls(self) -> list[dict[str, Any]]:
        return self.beta.messages.calls

    def reply(
        self,
        *blocks: Any,
        stop_reason: str = "end_turn",
        model: str | None = None,
    ) -> None:
        self.beta.messages.script.append(
            FakeStream(list(blocks), stop_reason, model or settings.COACH_MODEL)
        )

    def fail(self, exc: Exception) -> None:
        self.beta.messages.script.append(exc)


def parse_sse(body: str) -> list[tuple[str, dict[str, Any]]]:
    events: list[tuple[str, dict[str, Any]]] = []
    for chunk in body.strip().split("\n\n"):
        name, data = "message", ""
        for line in chunk.splitlines():
            if line.startswith("event:"):
                name = line.split(":", 1)[1].strip()
            elif line.startswith("data:"):
                data += line.split(":", 1)[1].strip()
        if data:
            events.append((name, json.loads(data)))
    return events
