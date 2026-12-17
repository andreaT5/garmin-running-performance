"""Provider-neutral access to an OpenAI-compatible Chat Completions API.

The app talks to one configurable endpoint (``AI_BASE_URL`` + ``AI_MODEL``):
Mistral AI by default, but DeepSeek, OpenAI, Google's Gemini OpenAI endpoint,
OpenRouter or a local server work the same way.

Requests stick to parameters these providers share. Optional extras
(reasoning effort, JSON-schema structured output, usage in streams) are sent
when wanted; if the provider rejects a request, it is retried without them and
the extras it could not take are remembered for this model.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlparse

import openai

from app.core.config import settings

logger = logging.getLogger(__name__)

# Optional request features, in the order they are given up when a provider
# rejects a request (the cheapest loss first).
STREAM_USAGE = "stream_usage"
REASONING = "reasoning"
JSON_SCHEMA = "json_schema"
_DEGRADE_ORDER = (STREAM_USAGE, REASONING, JSON_SCHEMA)

_unsupported: set[tuple[str, str, str]] = set()

_PROVIDERS = {
    "mistral.ai": "Mistral AI",
    "deepseek.com": "DeepSeek",
    "openai.com": "OpenAI",
    "googleapis.com": "Google Gemini",
    "openrouter.ai": "OpenRouter",
    "groq.com": "Groq",
}


def provider_name(base_url: str | None = None) -> str:
    host = (urlparse(base_url or settings.AI_BASE_URL).hostname or "").lower()
    for domain, name in _PROVIDERS.items():
        if host == domain or host.endswith("." + domain):
            return name
    return host or "the AI provider"


def create_client() -> openai.OpenAI:
    return openai.OpenAI(
        api_key=settings.AI_API_KEY,
        base_url=settings.AI_BASE_URL,
        max_retries=2,
        timeout=300.0,
    )


def friendly_error(exc: BaseException) -> str:
    if isinstance(exc, openai.RateLimitError):
        return "The AI service is busy right now. Please try again in a minute."
    if isinstance(exc, openai.AuthenticationError | openai.PermissionDeniedError):
        return "The AI service is not configured correctly (API key rejected)."
    if isinstance(exc, openai.APIConnectionError):
        return "Could not reach the AI service. Check the connection and retry."
    if isinstance(exc, openai.APIStatusError):
        return f"The AI service returned an error ({exc.status_code}). Please retry."
    return "Something went wrong while talking to the AI service. Please retry."


# ---------------------------------------------------------------------------
# Response helpers
# ---------------------------------------------------------------------------


def _field(obj: Any, name: str) -> Any:
    if isinstance(obj, dict):
        return obj.get(name)
    return getattr(obj, name, None)


def content_text(content: Any) -> str:
    """Text of a message or delta ``content``.

    Usually a string; with reasoning enabled some providers (Mistral) send a
    list of chunks instead, where only ``text`` chunks are the answer.
    """
    if content is None:
        return ""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(
            str(_field(c, "text") or "") for c in content if _field(c, "type") == "text"
        )
    return ""


def _is_thinking(delta: Any) -> bool:
    content = _field(delta, "content")
    if isinstance(content, list) and any(
        _field(c, "type") == "thinking" for c in content
    ):
        return True
    # DeepSeek / OpenRouter style reasoning deltas
    return bool(_field(delta, "reasoning_content") or _field(delta, "reasoning"))


@dataclass
class Usage:
    input: int = 0
    output: int = 0
    cached: int = 0

    def add(self, usage: Any) -> None:
        if usage is None:
            return
        self.input += int(_field(usage, "prompt_tokens") or 0)
        self.output += int(_field(usage, "completion_tokens") or 0)
        details = _field(usage, "prompt_tokens_details")
        self.cached += int(_field(details, "cached_tokens") or 0) if details else 0


@dataclass
class Completion:
    text: str = ""
    finish_reason: str | None = None
    model: str | None = None
    tool_calls: list[dict[str, str]] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)

    @property
    def truncated(self) -> bool:
        return self.finish_reason in ("length", "model_length")

    @property
    def refused(self) -> bool:
        return self.finish_reason == "content_filter"


@dataclass
class StreamEvent:
    kind: str  # thinking | text | tool | final
    text: str = ""
    completion: Completion | None = None


# ---------------------------------------------------------------------------
# Requests
# ---------------------------------------------------------------------------


def _key(feature: str) -> tuple[str, str, str]:
    return (settings.AI_BASE_URL, settings.AI_MODEL, feature)


def json_response_format(name: str, schema: dict[str, Any]) -> dict[str, Any]:
    return {
        "type": "json_schema",
        "json_schema": {"name": name, "schema": schema, "strict": True},
    }


def _apply(params: dict[str, Any], features: list[str]) -> dict[str, Any]:
    out = dict(params)
    if STREAM_USAGE in features:
        out["stream_options"] = {"include_usage": True}
    effort = settings.AI_REASONING_EFFORT.strip().lower()
    if REASONING in features and effort and effort != "none":
        out["reasoning_effort"] = effort
    fmt = out.get("response_format")
    if fmt and fmt.get("type") == "json_schema" and JSON_SCHEMA not in features:
        out["response_format"] = {"type": "json_object"}
    return out


def _open(client: Any, params: dict[str, Any], wanted: list[str]) -> Any:
    """Create the stream, dropping optional features the provider rejects."""
    features = [f for f in wanted if _key(f) not in _unsupported]
    for dropped in range(len(features) + 1):
        kept = features[dropped:]
        try:
            stream = client.chat.completions.create(**_apply(params, kept))
        except openai.BadRequestError, openai.UnprocessableEntityError:
            if dropped == len(features):
                raise
            continue
        for feature in features[:dropped]:
            logger.warning(
                "AI provider rejected %s for %s: not sending it again",
                feature,
                settings.AI_MODEL,
            )
            _unsupported.add(_key(feature))
        return stream
    raise AssertionError("unreachable")


def stream_chat(
    client: Any, params: dict[str, Any], *, features: list[str]
) -> Iterator[StreamEvent]:
    """Stream a chat completion; the last event is ``final`` with the result.

    ``features`` are the optional extras wanted for this request (see
    ``_DEGRADE_ORDER``); ``params`` must not set ``stream``.
    """
    ordered = [f for f in _DEGRADE_ORDER if f in features]
    stream = _open(client, {**params, "stream": True}, ordered)
    result = Completion()
    texts: list[str] = []
    open_calls: dict[int, dict[str, str]] = {}
    thinking = False
    last_usage: Any = None
    for chunk in stream:
        # Usage arrives on the last chunk (cumulative if repeated): keep the last
        last_usage = _field(chunk, "usage") or last_usage
        result.model = _field(chunk, "model") or result.model
        choices = _field(chunk, "choices") or []
        if not choices:
            continue
        choice = choices[0]
        delta = _field(choice, "delta")
        if delta is not None:
            if not thinking and not texts and _is_thinking(delta):
                thinking = True
                yield StreamEvent("thinking")
            text = content_text(_field(delta, "content"))
            if text:
                texts.append(text)
                yield StreamEvent("text", text=text)
            for tc in _field(delta, "tool_calls") or []:
                index = _field(tc, "index") or 0
                call_id = _field(tc, "id")
                slot = open_calls.get(index)
                if slot is None or (call_id and slot["id"] and call_id != slot["id"]):
                    slot = {"id": call_id or "", "name": "", "arguments": ""}
                    open_calls[index] = slot
                    result.tool_calls.append(slot)
                elif call_id and not slot["id"]:
                    slot["id"] = call_id
                fn = _field(tc, "function")
                name = _field(fn, "name") if fn is not None else None
                if name and not slot["name"]:
                    slot["name"] = name
                    yield StreamEvent("tool", text=name)
                args = _field(fn, "arguments") if fn is not None else None
                if isinstance(args, dict):  # some providers send parsed objects
                    args = json.dumps(args)
                if args:
                    slot["arguments"] += args
        finish = _field(choice, "finish_reason")
        if finish:
            result.finish_reason = finish
    result.usage.add(last_usage)
    result.text = "".join(texts)
    result.tool_calls = [c for c in result.tool_calls if c["name"]]
    yield StreamEvent("final", completion=result)


def complete(client: Any, params: dict[str, Any], *, features: list[str]) -> Completion:
    """Run :func:`stream_chat` to the end and return the result."""
    for ev in stream_chat(client, params, features=features):
        if ev.completion is not None:
            return ev.completion
    raise AssertionError("stream ended without a final event")
