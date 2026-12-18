import io
import json
import re
import uuid
import zipfile
from collections.abc import Generator
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from app.api.routes.coach import get_ai_client
from app.core.config import settings
from app.main import app
from app.models import (
    Goal,
    PlanJob,
    PlanRevision,
    PlanWeek,
    PlanWorkout,
    TrainingPlan,
    User,
)
from app.plans.prompt import PLAN_SYSTEM_PROMPT, REVIEW_SYSTEM_PROMPT
from app.plans.rules import DAY_NAMES, DAYS, monday, weeks_to_json
from tests.utils.coach import FakeAI, parse_sse, stream
from tests.utils.fit import decode
from tests.utils.tcx import make_tcx, upload_tcx
from tests.utils.user import new_user_headers

API = f"{settings.API_V1_STR}/plans"
TZ = ZoneInfo("Europe/Rome")


def _today() -> date:
    return datetime.now(TZ).date()


def _data(params: dict[str, Any]) -> dict[str, Any]:
    content = params["messages"][1]["content"]
    match = re.search(r"<data>\n(.*)\n</data>", content, re.S)
    assert match, content[:200]
    data: dict[str, Any] = json.loads(match.group(1))
    return data


def _workout(day: str, kind: str, km: float) -> dict[str, Any]:
    return {
        "day": day,
        "type": kind,
        "title": f"{kind.title()} {km:g} km",
        "description": "Warm up 10 min, then steady; cool down.",
        "distance_km": km,
        "duration_min": None,
        "target_pace": "5:40-6:00/km" if kind != "tempo" else "4:50/km",
        "target_hr": "Z2 130-145 bpm",
        "key": kind in ("tempo", "long"),
    }


def _weeks_for(data: dict[str, Any]) -> list[dict[str, Any]]:
    """A plan that follows the request: run days, calendar and week targets."""
    run_days = [DAY_NAMES.index(d) for d in data["availability"]["run_days"]]
    long_day = data["availability"]["long_run_day"]
    race_km = data["race"]["distance_km"]
    weeks = []
    for entry in data["calendar"]:
        start = date.fromisoformat(entry["monday"])
        first = (
            date.fromisoformat(entry["first_day"][:10])
            if "first_day" in entry
            else start
        )
        race = (
            date.fromisoformat(entry["race_day"][:10]) if "race_day" in entry else None
        )
        days = [
            d
            for d in run_days
            if start + timedelta(days=d) >= first
            and not (race and start + timedelta(days=d) >= race)
        ]
        long_km = entry["long_run_km"]
        has_long = long_km is not None and DAY_NAMES.index(long_day) in days
        others = [d for d in days if not (has_long and DAY_NAMES[d] == long_day)]
        rest = entry["target_km"] - (long_km if has_long else 0)
        each = round(rest / len(others), 1) if others else 0
        # Build and peak weeks open with a quality session
        hard = entry["phase"] in ("build", "peak") and len(days) >= 2
        workouts = []
        for d in days:
            if has_long and DAY_NAMES[d] == long_day:
                workouts.append(_workout(DAYS[d], "long", long_km))
            elif each > 0:
                kind = "tempo" if hard and d == others[0] else "easy"
                workouts.append(_workout(DAYS[d], kind, each))
        if race:
            workouts.append(_workout(DAYS[race.weekday()], "race", race_km))
        weeks.append(
            {
                "week": entry["week"],
                "phase": entry["phase"],
                "focus": "Aerobic base; two short strength sessions.",
                "workouts": workouts,
            }
        )
    return weeks


def planner(params: dict[str, Any]) -> list[dict[str, Any]]:
    data = _data(params)
    plan = {
        "title": "Half marathon plan",
        "summary": "## Approach\nBuild aerobic volume gently (BMI considered).",
        "weeks": _weeks_for(data),
    }
    return stream(json.dumps(plan), usage=(5000, 3000, 0))


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> Generator[FakeAI]:
    monkeypatch.setattr(settings, "AI_API_KEY", "test-key")
    client = FakeAI()
    app.dependency_overrides[get_ai_client] = lambda: client
    yield client
    app.dependency_overrides.pop(get_ai_client, None)
    assert client.script == [], "unused scripted replies"


def _goals(client: TestClient, headers: dict[str, str]) -> dict[str, Any]:
    goals = client.get(f"{settings.API_V1_STR}/goals/", headers=headers).json()
    return {g["id"]: g for g in goals["data"]}


@pytest.fixture
def runner(client: TestClient, db: Session) -> dict[str, str]:
    """A user with weight and height but no runs."""
    headers = new_user_headers(client=client, db=db)
    r = client.put(
        f"{settings.API_V1_STR}/athlete/profile",
        headers=headers,
        json={"weight_kg": 82, "height_cm": 176, "birth_year": 1988, "sex": "male"},
    )
    assert r.status_code == 200, r.text
    return headers


@pytest.fixture
def athlete(client: TestClient, runner: dict[str, str]) -> dict[str, str]:
    headers = runner
    # Three recent easy runs
    for days_ago in (3, 6, 9):
        start = datetime.combine(
            _today() - timedelta(days=days_ago), datetime.min.time()
        )
        upload_tcx(
            client,
            headers,
            make_tcx(start=start.replace(hour=7, tzinfo=TZ), laps=[(2400, 2.9)]),
        )
    return headers


def _run_on(
    client: TestClient, headers: dict[str, str], day: date, seconds: int
) -> None:
    start = datetime.combine(day, datetime.min.time()).replace(hour=8, tzinfo=TZ)
    upload_tcx(client, headers, make_tcx(start=start, laps=[(seconds, 2.9)]))


def _month_before(client: TestClient, headers: dict[str, str], first: date) -> None:
    """Four weeks of ~26 km (7 + 7 + 12) before the plan's first Monday."""
    for week in range(1, 5):
        start = first - timedelta(weeks=week)
        for offset, seconds in ((1, 2400), (3, 2400), (6, 4140)):
            _run_on(client, headers, start + timedelta(days=offset), seconds)


def _race(weeks_away: int = 10) -> dict[str, Any]:
    race_day = monday(_today()) + timedelta(weeks=weeks_away - 1, days=6)
    return {
        "name": "City Half",
        "distance_m": 21097.5,
        "date": race_day.isoformat(),
        "target_time_s": 6600,
    }


def _create(
    client: TestClient, headers: dict[str, str], **body: Any
) -> list[tuple[str, dict[str, Any]]]:
    payload = {
        "race": _race(),
        "run_days": [1, 3, 5, 6],
        "long_run_day": 6,
        "language": "it-IT",
        **body,
    }
    r = client.post(
        f"{API}/", headers=headers, params={"tz": "Europe/Rome"}, json=payload
    )
    assert r.status_code == 200, r.text
    return parse_sse(r.text)


def _user(db: Session, headers: dict[str, str], client: TestClient) -> User:
    me = client.get(f"{settings.API_V1_STR}/users/me", headers=headers).json()
    return db.exec(select(User).where(User.id == uuid.UUID(me["id"]))).one()


def test_creation_is_validated_before_anything_runs(
    client: TestClient, db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    headers = new_user_headers(client=client, db=db)
    body = {"race": _race(), "run_days": [1, 3, 6]}
    assert client.post(f"{API}/", headers=headers, json=body).status_code == 503
    status = client.get(f"{API}/status", headers=headers).json()
    assert status["enabled"] is False

    monkeypatch.setattr(settings, "AI_API_KEY", "test-key")
    r = client.post(f"{API}/", headers=headers, json=body)
    assert r.status_code == 422 and "weight and height" in r.json()["detail"]
    client.put(
        f"{settings.API_V1_STR}/athlete/profile",
        headers=headers,
        json={"weight_kg": 60, "height_cm": 165},
    )
    too_far = {**body, "race": _race(weeks_away=40)}
    r = client.post(f"{API}/", headers=headers, json=too_far)
    assert r.status_code == 422 and "between 2 and 32 weeks" in r.json()["detail"]
    r = client.post(
        f"{API}/", headers=headers, json={**body, "run_days": [1, 3], "long_run_day": 5}
    )
    assert r.status_code == 422
    r = client.post(f"{API}/", headers=headers, json={"run_days": [1, 3]})
    assert r.status_code == 422  # neither a goal nor a race
    r = client.post(f"{API}/", headers=headers, json={**body, "ambition": "extreme"})
    assert r.status_code == 422

    goal = client.post(
        f"{settings.API_V1_STR}/goals/",
        headers=headers,
        json={
            "title": "200 km",
            "goal_type": "distance",
            "period": "month",
            "target_value": 200000,
        },
    ).json()
    r = client.post(
        f"{API}/", headers=headers, json={"goal_id": goal["id"], "run_days": [1, 3]}
    )
    assert r.status_code == 422 and "race goal" in r.json()["detail"]
    other = new_user_headers(client=client, db=db)
    client.put(
        f"{settings.API_V1_STR}/athlete/profile",
        headers=other,
        json={"weight_kg": 60, "height_cm": 165},
    )
    r = client.post(
        f"{API}/", headers=other, json={"goal_id": goal["id"], "run_days": [1, 3]}
    )
    assert r.status_code == 404
    # Nothing was started
    assert client.get(f"{API}/status", headers=headers).json()["used_today"] == 0


def test_create_plan_end_to_end(
    client: TestClient, athlete: dict[str, str], fake: FakeAI, db: Session
) -> None:
    fake.then(planner)
    events = _create(
        client, athlete, notes="Left calf gets tight", ambition="ambitious"
    )
    names = [n for n, _ in events]
    assert names[0] == "start" and names[-1] == "done"
    stages = [d["stage"] for n, d in events if n == "status"]
    assert stages[:2] == ["reading", "designing"] and stages[-1] == "saving"
    progress = [d for n, d in events if n == "progress"]
    assert progress and progress[-1]["weeks_done"] == progress[-1]["weeks_total"] == 10
    plan_id = events[-1][1]["plan_id"]

    (request,) = fake.calls
    assert request["messages"][0] == {"role": "system", "content": PLAN_SYSTEM_PROMPT}
    assert request["max_tokens"] == settings.AI_PLAN_MAX_TOKENS
    assert request["reasoning_effort"] == "high"
    assert request["response_format"]["type"] == "json_schema"
    assert request["response_format"]["json_schema"]["strict"] is True
    assert request["messages"][1]["content"].startswith(
        "Language for all text: Italian"
    )
    data = _data(request)
    profile = data["athlete"]["profile"]
    assert profile == {
        "sex": "male",
        "age": _today().year - 1988,
        "weight_kg": 82.0,
        "height_cm": 176.0,
        "bmi": 26.5,
    }
    assert data["guidance"]["max_weekly_volume_increase_pct"] == 8
    assert data["guidance"]["ambition"] == "ambitious"
    assert "BMI 26.5" in data["guidance"]["why"][0]
    assert data["availability"]["athlete_notes"] == "Left calf gets tight"
    assert data["race"]["target_time"] == "1:50:00"
    assert len(data["calendar"]) == 10
    assert len(data["athlete"]["runs_last_3_weeks"]) == 3

    plan = client.get(
        f"{API}/{plan_id}", headers=athlete, params={"tz": "Europe/Rome"}
    ).json()
    assert plan["title"] == "Half marathon plan" and plan["status"] == "active"
    assert plan["language"] == "it-IT" and plan["days_per_week"] == 4
    assert plan["ambition"] == "ambitious"
    assert len(plan["weeks"]) == 10 and plan["weeks"][0]["is_current"] is True
    workouts = [w for week in plan["weeks"] for w in week["workouts"]]
    assert all(date.fromisoformat(w["date"]) >= _today() for w in workouts)
    assert all(
        date.fromisoformat(w["date"]).weekday() in (1, 3, 5, 6) for w in workouts
    )
    assert workouts[-1]["type"] == "race" and workouts[-1]["date"] == _race()["date"]
    assert plan["active_revision"]["warnings"] == []
    assert plan["proposal"] is None and plan["review_due_week"] is None
    assert plan["summary"].startswith("## Approach")

    goal = _goals(client, athlete)[plan["goal_id"]]
    assert goal["goal_type"] == "race_time" and goal["end_date"] == _race()["date"]
    assert goal["target_value"] == 6600

    job = db.exec(select(PlanJob).where(PlanJob.plan_id == uuid.UUID(plan_id))).one()
    assert job.status == "done" and job.output_tokens == 3000
    listed = client.get(f"{API}/", headers=athlete).json()
    assert [p["id"] for p in listed["data"]] == [plan_id]

    # The coach can read the plan
    from app.coach.tools import ToolContext, run_tool
    from app.services.scope import TenantScope

    user = _user(db, athlete, client)
    ctx = ToolContext(
        session=db, scope=TenantScope(tenant_id=user.tenant_id, user_id=user.id), tz=TZ
    )
    out, is_error = run_tool(ctx, "get_training_plan", {})
    assert not is_error
    seen = json.loads(out)
    assert seen["race"]["name"] == "City Half" and seen["current_week"] == 1


def test_rule_violations_are_sent_back_for_a_fix(
    client: TestClient, athlete: dict[str, str], fake: FakeAI
) -> None:
    def sloppy(params: dict[str, Any]) -> list[dict[str, Any]]:
        data = _data(params)
        weeks = _weeks_for(data)
        weeks[1]["workouts"].append(_workout("mon", "easy", 30))  # wrong day, too much
        return stream(json.dumps({"title": "T", "summary": "S", "weeks": weeks}))

    fake.then(sloppy)
    fake.reply("not json at all")
    fake.then(planner)
    events = _create(client, athlete)
    assert events[-1][0] == "done"
    assert [
        d["attempt"] for n, d in events if n == "status" and d["stage"] == "fixing"
    ] == [2, 3]
    first_fix = fake.calls[1]["messages"]
    assert first_fix[2]["role"] == "assistant"
    feedback = first_fix[3]["content"]
    assert feedback.startswith("Fix these problems")
    assert "not one of the athlete's running days" in feedback
    assert "has 5 runs" in feedback
    assert fake.calls[2]["messages"][3]["content"].startswith("That was not valid JSON")
    plan = client.get(f"{API}/{events[-1][1]['plan_id']}", headers=athlete).json()
    assert plan["active_revision"]["warnings"] == []


def test_unusable_answers_fail_cleanly(
    client: TestClient, athlete: dict[str, str], fake: FakeAI, db: Session
) -> None:
    for _ in range(3):
        fake.reply('{"title": "x"}')
    events = _create(client, athlete)
    assert events[-1] == (
        "error",
        {"message": "The AI service did not return a usable plan. Please try again."},
    )
    assert client.get(f"{API}/", headers=athlete).json()["count"] == 0
    user = _user(db, athlete, client)
    job = db.exec(select(PlanJob).where(PlanJob.user_id == user.id)).one()
    db.refresh(job)
    assert job.status == "error" and job.plan_id is None
    # No goal was left behind
    assert db.exec(select(Goal).where(Goal.user_id == user.id)).all() == []


def _seed_plan(
    db: Session, user: User, weeks_before: int = 2, weeks_after: int = 6
) -> TrainingPlan:
    """An active plan that started ``weeks_before`` weeks ago (Tue/Thu/Sat/Sun)."""
    first = monday(_today()) - timedelta(weeks=weeks_before)
    total = weeks_before + weeks_after + 1
    race_day = first + timedelta(weeks=total - 1, days=6)
    goal = Goal(
        tenant_id=user.tenant_id,
        user_id=user.id,
        title="Spring Half",
        goal_type="race_time",
        period="custom",
        target_value=6600,
        race_distance_m=21097.5,
        start_date=first,
        end_date=race_day,
    )
    db.add(goal)
    db.flush()
    weeks = []
    for i in range(total):
        start = first + timedelta(weeks=i)
        is_race = i == total - 1
        workouts = [
            PlanWorkout(
                date=start + timedelta(days=1),
                type="easy",
                title="Easy 6",
                distance_km=6,
            ),
            PlanWorkout(
                date=start + timedelta(days=3),
                type="tempo",
                title="Tempo 7",
                distance_km=7,
                key=True,
            ),
        ]
        if is_race:
            workouts.append(
                PlanWorkout(date=race_day, type="race", title="Race", distance_km=21.1)
            )
        else:
            workouts.append(
                PlanWorkout(
                    date=start + timedelta(days=6),
                    type="long",
                    title="Long 10",
                    distance_km=10,
                    key=True,
                )
            )
        weeks.append(
            PlanWeek(
                index=i + 1,
                start_date=start,
                phase="race" if is_race else "build",
                focus="f",
                planned_km=sum(w.distance_km or 0 for w in workouts),
                workouts=workouts,
            )
        )
    plan = TrainingPlan(
        tenant_id=user.tenant_id,
        user_id=user.id,
        goal_id=goal.id,
        title="Spring plan",
        race_name="Spring Half",
        race_distance_m=21097.5,
        race_date=race_day,
        target_time_s=6600,
        start_date=first,
        days_per_week=4,
        run_days=[1, 3, 5, 6],
        long_run_day=6,
        language="en",
        summary="Approach",
    )
    db.add(plan)
    db.flush()
    db.add(
        PlanRevision(
            plan_id=plan.id,
            tenant_id=user.tenant_id,
            user_id=user.id,
            number=1,
            kind="initial",
            status="active",
            weeks=weeks_to_json(weeks),
        )
    )
    db.commit()
    db.refresh(plan)
    return plan


def reviewer(params: dict[str, Any]) -> list[dict[str, Any]]:
    """Copies the remaining plan, shortening the next long run by 2 km."""
    data = _data(params)
    weeks = data["remaining_plan"]
    first_long = next(w for wk in weeks for w in wk["workouts"] if w["type"] == "long")
    first_long["distance_km"] -= 2
    first_long["title"] = "Long 8 (eased)"
    return stream(
        json.dumps(
            {
                "assessment": "Tempo missed; long run done. Ease the next long run.",
                "changes": ["Sunday long run shortened to 8 km."],
                "weeks": weeks,
            }
        )
    )


def test_weekly_review_proposal_accept_and_reject(
    client: TestClient, runner: dict[str, str], fake: FakeAI, db: Session
) -> None:
    athlete = runner
    user = _user(db, athlete, client)
    plan = _seed_plan(db, user)
    _month_before(client, athlete, plan.start_date)
    last_monday = monday(_today()) - timedelta(weeks=1)
    # Last week: Tuesday done, Thursday tempo missed, Sunday long done, a Friday extra
    for offset, seconds in ((1, 2100), (4, 1500), (6, 4500)):
        _run_on(client, athlete, last_monday + timedelta(days=offset), seconds)

    url = f"{API}/{plan.id}"
    detail = client.get(url, headers=athlete, params={"tz": "Europe/Rome"}).json()
    assert detail["review_due_week"] == last_monday.isoformat()
    week = next(
        w for w in detail["weeks"] if w["start_date"] == last_monday.isoformat()
    )
    assert [w["status"] for w in week["workouts"]] == ["done", "missed", "done"]
    assert len(week["extra_activities"]) == 1 and week["actual_km"] > 0
    assert detail["compliance"]["planned_sessions"] >= 3

    fake.then(reviewer)
    r = client.post(
        f"{url}/review",
        headers=athlete,
        params={"tz": "Europe/Rome"},
        json={"note": "Calf a bit sore"},
    )
    assert r.status_code == 200, r.text
    events = parse_sse(r.text)
    assert events[-1][0] == "done", events[-1]
    request = fake.calls[0]
    assert request["messages"][0]["content"] == REVIEW_SYSTEM_PROMPT
    data = _data(request)
    assert data["athlete_note"] == "Calf a bit sore"
    assert (
        data["last_week"]["done_sessions"] == 2
        and data["last_week"]["planned_sessions"] == 3
    )
    assert data["current_week"] == 3
    assert request["response_format"]["json_schema"]["name"] == "plan_review"

    detail = client.get(url, headers=athlete, params={"tz": "Europe/Rome"}).json()
    proposal = detail["proposal"]
    assert (
        proposal["kind"] == "review" and proposal["athlete_note"] == "Calf a bit sore"
    )
    assert proposal["changes"] == ["Sunday long run shortened to 8 km."]
    changed = [c for c in proposal["diff"] if c["kind"] == "changed"]
    assert len(changed) == 1 and changed[0]["after"]["distance_km"] == 8
    assert detail["review_due_week"] is None  # reviewed

    # A second review is refused while the proposal is open? No: it replaces it.
    r = client.post(
        f"{url}/revisions/{proposal['id']}/accept",
        headers=athlete,
        params={"tz": "Europe/Rome"},
    )
    assert r.status_code == 200, r.text
    accepted = r.json()
    assert accepted["proposal"] is None
    assert accepted["active_revision"]["id"] == proposal["id"]
    longs = [
        w
        for wk in accepted["weeks"]
        for w in wk["workouts"]
        if w["type"] == "long" and date.fromisoformat(w["date"]) >= _today()
    ]
    assert longs[0]["distance_km"] == 8
    past = [
        w
        for wk in accepted["weeks"]
        for w in wk["workouts"]
        if date.fromisoformat(w["date"]) < last_monday
    ]
    assert all(w["title"] in ("Easy 6", "Tempo 7", "Long 10") for w in past)
    assert [h["status"] for h in accepted["history"]] == ["active", "superseded"]
    r = client.post(f"{url}/revisions/{proposal['id']}/accept", headers=athlete)
    assert r.status_code == 409

    # Rejecting keeps the plan as it is
    db.exec(
        select(TrainingPlan).where(TrainingPlan.id == plan.id)
    ).one().last_review_week = None
    db.commit()
    fake.then(reviewer)
    client.post(f"{url}/review", headers=athlete, json={})
    pending = client.get(url, headers=athlete).json()["proposal"]
    r = client.post(f"{url}/revisions/{pending['id']}/reject", headers=athlete)
    assert r.json()["proposal"] is None
    assert r.json()["active_revision"]["id"] == proposal["id"]


def test_regenerate_applies_new_running_days(
    client: TestClient, athlete: dict[str, str], fake: FakeAI, db: Session
) -> None:
    user = _user(db, athlete, client)
    plan = _seed_plan(db, user, weeks_before=1, weeks_after=4)

    def regen(params: dict[str, Any]) -> list[dict[str, Any]]:
        data = _data(params)
        assert data["availability"]["run_days"] == ["Monday", "Wednesday", "Saturday"]
        assert data["availability"]["long_run_day"] == "Saturday"
        assert "changed their availability" in data["request"]
        assert data["guidance"]["ambition"] == "steady"
        # A plan for the new days that follows the recomputed guidance
        answer = {
            "assessment": "Rebuilt on Mon/Wed/Sat.",
            "changes": ["Moved runs."],
            "weeks": _weeks_for(data),
        }
        return stream(json.dumps(answer))

    fake.then(regen)
    r = client.post(
        f"{API}/{plan.id}/regenerate",
        headers=athlete,
        params={"tz": "Europe/Rome"},
        json={"run_days": [0, 2, 5], "long_run_day": 5, "ambition": "steady"},
    )
    events = parse_sse(r.text)
    assert events[-1][0] == "done", events
    detail = client.get(
        f"{API}/{plan.id}", headers=athlete, params={"tz": "Europe/Rome"}
    ).json()
    assert detail["run_days"] == [0, 2, 5] and detail["long_run_day"] == 5
    assert detail["ambition"] == "steady"
    assert detail["proposal"] is None
    assert detail["active_revision"]["kind"] == "regenerate"
    future = [
        w
        for wk in detail["weeks"]
        for w in wk["workouts"]
        if date.fromisoformat(w["date"]) >= _today() and w["type"] != "race"
    ]
    assert future and all(
        date.fromisoformat(w["date"]).weekday() in (0, 2, 5) for w in future
    )
    r = client.post(
        f"{API}/{plan.id}/regenerate",
        headers=athlete,
        json={"run_days": [0, 2], "long_run_day": 6},
    )
    assert r.status_code == 422


@pytest.mark.usefixtures("fake")
def test_locks_quota_ownership_and_lifecycle(
    client: TestClient,
    athlete: dict[str, str],
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = _user(db, athlete, client)
    plan = _seed_plan(db, user)
    goal_id = plan.goal_id
    url = f"{API}/{plan.id}"
    other = new_user_headers(client=client, db=db)
    assert client.get(url, headers=other).status_code == 404
    assert client.post(f"{url}/review", headers=other, json={}).status_code == 404
    assert client.delete(url, headers=other).status_code == 404

    job = PlanJob(
        tenant_id=user.tenant_id, user_id=user.id, kind="review", stage="designing"
    )
    db.add(job)
    db.commit()
    status = client.get(f"{API}/status", headers=athlete).json()
    assert status["enabled"] and status["provider"] == "Mistral AI"
    assert (
        status["running_job"]["id"] == str(job.id)
        and status["running_job"]["stage"] == "designing"
    )
    assert (
        client.get(f"{API}/jobs/{job.id}", headers=athlete).json()["status"]
        == "running"
    )
    assert client.get(f"{API}/jobs/{job.id}", headers=other).status_code == 404
    r = client.post(f"{url}/review", headers=athlete, json={})
    assert r.status_code == 409
    job.status = "done"
    db.add(job)
    db.commit()
    monkeypatch.setattr(settings, "PLAN_DAILY_GENERATIONS", 1)
    r = client.post(f"{url}/review", headers=athlete, json={})
    assert r.status_code == 429

    r = client.patch(
        url, headers=athlete, json={"status": "archived", "title": "Old plan"}
    )
    assert r.json()["status"] == "archived" and r.json()["title"] == "Old plan"
    monkeypatch.setattr(settings, "PLAN_DAILY_GENERATIONS", 10)
    assert client.post(f"{url}/review", headers=athlete, json={}).status_code == 409
    assert client.delete(url, headers=athlete).status_code == 200
    assert client.get(url, headers=athlete).status_code == 404
    # The race goal stays
    assert str(goal_id) in _goals(client, athlete)


def test_generated_steps_are_kept_and_exported(
    client: TestClient, athlete: dict[str, str], fake: FakeAI
) -> None:
    def with_steps(params: dict[str, Any]) -> list[dict[str, Any]]:
        weeks = _weeks_for(_data(params))
        long_run = next(w for w in weeks[1]["workouts"] if w["type"] == "long")
        long_run["steps"] = [
            {
                "reps": 1,
                "steps": [
                    {
                        "kind": "run",
                        "distance_km": long_run["distance_km"] - 2,
                        "duration_min": None,
                        "target_pace": "5:50-6:10/km",
                        "target_hr": None,
                    }
                ],
            },
            {
                "reps": 2,
                "steps": [
                    {
                        "kind": "run",
                        "distance_km": 1,
                        "duration_min": None,
                        "target_pace": "5:05/km",
                        "target_hr": None,
                    },
                    # Malformed values are dropped, never fatal
                    {
                        "kind": "jog",
                        "distance_km": -1,
                        "duration_min": None,
                        "target_pace": None,
                        "target_hr": None,
                    },
                ],
            },
        ]
        plan = {"title": "Plan", "summary": "Approach", "weeks": weeks}
        return stream(json.dumps(plan), usage=(5000, 3000, 0))

    fake.then(with_steps)
    events = _create(client, athlete)
    plan_id = events[-1][1]["plan_id"]
    (request,) = fake.calls
    schema = request["response_format"]["json_schema"]["schema"]
    workout_schema = schema["properties"]["weeks"]["items"]["properties"]["workouts"]
    assert "steps" in workout_schema["items"]["required"]

    plan = client.get(
        f"{API}/{plan_id}", headers=athlete, params={"tz": "Europe/Rome"}
    ).json()
    week = plan["weeks"][1]
    long_run = next(w for w in week["workouts"] if w["type"] == "long")
    first, repeat = long_run["steps"]
    assert first["steps"][0]["target_pace"] == "5:50-6:10/km"
    assert repeat["reps"] == 2
    assert [s["kind"] for s in repeat["steps"]] == ["run", "recovery"]
    assert repeat["steps"][1]["distance_km"] is None

    r = client.get(f"{API}/{plan_id}/workouts/{long_run['date']}/fit", headers=athlete)
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/vnd.ant.fit"
    assert r.headers["content-disposition"].endswith('.fit"')
    steps = decode(r.content)["workout_step_mesgs"]
    assert [s["intensity"] for s in steps[:3]] == ["active", "active", "recovery"]
    assert steps[3]["repeat_steps"] == 2 and steps[3]["duration_step"] == 1


def test_fit_downloads(
    client: TestClient, athlete: dict[str, str], db: Session
) -> None:
    user = _user(db, athlete, client)
    plan = _seed_plan(db, user)
    url = f"{API}/{plan.id}"
    detail = client.get(url, headers=athlete, params={"tz": "Europe/Rome"}).json()
    week = detail["weeks"][2]
    tempo = next(w for w in week["workouts"] if w["type"] == "tempo")

    r = client.get(f"{url}/workouts/{tempo['date']}/fit", headers=athlete)
    assert r.status_code == 200
    assert r.headers["content-disposition"] == (
        f'attachment; filename="{tempo["date"]}-tempo-7.fit"'
    )
    (workout,) = decode(r.content)["workout_mesgs"]
    assert workout["wkt_name"].endswith("Tempo 7")
    # No steps: warm-up, main set and cool-down end with the lap button
    assert len(decode(r.content)["workout_step_mesgs"]) == 3

    r = client.get(f"{url}/weeks/{week['index']}/fit", headers=athlete)
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    with zipfile.ZipFile(io.BytesIO(r.content)) as archive:
        assert len(archive.namelist()) == len(week["workouts"]) == 3
        for name in archive.namelist():
            decode(archive.read(name))

    monday_free = week["start_date"]
    assert (
        client.get(f"{url}/workouts/{monday_free}/fit", headers=athlete).status_code
        == 404
    )
    assert client.get(f"{url}/weeks/99/fit", headers=athlete).status_code == 404
    other = new_user_headers(client=client, db=db)
    assert (
        client.get(f"{url}/workouts/{tempo['date']}/fit", headers=other).status_code
        == 404
    )
    assert client.get(f"{url}/weeks/1/fit", headers=other).status_code == 404


# ---------------------------------------------------------------------------
# Running partners
# ---------------------------------------------------------------------------


def _light_weeks(data: dict[str, Any], *, tempo: bool = False) -> list[dict[str, Any]]:
    """Remaining weeks any review check accepts: two easy 4 km runs a week
    (the first one a tempo run with ``tempo``), one in the race week."""
    run_days = [DAY_NAMES.index(d) for d in data["availability"]["run_days"]]
    race_km = data["race"]["distance_km"]
    weeks = []
    pending_tempo = tempo
    for entry in data["calendar"]:
        start = date.fromisoformat(entry["monday"])
        race = (
            date.fromisoformat(entry["race_day"][:10]) if "race_day" in entry else None
        )
        days = [
            d
            for d in run_days
            if start + timedelta(days=d) > _today()
            and not (race and start + timedelta(days=d) >= race)
        ][: 1 if race else 2]
        workouts = []
        for d in days:
            kind = "tempo" if pending_tempo else "easy"
            pending_tempo = False
            workouts.append(_workout(DAYS[d], kind, 4))
        if race:
            workouts.append(_workout(DAYS[race.weekday()], "race", race_km))
        weeks.append(
            {
                "week": entry["week"],
                "phase": entry.get("phase", "build"),
                "focus": "Easy together.",
                "workouts": workouts,
            }
        )
    return weeks


@pytest.fixture
def partner(client: TestClient, db: Session) -> dict[str, str]:
    """A slower, older partner with a higher BMI: two 5 km runs last week."""
    headers = new_user_headers(client=client, db=db)
    r = client.put(
        f"{settings.API_V1_STR}/athlete/profile",
        headers=headers,
        json={"weight_kg": 95, "height_cm": 170, "birth_year": 1960, "sex": "female"},
    )
    assert r.status_code == 200, r.text
    last_week = monday(_today()) - timedelta(weeks=1)
    for offset in (1, 3):
        start = datetime.combine(
            last_week + timedelta(days=offset), datetime.min.time()
        )
        upload_tcx(
            client,
            headers,
            make_tcx(start=start.replace(hour=18, tzinfo=TZ), laps=[(2100, 2.5)]),
        )
    return headers


def _email(client: TestClient, headers: dict[str, str]) -> str:
    me = client.get(f"{settings.API_V1_STR}/users/me", headers=headers).json()
    return str(me["email"])


def _detail(client: TestClient, headers: dict[str, str], plan_id: Any) -> Any:
    r = client.get(f"{API}/{plan_id}", headers=headers, params={"tz": "Europe/Rome"})
    assert r.status_code == 200, r.text
    return r.json()


def test_a_partner_joins_and_the_plan_is_rebuilt_for_the_weaker(
    client: TestClient,
    athlete: dict[str, str],
    partner: dict[str, str],
    fake: FakeAI,
    db: Session,
) -> None:
    owner = _user(db, athlete, client)
    plan = _seed_plan(db, owner, weeks_before=1, weeks_after=6)
    mate = _user(db, partner, client)
    own_plan = _seed_plan(db, mate, weeks_before=1, weeks_after=4)
    db.commit()
    email = _email(client, partner)
    name = email.split("@")[0]
    url = f"{API}/{plan.id}/partner"

    # Inviting: someone else on the server, one partner at a time
    r = client.post(url, headers=athlete, json={"email": "nobody@example.com"})
    assert r.status_code == 404
    r = client.post(url, headers=athlete, json={"email": _email(client, athlete)})
    assert r.status_code == 422
    r = client.post(url, headers=partner, json={"email": email})
    assert r.status_code == 404  # not their plan
    r = client.post(url, headers=athlete, json={"email": email})
    assert r.status_code == 200, r.text
    assert r.json()["partner"] == {
        "name": name,
        "status": "invited",
        "role": "partner",
        "done_sessions": 0,
        "planned_sessions": 0,
    }
    assert client.post(url, headers=athlete, json={"email": email}).status_code == 409

    # The invitation, but not the plan, until they accept
    invites = client.get(f"{API}/invitations", headers=partner).json()
    assert invites["count"] == 1
    assert invites["data"][0]["plan_id"] == str(plan.id)
    assert invites["data"][0]["race_name"] == "Spring Half"
    assert client.get(f"{API}/{plan.id}", headers=partner).status_code == 404
    assert client.get(f"{API}/invitations", headers=athlete).json()["count"] == 0

    def joiner(params: dict[str, Any]) -> list[dict[str, Any]]:
        data = _data(params)
        assert "running partner just joined" in data["request"]
        shared = data["shared_plan"]
        assert sorted(shared["athletes"]) == sorted([name, owner.email.split("@")[0]])
        # The slower partner sets the paces; the other one is described too
        assert shared["pace_setter"] == name
        assert data["athlete"]["name"] == name and "records" in data["partner"]
        assert set(data["last_week"]) == {name, owner.email.split("@")[0]}
        # The weakest in every respect: BMI 32.9 and age 67 set the limits,
        # without saying whose they are
        guidance = data["guidance"]
        assert guidance["max_weekly_volume_increase_pct"] == 6
        assert guidance["cutback_week_every"] == 3
        why = " ".join(guidance["why"])
        assert "One partner's BMI is 30 or more" in why
        assert "32.9" not in why and "Age 6" not in why
        answer = {
            "assessment": "Rebuilt for both of you.",
            "changes": ["Easier weeks."],
            "weeks": _light_weeks(data, tempo=True),
        }
        return stream(json.dumps(answer))

    fake.then(joiner)
    r = client.post(
        f"{url}/accept", headers=partner, params={"tz": "Europe/Rome"}, json={}
    )
    events = parse_sse(r.text)
    assert events[-1][0] == "done", events
    assert REVIEW_SYSTEM_PROMPT.count("Shared plans") == 1
    assert client.get(f"{API}/invitations", headers=partner).json()["count"] == 0

    # Both see the shared plan; the partner's own plan was archived
    plans = {p["id"]: p for p in client.get(f"{API}/", headers=partner).json()["data"]}
    assert plans[str(plan.id)]["role"] == "partner"
    assert plans[str(plan.id)]["status"] == "active"
    assert plans[str(own_plan.id)]["status"] == "archived"

    mine = _detail(client, athlete, plan.id)
    theirs = _detail(client, partner, plan.id)
    assert mine["role"] == "owner" and theirs["role"] == "partner"
    # The partner's history starts when they joined: the summaries written
    # for the owner alone (their body metrics) stay private
    assert [r["kind"] for r in theirs["history"]] == ["regenerate"]
    assert [r["kind"] for r in mine["history"]] == ["regenerate", "initial"]
    assert mine["partner"]["name"] == name and mine["partner"]["status"] == "active"
    assert theirs["partner"]["role"] == "owner"
    assert mine["active_revision"]["kind"] == "regenerate"
    future = [
        w
        for wk in mine["weeks"]
        for w in wk["workouts"]
        if date.fromisoformat(w["date"]) > _today()
    ]
    # No personal heart-rate targets in a shared plan
    assert future and all(w["target_hr"] is None for w in future)
    # Each sees their own runs, and only whether the other one ran
    my_runs = {
        a["id"] for wk in mine["weeks"] for w in wk["workouts"] for a in w["activities"]
    }
    their_runs = {
        a["id"]
        for wk in theirs["weeks"]
        for w in wk["workouts"]
        for a in w["activities"]
    }
    their_runs |= {a["id"] for wk in theirs["weeks"] for a in wk["extra_activities"]}
    assert not my_runs & their_runs
    assert all(
        w["partner_status"] in ("done", "missed", "today", "upcoming")
        for wk in mine["weeks"]
        for w in wk["workouts"]
    )
    # Tempo paces: written for the slower partner, faster for the owner
    tempo = next(w for w in future if w["type"] == "tempo")
    their_tempo = next(
        w
        for wk in theirs["weeks"]
        for w in wk["workouts"]
        if w["date"] == tempo["date"]
    )
    assert their_tempo["target_pace"] == "4:50/km" and theirs["pace_factor"] is None
    assert mine["pace_factor"] is not None and mine["pace_factor"] < 1
    assert tempo["target_pace"] != "4:50/km"
    fit = f"{API}/{plan.id}/workouts/{tempo['date']}/fit"
    assert (
        client.get(fit, headers=athlete).content
        != client.get(fit, headers=partner).content
    )

    # Only the owner renames, archives or deletes
    patch = client.patch(f"{API}/{plan.id}", headers=partner, json={"title": "Ours"})
    assert patch.status_code == 403
    assert client.delete(f"{API}/{plan.id}", headers=partner).status_code == 403

    # The partner leaves: the plan is the owner's again
    assert client.delete(url, headers=partner).status_code == 200
    assert client.get(f"{API}/{plan.id}", headers=partner).status_code == 404
    assert _detail(client, athlete, plan.id)["partner"] is None


def test_declining_an_invitation(
    client: TestClient, athlete: dict[str, str], partner: dict[str, str], db: Session
) -> None:
    plan = _seed_plan(db, _user(db, athlete, client))
    db.commit()
    url = f"{API}/{plan.id}/partner"
    client.post(url, headers=athlete, json={"email": _email(client, partner)})
    assert client.delete(url, headers=partner).status_code == 200
    assert client.get(f"{API}/invitations", headers=partner).json()["count"] == 0
    assert _detail(client, athlete, plan.id)["partner"] is None
    assert client.delete(url, headers=partner).status_code == 404
    r = client.post(url + "/accept", headers=partner, json={})
    assert r.status_code in (404, 503)  # no invitation (or no AI)


def test_shared_changes_apply_once_both_partners_accept(
    client: TestClient,
    athlete: dict[str, str],
    partner: dict[str, str],
    fake: FakeAI,
    db: Session,
) -> None:
    plan = _seed_plan(db, _user(db, athlete, client), weeks_before=1, weeks_after=5)
    mate = _user(db, partner, client)
    plan.partner_user_id, plan.partner_status = mate.id, "active"
    plan.partner_since = plan.start_date
    db.add(plan)
    db.commit()
    name = mate.email.split("@")[0]

    def reviewer(params: dict[str, Any]) -> list[dict[str, Any]]:
        data = _data(params)
        assert data["shared_plan"]["note_from"] is not None
        answer = {
            "assessment": "Both of you ran well.",
            "changes": ["Easier Tuesday."],
            "weeks": _light_weeks(data),
        }
        return stream(json.dumps(answer))

    # A weekly review asked by the owner: a proposal for both
    fake.then(reviewer)
    r = client.post(
        f"{API}/{plan.id}/review",
        headers=athlete,
        params={"tz": "Europe/Rome"},
        json={"note": "Tired legs"},
    )
    assert parse_sse(r.text)[-1][0] == "done"
    proposal = _detail(client, athlete, plan.id)["proposal"]
    rev = f"{API}/{plan.id}/revisions/{proposal['id']}"
    r = client.post(f"{rev}/accept", headers=athlete, params={"tz": "Europe/Rome"})
    waiting = r.json()["proposal"]
    assert waiting["approved_by_me"] and waiting["waiting_for"] == name
    seen = _detail(client, partner, plan.id)["proposal"]
    assert seen["approved_by_partner"] and not seen["approved_by_me"]
    assert seen["waiting_for"] is None
    r = client.post(f"{rev}/accept", headers=partner, params={"tz": "Europe/Rome"})
    assert r.json()["proposal"] is None
    assert r.json()["active_revision"]["kind"] == "review"

    # A rebuild asked by the partner waits for the owner
    def rebuild(params: dict[str, Any]) -> list[dict[str, Any]]:
        data = _data(params)
        assert data["availability"]["run_days"] == ["Monday", "Wednesday", "Saturday"]
        answer = {
            "assessment": "Rebuilt on Mon/Wed/Sat.",
            "changes": ["Moved runs."],
            "weeks": _light_weeks(data),
        }
        return stream(json.dumps(answer))

    fake.then(rebuild)
    r = client.post(
        f"{API}/{plan.id}/regenerate",
        headers=partner,
        params={"tz": "Europe/Rome"},
        json={"run_days": [0, 2, 5], "long_run_day": 5, "ambition": "steady"},
    )
    assert parse_sse(r.text)[-1][0] == "done"
    detail = _detail(client, athlete, plan.id)
    assert detail["run_days"] == [1, 3, 5, 6]  # not yet
    proposal = detail["proposal"]
    assert proposal["kind"] == "regenerate" and proposal["approved_by_partner"]
    r = client.post(
        f"{API}/{plan.id}/revisions/{proposal['id']}/accept",
        headers=athlete,
        params={"tz": "Europe/Rome"},
    )
    applied = r.json()
    assert applied["proposal"] is None
    assert applied["run_days"] == [0, 2, 5] and applied["ambition"] == "steady"
