"""A scripted stand-in for an OpenAI-compatible Chat Completions client.

``FakeAI().reply(...)`` queues one streamed answer; each
``client.chat.completions.create(**params)`` call records its params and
plays the next queued item (chunks as plain dicts, the shape providers send).
"""

import copy
import json
from collections.abc import Callable, Iterator
from types import SimpleNamespace
from typing import Any

MODEL = "mistral-small-2603"


def _chunk(
    delta: dict[str, Any] | None = None,
    finish: str | None = None,
    usage: dict[str, Any] | None = None,
    model: str = MODEL,
) -> dict[str, Any]:
    return {
        "id": "chatcmpl-test",
        "object": "chat.completion.chunk",
        "created": 0,
        "model": model,
        "choices": (
            [{"index": 0, "delta": delta or {}, "finish_reason": finish}]
            if delta is not None or finish
            else []
        ),
        "usage": usage,
    }


def call(call_id: str, name: str, arguments: Any) -> dict[str, Any]:
    """A tool call; ``arguments`` may be a dict (JSON-encoded) or a raw string."""
    return {
        "id": call_id,
        "name": name,
        "arguments": arguments if isinstance(arguments, str) else json.dumps(arguments),
    }


def stream(
    text: str = "",
    *,
    calls: tuple[dict[str, Any], ...] = (),
    finish: str | None = None,
    thinking: bool = False,
    model: str = MODEL,
    usage: tuple[int, int, int] = (1000, 50, 800),
) -> list[dict[str, Any]]:
    chunks: list[dict[str, Any]] = [_chunk({"role": "assistant"}, model=model)]
    if thinking:
        chunks.append(
            _chunk(
                {"content": [{"type": "thinking", "thinking": [{"type": "text"}]}]},
                model=model,
            )
        )
    for i, word in enumerate(text.split(" ") if text else []):
        chunks.append(_chunk({"content": word if i == 0 else " " + word}, model=model))
    for i, c in enumerate(calls):
        args = c["arguments"]
        half = len(args) // 2
        chunks.append(
            _chunk(
                {
                    "tool_calls": [
                        {
                            "index": i,
                            "id": c["id"],
                            "type": "function",
                            "function": {"name": c["name"], "arguments": args[:half]},
                        }
                    ]
                },
                model=model,
            )
        )
        chunks.append(
            _chunk(
                {"tool_calls": [{"index": i, "function": {"arguments": args[half:]}}]},
                model=model,
            )
        )
    chunks.append(
        _chunk(finish=finish or ("tool_calls" if calls else "stop"), model=model)
    )
    prompt, completion, cached = usage
    chunks.append(
        _chunk(
            usage={
                "prompt_tokens": prompt,
                "completion_tokens": completion,
                "total_tokens": prompt + completion,
                "prompt_tokens_details": {"cached_tokens": cached},
            },
            model=model,
        )
    )
    return chunks


Script = list[dict[str, Any]] | Exception | Callable[[dict[str, Any]], Any]


class FakeCompletions:
    def __init__(self) -> None:
        self.script: list[Script] = []
        self.calls: list[dict[str, Any]] = []

    def create(self, **params: Any) -> Iterator[dict[str, Any]]:
        self.calls.append(copy.deepcopy(params))
        assert self.script, "no scripted reply left"
        item = self.script.pop(0)
        if callable(item) and not isinstance(item, list):
            item = item(params)
        if isinstance(item, Exception):
            raise item
        return iter(item)


class FakeAI:
    def __init__(self) -> None:
        self.completions = FakeCompletions()
        self.chat = SimpleNamespace(completions=self.completions)

    @property
    def calls(self) -> list[dict[str, Any]]:
        return self.completions.calls

    @property
    def script(self) -> list[Script]:
        return self.completions.script

    def reply(self, text: str = "", **kwargs: Any) -> None:
        self.script.append(stream(text, **kwargs))

    def reply_json(self, obj: Any, **kwargs: Any) -> None:
        self.reply(json.dumps(obj), **kwargs)

    def raw(self, chunks: list[dict[str, Any]]) -> None:
        self.script.append(chunks)

    def fail(self, exc: Exception) -> None:
        self.script.append(exc)

    def then(self, fn: Callable[[dict[str, Any]], Any]) -> None:
        """Decide the reply from the request params (or raise)."""
        self.script.append(fn)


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
