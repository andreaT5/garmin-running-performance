import json
import uuid
from collections.abc import Generator
from datetime import timedelta
from typing import Any

import anthropic
import httpx
import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from app.api.routes.coach import get_coach_client
from app.coach.engine import REFUSAL_TEXT, echo_content
from app.coach.prompt import SYSTEM_PROMPT
from app.core.config import settings
from app.main import app
from app.models import CoachMessage, CoachThread, get_datetime_utc
from tests.utils.coach import (
    FakeAnthropic,
    fallback,
    parse_sse,
    text,
    thinking,
    tool_use,
)
from tests.utils.tcx import make_tcx, random_start, upload_tcx
from tests.utils.user import new_user_headers

API = f"{settings.API_V1_STR}/coach"


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> Generator[FakeAnthropic]:
    monkeypatch.setattr(settings, "ANTHROPIC_API_KEY", "test-key")
    client = FakeAnthropic()
    app.dependency_overrides[get_coach_client] = lambda: client
    yield client
    app.dependency_overrides.pop(get_coach_client, None)
    assert client.beta.messages.script == [], "unused scripted replies"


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


def test_disabled_without_api_key(client: TestClient, athlete: dict[str, str]) -> None:
    status = client.get(f"{API}/status", headers=athlete).json()
    assert status["enabled"] is False and status["model"] is None
    r = client.post(f"{API}/threads", headers=athlete, json={})
    assert r.status_code == 503


def test_turn_with_tools_streams_and_persists(
    client: TestClient, athlete: dict[str, str], fake: FakeAnthropic, db: Session
) -> None:
    fake.reply(
        thinking("sig-a"),
        tool_use("toolu_1", "get_athlete_snapshot", {}),
        tool_use("toolu_2", "list_activities", {"limit": 5}),
        stop_reason="tool_use",
    )
    fake.reply(thinking("sig-b"), text("Your easy run looked **steady**."))
    thread_id = _thread(client, athlete)

    events = _say(client, athlete, thread_id, "How did my week go?")
    names = [name for name, _ in events]
    assert names[0] == "start" and names[-1] == "done"
    assert events[0][1]["title"] == "How did my week go?"
    assert "status" in names
    tools = [(d["name"], d["state"]) for n, d in events if n == "tool"]
    assert tools == [
        ("get_athlete_snapshot", "running"),
        ("list_activities", "running"),
        ("get_athlete_snapshot", "done"),
        ("list_activities", "done"),
    ]
    streamed = "".join(d["text"] for n, d in events if n == "delta")
    assert streamed == "Your easy run looked **steady**."
    done = events[-1][1]
    assert done["tools_used"] == ["get_athlete_snapshot", "list_activities"]
    assert done["usage"]["cache_read_tokens"] == 1800

    # Request shape: cached stable prefix, adaptive thinking, fallbacks, betas
    first = fake.calls[0]
    assert first["model"] == settings.COACH_MODEL
    assert first["system"] == [
        {"type": "text", "text": SYSTEM_PROMPT, "cache_control": {"type": "ephemeral"}}
    ]
    assert first["thinking"]["type"] == "adaptive"
    assert first["thinking"]["block_binding"] == {
        "prefix_mismatch_behavior": "drop_block"
    }
    assert first["output_config"] == {"effort": settings.COACH_EFFORT}
    assert first["fallbacks"] == "default"
    assert "server-side-fallback-2026-07-01" in first["betas"]
    assert all(t["eager_input_streaming"] for t in first["tools"])
    assert first["metadata"]["user_id"] != athlete  # opaque id, not an email
    user_turn = first["messages"][-1]
    assert user_turn["content"][0]["text"].startswith("<context>")
    assert "Europe/Rome" in user_turn["content"][0]["text"]
    assert user_turn["content"][1] == {"type": "text", "text": "How did my week go?"}

    # Second request carries the assistant turn verbatim plus tool results
    second = fake.calls[1]["messages"]
    assert second[-2]["content"][0] == {
        "type": "thinking",
        "thinking": "",
        "signature": "sig-a",
    }
    results = second[-1]["content"]
    assert [r["tool_use_id"] for r in results] == ["toolu_1", "toolu_2"]
    snapshot = json.loads(results[0]["content"])
    assert "today" in snapshot and "hr_zones" in snapshot
    runs = json.loads(results[1]["content"])["activities"]
    assert len(runs) == 1 and runs[0]["pace"].endswith("/km")
    assert "latitude" not in results[1]["content"]

    # Persisted: only the two visible messages are returned
    detail = client.get(f"{API}/threads/{thread_id}", headers=athlete).json()
    assert [(m["role"], m["status"]) for m in detail["messages"]] == [
        ("user", "ok"),
        ("assistant", "ok"),
    ]
    assert detail["messages"][1]["text"] == "Your easy run looked **steady**."
    assert detail["messages"][1]["tools_used"] == [
        "get_athlete_snapshot",
        "list_activities",
    ]
    thread = db.get(CoachThread, uuid.UUID(thread_id))
    db.refresh(thread)
    assert thread is not None and thread.busy_since is None


def test_history_is_replayed_append_only(
    client: TestClient, athlete: dict[str, str], fake: FakeAnthropic
) -> None:
    fake.reply(
        thinking("s1"),
        tool_use("toolu_a", "get_goals", {}),
        stop_reason="tool_use",
    )
    fake.reply(thinking("s2"), text("No goals yet."))
    fake.reply(thinking("s3"), text("Set a 10k goal."))
    thread_id = _thread(client, athlete)
    _say(client, athlete, thread_id, "Any goals?")
    _say(client, athlete, thread_id, "What should I aim for?")

    last_request_of_turn_1 = fake.calls[1]["messages"]
    turn_2 = fake.calls[2]["messages"]
    # Everything sent before is replayed byte-for-byte, then the new turns
    assert turn_2[: len(last_request_of_turn_1)] == last_request_of_turn_1
    assert turn_2[len(last_request_of_turn_1)]["content"] == [
        {"type": "thinking", "thinking": "", "signature": "s2"},
        {"type": "text", "text": "No goals yet."},
    ]
    assert turn_2[-1]["role"] == "user"
    assert turn_2[-1]["content"][1]["text"] == "What should I aim for?"


def test_refusal_is_shown_but_left_out_of_context(
    client: TestClient, athlete: dict[str, str], fake: FakeAnthropic
) -> None:
    fake.reply(text("Partial answer that"), stop_reason="refusal")
    fake.reply(thinking(), text("Sure, here is your plan."))
    thread_id = _thread(client, athlete)

    events = _say(client, athlete, thread_id, "Something the classifier dislikes")
    assert events[-1][0] == "error"
    assert events[-1][1]["status"] == "refused"
    assert events[-1][1]["text"] == REFUSAL_TEXT

    _say(client, athlete, thread_id, "Plan my week")
    sent = fake.calls[1]["messages"]
    assert len(sent) == 1  # the refused turn is not replayed
    assert sent[0]["content"][1]["text"] == "Plan my week"

    detail = client.get(f"{API}/threads/{thread_id}", headers=athlete).json()
    assert [m["status"] for m in detail["messages"]] == [
        "refused",
        "refused",
        "ok",
        "ok",
    ]


def test_api_errors_become_error_events(
    client: TestClient, athlete: dict[str, str], fake: FakeAnthropic, db: Session
) -> None:
    request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    fake.fail(anthropic.APIConnectionError(request=request))
    thread_id = _thread(client, athlete)
    events = _say(client, athlete, thread_id, "Hello?")
    assert events[-1][0] == "error"
    assert "Could not reach" in events[-1][1]["text"]
    thread = db.get(CoachThread, uuid.UUID(thread_id))
    db.refresh(thread)
    assert thread is not None and thread.busy_since is None
    rows = db.exec(
        select(CoachMessage).where(CoachMessage.thread_id == uuid.UUID(thread_id))
    ).all()
    assert all(row.api_content is None for row in rows)


def test_tools_validate_input_and_stay_in_tenant(
    client: TestClient,
    athlete: dict[str, str],
    fake: FakeAnthropic,
    db: Session,
) -> None:
    other = new_user_headers(client=client, db=db)
    foreign = upload_tcx(client, other, make_tcx(start=random_start()))
    fake.reply(
        tool_use("t1", "get_activity_details", {"activity_id": "not-a-uuid"}),
        tool_use("t2", "get_activity_details", {"activity_id": foreign["activity_id"]}),
        tool_use("t3", "Get_Goals", {}),  # wrong letter case is tolerated
        tool_use("t4", "drop_tables", {}),
        stop_reason="tool_use",
    )
    fake.reply(text("I could not open that run."))
    thread_id = _thread(client, athlete)
    events = _say(client, athlete, thread_id, "Debrief run X")

    results = {r["tool_use_id"]: r for r in fake.calls[1]["messages"][-1]["content"]}
    assert results["t1"]["is_error"] and "Invalid input" in results["t1"]["content"]
    assert results["t2"]["is_error"] and "No activity" in results["t2"]["content"]
    assert "is_error" not in results["t3"]
    assert results["t4"]["is_error"] and "Unknown tool" in results["t4"]["content"]
    states = [d["state"] for n, d in events if n == "tool" and d["state"] != "running"]
    assert states == ["error", "error", "done", "error"]


def test_truncated_tool_call_is_not_executed(
    client: TestClient, athlete: dict[str, str], fake: FakeAnthropic
) -> None:
    fake.reply(
        text("Let me check"),
        tool_use("t1", "list_activities", {"limit": 5}),
        stop_reason="max_tokens",
    )
    thread_id = _thread(client, athlete)
    events = _say(client, athlete, thread_id, "Long question")
    assert len(fake.calls) == 1
    assert events[-1][0] == "done" and events[-1][1]["status"] == "truncated"
    assert "cut short" in events[-1][1]["text"]


def test_debrief_thread_focuses_the_run(
    client: TestClient, athlete: dict[str, str], fake: FakeAnthropic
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

    fake.reply(text("Solid aerobic run."))
    _say(client, athlete, thread_id, "Debrief this run")
    context = fake.calls[0]["messages"][-1]["content"][0]["text"]
    assert f"id={activity_id}" in context
    # The title is kept for debriefs
    assert (
        client.get(f"{API}/threads/{thread_id}", headers=athlete).json()["title"]
        == thread["title"]
    )


def test_quota_busy_and_ownership(
    client: TestClient,
    athlete: dict[str, str],
    fake: FakeAnthropic,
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

    fake.reply(text("Hi!"))
    _say(client, athlete, thread_id, "hi")
    status = client.get(f"{API}/status", headers=athlete).json()
    assert status["enabled"] is True and status["used_today"] == 1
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


def test_echo_content_after_fallback() -> None:
    blocks = [
        thinking("declined-model"),
        text("Partial "),
        tool_use("t0", "get_goals", {}),
        fallback(),
        thinking("fallback-model"),
        text("full answer"),
    ]
    echoed = echo_content(blocks)
    assert [b["type"] for b in echoed] == [
        "text",
        "fallback",
        "thinking",
        "text",
    ]
    assert echoed[1]["from"] == {"model": "claude-opus-5-5"}
    assert echoed[2]["signature"] == "fallback-model"
