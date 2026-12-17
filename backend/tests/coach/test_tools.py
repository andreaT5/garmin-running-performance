import json
import uuid
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient
from sqlmodel import Session, select

from app.coach.tools import (
    TOOLS,
    ToolContext,
    duration,
    pace,
    run_tool,
    tool_definitions,
)
from app.core.config import settings
from app.models import User
from app.services.scope import TenantScope
from tests.utils.tcx import make_tcx, random_start, upload_tcx
from tests.utils.user import new_user_headers


def _ctx(client: TestClient, db: Session) -> tuple[ToolContext, dict[str, str]]:
    headers = new_user_headers(client=client, db=db)
    for laps in ([(2400, 3.0)], [(600, 3.0), (300, 4.4), (600, 3.0)], [(5400, 3.1)]):
        upload_tcx(client, headers, make_tcx(start=random_start(), laps=laps))
    client.post(
        f"{settings.API_V1_STR}/goals/",
        headers=headers,
        json={
            "title": "100 km",
            "goal_type": "distance",
            "period": "month",
            "target_value": 100,
        },
    )
    me = client.get(f"{settings.API_V1_STR}/users/me", headers=headers).json()
    user = db.exec(select(User).where(User.id == uuid.UUID(me["id"]))).one()
    scope = TenantScope(tenant_id=user.tenant_id, user_id=user.id)
    return ToolContext(session=db, scope=scope, tz=ZoneInfo("Europe/Rome")), headers


def test_every_tool_returns_compact_json(client: TestClient, db: Session) -> None:
    ctx, _ = _ctx(client, db)
    runs, is_error = run_tool(ctx, "list_activities", {"limit": 2})
    assert not is_error
    listed = json.loads(runs)
    assert len(listed["activities"]) == 2 and listed["truncated"] is True
    activity_id = listed["activities"][0]["id"]

    inputs = {
        "get_athlete_snapshot": {},
        "list_activities": {"workout_type": "long"},
        "get_activity_details": {"activity_id": activity_id},
        "get_training_trends": {"bucket": "week", "periods": 8},
        "get_fitness_history": {"days": 120},
        "get_records_and_predictions": {},
        "get_goals": {},
        "get_training_plan": {},
    }
    assert set(inputs) == {t.name for t in TOOLS}
    for name, args in inputs.items():
        out, is_error = run_tool(ctx, name, args)
        assert not is_error, (name, out)
        data = json.loads(out)
        assert data, name
        # GPS never leaves the app through the coach
        assert "latitude" not in out and "route" not in out, name
        assert "null" not in out, name  # None values are stripped

    detail = json.loads(
        run_tool(ctx, "get_activity_details", {"activity_id": activity_id})[0]
    )
    assert detail["laps"] and detail["km_splits"]
    assert detail["pace"].endswith("/km")
    fitness = json.loads(run_tool(ctx, "get_fitness_history", {"days": 120})[0])
    assert fitness["sampling"].startswith("weekly")
    goals = json.loads(run_tool(ctx, "get_goals", {})[0])
    assert goals["active_goals"][0]["title"] == "100 km"
    long_runs = json.loads(
        run_tool(ctx, "list_activities", {"workout_type": "long"})[0]
    )
    assert all(a["type"] == "long" for a in long_runs["activities"])


def test_tool_input_errors(client: TestClient, db: Session) -> None:
    ctx, _ = _ctx(client, db)
    out, is_error = run_tool(ctx, "list_activities", {"limit": 1000})
    assert is_error and "Invalid input" in out
    out, is_error = run_tool(
        ctx, "get_activity_details", {"activity_id": str(uuid.uuid4())}
    )
    assert is_error and "No activity" in out
    out, is_error = run_tool(ctx, "list_activities", "not a dict")
    assert is_error and "INVALID_JSON" in out


def test_definitions_and_formatters() -> None:
    defs = tool_definitions()
    assert [d["function"]["name"] for d in defs] == [t.name for t in TOOLS]
    for d in defs:
        assert d["type"] == "function"
        fn = d["function"]
        assert fn["parameters"]["type"] == "object"
        assert fn["parameters"]["additionalProperties"] is False
        assert len(fn["description"]) > 80
    assert pace(1000 / 300) == "5:00/km"
    assert pace(0) is None
    assert duration(3725) == "1:02:05" and duration(65) == "1:05"
