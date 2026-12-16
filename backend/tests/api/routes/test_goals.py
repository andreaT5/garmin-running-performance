from datetime import UTC, date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from app.core.config import settings
from tests.utils.tcx import make_tcx, upload_tcx
from tests.utils.user import new_user_headers

API = f"{settings.API_V1_STR}/goals"


@pytest.fixture(scope="module")
def athlete(client: TestClient, db: Session) -> dict[str, str]:
    headers = new_user_headers(client=client, db=db)
    today = datetime.now(UTC).replace(hour=6, minute=0, second=0, microsecond=0)
    upload_tcx(
        client, headers, make_tcx(start=today - timedelta(hours=1), laps=[(1800, 3.5)])
    )
    return headers


def test_distance_goal_progress(client: TestClient, athlete: dict[str, str]) -> None:
    r = client.post(
        API + "/",
        headers=athlete,
        json={
            "title": "Run 5 km this week",
            "goal_type": "distance",
            "period": "week",
            "target_value": 5000,
        },
    )
    assert r.status_code == 200, r.text
    progress = r.json()["progress"]
    assert progress["current_value"] == pytest.approx(6300, abs=10)
    assert progress["status"] == "achieved"
    assert progress["history"]


def test_race_time_goal(client: TestClient, athlete: dict[str, str]) -> None:
    today = date.today()
    r = client.post(
        API + "/",
        headers=athlete,
        json={
            "title": "Sub 20 5K",
            "goal_type": "race_time",
            "period": "custom",
            "target_value": 1200,
            "race_distance_m": 5000,
            "start_date": str(today),
            "end_date": str(today + timedelta(days=60)),
        },
    )
    assert r.status_code == 200, r.text
    progress = r.json()["progress"]
    assert progress["current_value"] > 1200
    assert progress["status"] in {"behind", "at_risk"}


def test_goal_validation(client: TestClient, athlete: dict[str, str]) -> None:
    bad = [
        {
            "title": "x",
            "goal_type": "race_time",
            "period": "year",
            "target_value": 1200,
        },
        {"title": "x", "goal_type": "distance", "period": "custom", "target_value": 10},
        {"title": "x", "goal_type": "distance", "period": "week", "target_value": -1},
        {"title": "x", "goal_type": "swim", "period": "week", "target_value": 1},
    ]
    for payload in bad:
        assert client.post(API + "/", headers=athlete, json=payload).status_code == 422


def test_update_list_delete_and_isolation(
    client: TestClient, athlete: dict[str, str], db: Session
) -> None:
    r = client.post(
        API + "/",
        headers=athlete,
        json={
            "title": "Monthly runs",
            "goal_type": "activities",
            "period": "month",
            "target_value": 12,
        },
    )
    goal_id = r.json()["id"]
    r = client.patch(
        f"{API}/{goal_id}",
        headers=athlete,
        json={"target_value": 15, "is_active": False},
    )
    assert r.status_code == 200
    assert r.json()["target_value"] == 15 and r.json()["is_active"] is False

    other = new_user_headers(client=client, db=db)
    assert (
        client.patch(f"{API}/{goal_id}", headers=other, json={"title": "x"}).status_code
        == 404
    )
    assert client.delete(f"{API}/{goal_id}", headers=other).status_code == 404
    assert client.get(API + "/", headers=other).json()["count"] == 0

    assert any(
        g["id"] == goal_id
        for g in client.get(API + "/", headers=athlete).json()["data"]
    )
    assert client.delete(f"{API}/{goal_id}", headers=athlete).status_code == 200
    assert client.delete(f"{API}/{goal_id}", headers=athlete).status_code == 404
