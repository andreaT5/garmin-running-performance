"""The coach loop against the real Anthropic SDK, over a mocked HTTP transport.

Unlike the scripted fake in ``tests/utils/coach.py``, this exercises the SDK's
request serialisation, SSE parsing, stream helper events and content-block
round trip with wire-format Messages API events.
"""

import json
from collections.abc import Generator
from typing import Any

import anthropic
import httpx2 as httpx
import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from app.api.routes.coach import get_coach_client
from app.core.config import settings
from app.main import app
from tests.utils.coach import parse_sse
from tests.utils.tcx import make_tcx, random_start, upload_tcx
from tests.utils.user import new_user_headers


def _sse(events: list[dict[str, Any]]) -> bytes:
    return "".join(
        f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events
    ).encode()


def _message(blocks: list[list[dict[str, Any]]], stop_reason: str) -> bytes:
    """``blocks``: per content block, its start event payload then deltas."""
    events: list[dict[str, Any]] = [
        {
            "type": "message_start",
            "message": {
                "id": "msg_test",
                "type": "message",
                "role": "assistant",
                "model": "claude-opus-5-5",
                "content": [],
                "stop_reason": None,
                "stop_sequence": None,
                "usage": {
                    "input_tokens": 12,
                    "output_tokens": 1,
                    "cache_creation_input_tokens": 0,
                    "cache_read_input_tokens": 3000,
                },
            },
        }
    ]
    for i, (start, *deltas) in enumerate(blocks):
        events.append(
            {"type": "content_block_start", "index": i, "content_block": start}
        )
        events += [
            {"type": "content_block_delta", "index": i, "delta": d} for d in deltas
        ]
        events.append({"type": "content_block_stop", "index": i})
    events += [
        {
            "type": "message_delta",
            "delta": {"stop_reason": stop_reason, "stop_sequence": None},
            "usage": {"output_tokens": 42},
        },
        {"type": "message_stop"},
    ]
    return _sse(events)


TOOL_TURN = _message(
    [
        [
            {"type": "thinking", "thinking": "", "signature": ""},
            {"type": "signature_delta", "signature": "sig-wire"},
        ],
        [
            {
                "type": "tool_use",
                "id": "toolu_w1",
                "name": "list_activities",
                "input": {},
            },
            {"type": "input_json_delta", "partial_json": '{"limit": '},
            {"type": "input_json_delta", "partial_json": "3}"},
        ],
    ],
    "tool_use",
)
ANSWER_TURN = _message(
    [
        [
            {"type": "text", "text": ""},
            {"type": "text_delta", "text": "One run so far: "},
            {"type": "text_delta", "text": "keep it easy."},
        ]
    ],
    "end_turn",
)


@pytest.fixture
def wire(monkeypatch: pytest.MonkeyPatch) -> Generator[list[httpx.Request]]:
    monkeypatch.setattr(settings, "ANTHROPIC_API_KEY", "test-key")
    requests: list[httpx.Request] = []
    replies = [TOOL_TURN, ANSWER_TURN]

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content=replies.pop(0),
        )

    client = anthropic.Anthropic(
        api_key="test-key",
        max_retries=0,
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    app.dependency_overrides[get_coach_client] = lambda: client
    yield requests
    app.dependency_overrides.pop(get_coach_client, None)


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
    assert [d["state"] for n, d in events if n == "tool"] == ["running", "done"]
    assert "".join(d["text"] for n, d in events if n == "delta") == (
        "One run so far: keep it easy."
    )
    done = events[-1]
    assert done[0] == "done"
    assert done[1]["usage"] == {
        "input_tokens": 24,
        "output_tokens": 84,
        "cache_read_tokens": 6000,
    }

    # What actually went over the wire
    first = wire[0]
    assert first.url.path == "/v1/messages"
    betas = first.headers["anthropic-beta"].split(",")
    assert "server-side-fallback-2026-07-01" in betas
    assert "thinking-binding-controls-2026-08-01" in betas
    body = json.loads(first.content)
    assert body["stream"] is True
    assert body["fallbacks"] == "default"
    assert body["thinking"] == {
        "type": "adaptive",
        "block_binding": {"prefix_mismatch_behavior": "drop_block"},
    }
    assert body["cache_control"] == {"type": "ephemeral"}
    assert body["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert all(t["eager_input_streaming"] for t in body["tools"])

    # The streamed assistant turn is replayed exactly as the API sent it
    second = json.loads(wire[1].content)
    assert second["messages"][1] == {
        "role": "assistant",
        "content": [
            {"type": "thinking", "thinking": "", "signature": "sig-wire"},
            {
                "type": "tool_use",
                "id": "toolu_w1",
                "name": "list_activities",
                "input": {"limit": 3},
            },
        ],
    }
    result = second["messages"][2]["content"][0]
    assert result["tool_use_id"] == "toolu_w1"
    assert len(json.loads(result["content"])["activities"]) == 1
