import json
import uuid
from collections.abc import Generator
from datetime import timedelta
from typing import Any

import httpx
import openai
import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from app.api.routes.coach import get_ai_client
from app.coach.engine import REFUSAL_TEXT
from app.coach.prompt import SYSTEM_PROMPT
from app.core.config import settings
from app.main import app
from app.models import CoachMessage, CoachThread, get_datetime_utc
from tests.utils.coach import FakeAI, call, parse_sse, stream
from tests.utils.tcx import make_tcx, random_start, upload_tcx
from tests.utils.user import new_user_headers

API = f"{settings.API_V1_STR}/coach"


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> Generator[FakeAI]:
    monkeypatch.setattr(settings, "AI_API_KEY", "test-key")
    client = FakeAI()
    app.dependency_overrides[get_ai_client] = lambda: client
    yield client
    app.dependency_overrides.pop(get_ai_client, None)
    assert client.script == [], "unused scripted replies"


@pytest.fixture
def athlete(client: TestClient, db: Session) -> dict[str, str]:
    headers = new_user_headers(client=client, db=db)
    upload_tcx(client, headers, make_tcx(start=random_start(), laps=[(1800, 3.0)]))
    return headers


def _thread(client: TestClient, headers: dict[str, str], **body: Any) -> str:
    r = client.post(f"{API}/threads", headers=headers, json=body)
    assert r.status_code == 200, r.text
    return str(r.json()["id"])


def _say(
    client: TestClient, headers: dict[str, str], thread_id: str, content: str
) -> list[tuple[str, dict[str, Any]]]:
    r = client.post(
        f"{API}/threads/{thread_id}/messages",
        headers=headers,
        params={"tz": "Europe/Rome"},
        json={"content": content},
    )
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("text/event-stream")
    return parse_sse(r.text)


def _rows(db: Session, thread_id: str) -> list[CoachMessage]:
    db.expire_all()
    return list(
        db.exec(
            select(CoachMessage)
            .where(CoachMessage.thread_id == uuid.UUID(thread_id))
            .order_by(CoachMessage.seq)  # type: ignore[arg-type]
        ).all()
    )


def test_disabled_without_api_key(client: TestClient, athlete: dict[str, str]) -> None:
    status = client.get(f"{API}/status", headers=athlete).json()
    assert status["enabled"] is False and status["model"] is None
    assert status["provider"] is None
    r = client.post(f"{API}/threads", headers=athlete, json={})
    assert r.status_code == 503


def test_turn_with_tools_streams_and_persists(
    client: TestClient, athlete: dict[str, str], fake: FakeAI, db: Session
) -> None:
    fake.reply(calls=(call("c1", "get_athlete_snapshot", {}),))
    fake.reply("Your fitness is **building** nicely.")
    thread_id = _thread(client, athlete)
    events = _say(client, athlete, thread_id, "How is my training going?")

    names = [n for n, _ in events]
    assert names[0] == "start" and names[-1] == "done"
    tools = [d for n, d in events if n == "tool"]
    assert [t["state"] for t in tools] == ["running", "done"]
    assert tools[0]["label"] == "Reading your current fitness"
    answer = "".join(d["text"] for n, d in events if n == "delta")
    assert answer == "Your fitness is **building** nicely."
    done = events[-1][1]
    assert done["tools_used"] == ["get_athlete_snapshot"]
    assert done["model"] == "mistral-small-2603"
    assert done["usage"] == {
        "input_tokens": 2000,
        "output_tokens": 100,
        "cached_tokens": 1600,
    }

    first, second = fake.calls
    assert first["model"] == settings.AI_MODEL
    assert first["stream"] is True
    assert first["stream_options"] == {"include_usage": True}
    assert first["tool_choice"] == "auto"
    assert first["max_tokens"] == settings.AI_CHAT_MAX_TOKENS
    assert first["messages"][0] == {"role": "system", "content": SYSTEM_PROMPT}
    user = first["messages"][1]
    assert user["role"] == "user"
    assert user["content"].startswith("<context>\nToday: ")
    assert user["content"].endswith("How is my training going?")
    assert all(t["type"] == "function" for t in first["tools"])
    names_offered = {t["function"]["name"] for t in first["tools"]}
    assert {"get_athlete_snapshot", "get_training_plan"} <= names_offered

    # The tool round is replayed in OpenAI format
    assistant, tool = second["messages"][2:4]
    assert assistant == {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {
                "id": "c1",
                "type": "function",
                "function": {"name": "get_athlete_snapshot", "arguments": "{}"},
            }
        ],
    }
    assert tool["role"] == "tool" and tool["tool_call_id"] == "c1"
    assert tool["name"] == "get_athlete_snapshot"
    snapshot = json.loads(tool["content"])
    assert snapshot["periods"]["all_time"]["runs"] == 1

    rows = _rows(db, thread_id)
    assert [(r.role, r.visible) for r in rows] == [
        ("user", True),
        ("assistant", False),
        ("tool", False),
        ("assistant", True),
    ]
    assert rows[-1].text == answer and rows[-1].tools_used == ["get_athlete_snapshot"]
    detail = client.get(f"{API}/threads/{thread_id}", headers=athlete).json()
    assert detail["title"] == "How is my training going?"
    assert [m["role"] for m in detail["messages"]] == ["user", "assistant"]


def test_history_is_append_only(
    client: TestClient, athlete: dict[str, str], fake: FakeAI
) -> None:
    fake.reply("First answer.")
    fake.reply("Second answer.")
    thread_id = _thread(client, athlete)
    _say(client, athlete, thread_id, "One")
    _say(client, athlete, thread_id, "Two")
    first, second = fake.calls
    sent = first["messages"]
    assert second["messages"][: len(sent)] == sent
    assert second["messages"][len(sent)] == {
        "role": "assistant",
        "content": "First answer.",
    }
    assert second["messages"][-1]["content"].endswith("Two")


def test_refusal_is_shown_but_left_out_of_context(
    client: TestClient, athlete: dict[str, str], fake: FakeAI
) -> None:
    fake.reply("", finish="content_filter")
    fake.reply("Sure.")
    thread_id = _thread(client, athlete)
    events = _say(client, athlete, thread_id, "Something odd")
    assert events[-1][0] == "error"
    assert events[-1][1] == {
        "message_id": events[-1][1]["message_id"],
        "status": "refused",
        "text": REFUSAL_TEXT,
    }
    _say(client, athlete, thread_id, "Normal question")
    replayed = fake.calls[1]["messages"]
    assert [m["role"] for m in replayed] == ["system", "user"]
    assert replayed[1]["content"].endswith("Normal question")
    detail = client.get(f"{API}/threads/{thread_id}", headers=athlete).json()
    assert [m["status"] for m in detail["messages"]] == [
        "refused",
        "refused",
        "ok",
        "ok",
    ]


def test_api_errors_are_friendly_and_not_replayed(
    client: TestClient, athlete: dict[str, str], fake: FakeAI, db: Session
) -> None:
    request = httpx.Request("POST", "https://api.mistral.ai/v1/chat/completions")
    fake.fail(openai.APIConnectionError(request=request))
    fake.fail(
        openai.RateLimitError(
            "slow down", response=httpx.Response(429, request=request), body=None
        )
    )
    thread_id = _thread(client, athlete)
    events = _say(client, athlete, thread_id, "Hello?")
    assert events[-1][0] == "error"
    assert "Could not reach the AI service" in events[-1][1]["text"]
    events = _say(client, athlete, thread_id, "Hello again?")
    assert "busy" in events[-1][1]["text"]
    rows = _rows(db, thread_id)
    assert len(rows) == 4
    assert all(row.api_content is None for row in rows)
    thread = db.get(CoachThread, uuid.UUID(thread_id))
    assert thread is not None and thread.busy_since is None


def test_tools_validate_input_and_stay_in_tenant(
    client: TestClient, athlete: dict[str, str], fake: FakeAI, db: Session
) -> None:
    other = new_user_headers(client=client, db=db)
    foreign = upload_tcx(client, other, make_tcx(start=random_start()))
    fake.reply(
        calls=(
            call("t1", "get_activity_details", {"activity_id": "not-a-uuid"}),
            call("t2", "get_activity_details", {"activity_id": foreign["activity_id"]}),
            call("t3", "Get_Goals", {}),  # wrong letter case is tolerated
            call("t4", "drop_tables", {}),
            call("t5", "list_activities", '{"limit": 5'),  # broken JSON
        )
    )
    fake.reply("I could not open that run.")
    thread_id = _thread(client, athlete)
    events = _say(client, athlete, thread_id, "Debrief run X")

    results = {
        m["tool_call_id"]: m["content"]
        for m in fake.calls[1]["messages"]
        if m["role"] == "tool"
    }
    assert results["t1"].startswith("Error: Invalid input")
    assert results["t2"].startswith("Error: No activity")
    assert not results["t3"].startswith("Error")
    assert results["t4"].startswith("Error: Unknown tool")
    assert results["t5"].startswith("Error: the arguments were not valid JSON")
    states = [d["state"] for n, d in events if n == "tool" and d["state"] != "running"]
    assert states == ["error", "error", "done", "error", "error"]


def test_truncated_tool_call_is_not_executed(
    client: TestClient, athlete: dict[str, str], fake: FakeAI
) -> None:
    fake.reply(
        "Let me check",
        calls=(call("t1", "list_activities", {"limit": 5}),),
        finish="length",
    )
    thread_id = _thread(client, athlete)
    events = _say(client, athlete, thread_id, "Long question")
    assert len(fake.calls) == 1
    assert not [d for n, d in events if n == "tool" and d["state"] != "running"]
    assert events[-1][0] == "done" and events[-1][1]["status"] == "truncated"
    assert "cut short" in events[-1][1]["text"]


def test_provider_quirks(
    client: TestClient, athlete: dict[str, str], fake: FakeAI
) -> None:
    """Reasoning chunks, parsed arguments and parallel calls sharing index 0."""
    chunks = stream(thinking=True)[:-2]
    for call_id, name in (("a1", "get_goals"), ("a2", "get_records_and_predictions")):
        chunks.append(
            {
                "model": "mistral-small-2603",
                "choices": [
                    {
                        "index": 0,
                        "delta": {
                            "tool_calls": [
                                {
                                    "index": 0,
                                    "id": call_id,
                                    "function": {"name": name, "arguments": {}},
                                }
                            ]
                        },
                        "finish_reason": None,
                    }
                ],
            }
        )
    chunks += stream(finish="tool_calls")[-2:]
    fake.raw(chunks)
    fake.reply(thinking=True, text="Two lookups done.")
    thread_id = _thread(client, athlete)
    events = _say(client, athlete, thread_id, "Records and goals?")
    assert ("status", {"state": "thinking"}) in events
    done = [d["name"] for n, d in events if n == "tool" and d["state"] == "done"]
    assert done == ["get_goals", "get_records_and_predictions"]
    assert events[-1][1]["text"] == "Two lookups done."


def test_rejected_optional_parameters_are_dropped(
    client: TestClient, athlete: dict[str, str], fake: FakeAI
) -> None:
    request = httpx.Request("POST", "https://api.example.com/v1/chat/completions")

    def picky(params: dict[str, Any]) -> Any:
        if "stream_options" in params:
            return openai.BadRequestError(
                "Extra inputs are not permitted",
                response=httpx.Response(422, request=request),
                body=None,
            )
        return stream("Fine.")

    fake.then(picky)
    fake.then(picky)
    fake.reply("Still fine.")
    thread_id = _thread(client, athlete)
    assert _say(client, athlete, thread_id, "Hi")[-1][1]["text"] == "Fine."
    assert "stream_options" in fake.calls[0]
    assert "stream_options" not in fake.calls[1]
    # Remembered: not sent again
    _say(client, athlete, thread_id, "Again")
    assert "stream_options" not in fake.calls[2]


def test_debrief_thread_focuses_the_run(
    client: TestClient, athlete: dict[str, str], fake: FakeAI
) -> None:
    activity_id = client.get(
        f"{settings.API_V1_STR}/activities/", headers=athlete
    ).json()["data"][0]["id"]
    thread_id = _thread(client, athlete, activity_id=activity_id)
    thread = client.get(f"{API}/threads/{thread_id}", headers=athlete).json()
    assert thread["title"].startswith("Debrief · ")
    listed = client.get(
        f"{API}/threads", headers=athlete, params={"activity_id": activity_id}
    ).json()
    assert [t["id"] for t in listed["data"]] == [thread_id]

    fake.reply("Solid aerobic run.")
    _say(client, athlete, thread_id, "Debrief this run")
    assert f"id={activity_id}" in fake.calls[0]["messages"][1]["content"]
    assert (
        client.get(f"{API}/threads/{thread_id}", headers=athlete).json()["title"]
        == thread["title"]
    )


def test_quota_busy_and_ownership(
    client: TestClient,
    athlete: dict[str, str],
    fake: FakeAI,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    thread_id = _thread(client, athlete)
    other = new_user_headers(client=client, db=db)
    assert client.get(f"{API}/threads/{thread_id}", headers=other).status_code == 404
    r = client.post(
        f"{API}/threads/{thread_id}/messages", headers=other, json={"content": "hi"}
    )
    assert r.status_code == 404

    # Invalid body: rejected before the thread is locked
    r = client.post(
        f"{API}/threads/{thread_id}/messages", headers=athlete, json={"content": ""}
    )
    assert r.status_code == 422
    thread = db.get(CoachThread, uuid.UUID(thread_id))
    assert thread is not None
    db.refresh(thread)
    assert thread.busy_since is None

    thread.busy_since = get_datetime_utc() - timedelta(minutes=1)
    db.add(thread)
    db.commit()
    r = client.post(
        f"{API}/threads/{thread_id}/messages", headers=athlete, json={"content": "hi"}
    )
    assert r.status_code == 409
    thread.busy_since = get_datetime_utc() - timedelta(hours=1)  # stale lock
    db.add(thread)
    db.commit()

    fake.reply("Hi!")
    _say(client, athlete, thread_id, "hi")
    status = client.get(f"{API}/status", headers=athlete).json()
    assert status["enabled"] is True and status["used_today"] == 1
    assert status["provider"] == "Mistral AI"
    monkeypatch.setattr(settings, "COACH_DAILY_MESSAGES", 1)
    r = client.post(
        f"{API}/threads/{thread_id}/messages",
        headers=athlete,
        json={"content": "again"},
    )
    assert r.status_code == 429

    assert client.delete(f"{API}/threads/{thread_id}", headers=other).status_code == 404
    assert (
        client.delete(f"{API}/threads/{thread_id}", headers=athlete).status_code == 200
    )
    assert client.get(f"{API}/threads/{thread_id}", headers=athlete).status_code == 404
