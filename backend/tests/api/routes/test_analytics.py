from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from app.core.config import settings
from tests.utils.tcx import make_tcx, upload_tcx
from tests.utils.user import new_user_headers

API = f"{settings.API_V1_STR}/analytics"
TZ = {"tz": "Europe/Rome"}


@pytest.fixture(scope="module")
def athlete(client: TestClient, db: Session) -> dict[str, str]:
    headers = new_user_headers(client=client, db=db)
    now = datetime.now(UTC).replace(hour=6, minute=0, second=0, microsecond=0)
    # Four weeks of training: easy runs + one faster session per week
    for day in range(1, 29):
        if day % 7 in (0, 3):
            continue
        speed = 3.8 if day % 7 == 5 else 3.0
        upload_tcx(
            client,
            headers,
            make_tcx(start=now - timedelta(days=day), laps=[(2400, speed)]),
        )
    return headers


def test_overview(client: TestClient, athlete: dict[str, str]) -> None:
    r = client.get(f"{API}/overview", headers=athlete, params=TZ)
    assert r.status_code == 200
    body = r.json()
    assert body["all_time"]["count"] == 20
    assert body["fitness"]["ctl"] > 0
    assert body["fitness"]["acwr"] is not None
    assert body["vdot"] is not None
    assert body["thresholds"]["max_hr"]["source"] == "estimated"
    assert isinstance(body["insights"], list) and body["insights"]


def test_trends_week_and_month(client: TestClient, athlete: dict[str, str]) -> None:
    r = client.get(f"{API}/trends", headers=athlete, params={**TZ, "bucket": "week"})
    assert r.status_code == 200
    buckets = r.json()["buckets"]
    assert len(buckets) >= 26
    assert sum(b["count"] for b in buckets) == 20
    busy = [b for b in buckets if b["count"]]
    assert all(len(b["hr_zones_s"]) == 5 for b in busy)
    assert all(b["avg_speed_mps"] for b in busy)
    r = client.get(f"{API}/trends", headers=athlete, params={**TZ, "bucket": "month"})
    assert r.status_code == 200
    assert sum(b["count"] for b in r.json()["buckets"]) == 20


def test_fitness_series(client: TestClient, athlete: dict[str, str]) -> None:
    r = client.get(f"{API}/fitness", headers=athlete, params={**TZ, "days": 30})
    assert r.status_code == 200
    days = r.json()["days"]
    assert len(days) == 28  # first run 27 days ago (day 28 is a rest day)
    assert days[-1]["ctl"] > days[0]["ctl"]


def test_records(client: TestClient, athlete: dict[str, str]) -> None:
    r = client.get(f"{API}/records", headers=athlete, params=TZ)
    assert r.status_code == 200
    body = r.json()
    five_k = next(e for e in body["best_efforts"] if e["label"] == "5 km")
    assert five_k["all_time"]["value"] == pytest.approx(5000 / 3.8, abs=2)
    assert five_k["history"]
    assert body["speed_curve"]["all_time"][0]["value"] == pytest.approx(3.8, abs=0.01)
    assert body["power_curve"]["last_90"]
    assert body["vdot"] is not None
    marathon = next(p for p in body["predictions"] if p["label"] == "Marathon")
    assert marathon["vdot_time_s"] > 3 * 3600
    assert [p["name"] for p in body["training_paces"]][0] == "Easy"


def test_activity_points(client: TestClient, athlete: dict[str, str]) -> None:
    r = client.get(f"{API}/activity-points", headers=athlete, params=TZ)
    assert r.status_code == 200
    assert len(r.json()["data"]) == 20


def test_empty_athlete(client: TestClient, db: Session) -> None:
    headers = new_user_headers(client=client, db=db)
    for ep in ("overview", "trends", "fitness", "records", "activity-points"):
        r = client.get(f"{API}/{ep}", headers=headers, params=TZ)
        assert r.status_code == 200, ep
    assert client.get(f"{API}/overview", headers=headers).json()["insights"] == []


def test_invalid_timezone_falls_back_to_utc(
    client: TestClient, athlete: dict[str, str]
) -> None:
    r = client.get(f"{API}/overview", headers=athlete, params={"tz": "Mars/Olympus"})
    assert r.status_code == 200
