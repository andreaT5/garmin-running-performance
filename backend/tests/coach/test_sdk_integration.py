"""The coach loop through the real ``openai`` SDK, over a mocked HTTP transport.

Unlike the scripted fake in ``tests/utils/coach.py``, this exercises the
SDK's request serialisation and SSE parsing with wire-format chunks shaped
like Mistral's (reasoning chunks as content lists, whole tool calls in one
chunk, usage on the last chunk).
"""

import json
from collections.abc import Generator
from typing import Any

import httpx
import openai
import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from app.api.routes.coach import get_ai_client
from app.core.config import settings
from app.main import app
from tests.utils.coach import parse_sse
from tests.utils.tcx import make_tcx, random_start, upload_tcx
from tests.utils.user import new_user_headers


def _sse(chunks: list[dict[str, Any]]) -> bytes:
    body = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks)
    return (body + "data: [DONE]\n\n").encode()


def _chunk(delta: dict[str, Any], finish: str | None = None, **extra: Any) -> Any:
    return {
        "id": "cmpl-1",
        "object": "chat.completion.chunk",
        "created": 1,
        "model": "mistral-small-2603",
        "choices": [{"index": 0, "delta": delta, "finish_reason": finish}],
        **extra,
    }


USAGE = {"prompt_tokens": 900, "completion_tokens": 40, "total_tokens": 940}
THINKING = [{"type": "thinking", "thinking": [{"type": "text", "text": "..."}]}]

TOOL_TURN = _sse(
    [
        _chunk({"role": "assistant", "content": ""}),
        _chunk({"content": THINKING}),
        _chunk(
            {
                "tool_calls": [
                    {
                        "id": "D681PevKs",
                        "type": "function",
                        "index": 0,
                        "function": {
                            "name": "list_activities",
                            "arguments": '{"limit": 3}',
                        },
                    }
                ]
            },
            finish="tool_calls",
            usage=USAGE,
        ),
    ]
)
ANSWER_TURN = _sse(
    [
        _chunk({"role": "assistant", "content": "One run so far: "}),
        _chunk({"content": "keep it easy."}),
        _chunk({"content": ""}, finish="stop", usage=USAGE),
    ]
)


@pytest.fixture
def wire(monkeypatch: pytest.MonkeyPatch) -> Generator[list[httpx.Request]]:
    monkeypatch.setattr(settings, "AI_API_KEY", "test-key")
    requests: list[httpx.Request] = []
    replies = [TOOL_TURN, ANSWER_TURN]

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=replies.pop(0),
        )

    client = openai.OpenAI(
        api_key="test-key",
        base_url=settings.AI_BASE_URL,
        max_retries=0,
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    app.dependency_overrides[get_ai_client] = lambda: client
    yield requests
    app.dependency_overrides.pop(get_ai_client, None)


def test_turn_through_the_real_sdk(
    client: TestClient, db: Session, wire: list[httpx.Request]
) -> None:
    headers = new_user_headers(client=client, db=db)
    upload_tcx(client, headers, make_tcx(start=random_start()))
    api = f"{settings.API_V1_STR}/coach"
    thread_id = client.post(f"{api}/threads", headers=headers, json={}).json()["id"]

    r = client.post(
        f"{api}/threads/{thread_id}/messages",
        headers=headers,
        json={"content": "How am I doing?"},
    )
    assert r.status_code == 200
    events = parse_sse(r.text)
    assert ("status", {"state": "thinking"}) in events
    assert [d["state"] for n, d in events if n == "tool"] == ["running", "done"]
    assert "".join(d["text"] for n, d in events if n == "delta") == (
        "One run so far: keep it easy."
    )
    done = events[-1]
    assert done[0] == "done"
    assert done[1]["usage"]["input_tokens"] == 1800

    # What actually went over the wire
    first = wire[0]
    assert str(first.url) == "https://api.mistral.ai/v1/chat/completions"
    assert first.headers["authorization"] == "Bearer test-key"
    body = json.loads(first.content)
    assert body["model"] == settings.AI_MODEL
    assert body["stream"] is True
    assert body["tool_choice"] == "auto"
    assert body["tools"][0]["type"] == "function"
    assert "reasoning_effort" not in body  # chat answers stream without reasoning

    # The tool round is replayed with the provider's own call id
    second = json.loads(wire[1].content)
    assert second["messages"][2] == {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {
                "id": "D681PevKs",
                "type": "function",
                "function": {"name": "list_activities", "arguments": '{"limit": 3}'},
            }
        ],
    }
    result = second["messages"][3]
    assert result["role"] == "tool" and result["tool_call_id"] == "D681PevKs"
    assert len(json.loads(result["content"])["activities"]) == 1
