import gzip
import io
import uuid
import zipfile

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from app.core.config import settings
from app.models import ActivityStream, Lap
from tests.utils.fit import make_fit, make_garmin_export
from tests.utils.tcx import make_tcx, random_start, upload_tcx
from tests.utils.user import new_user_headers

API = f"{settings.API_V1_STR}/activities"


@pytest.fixture(scope="module")
def athlete(client: TestClient, db: Session) -> dict[str, str]:
    return new_user_headers(client=client, db=db)


@pytest.fixture(scope="module")
def other_athlete(client: TestClient, db: Session) -> dict[str, str]:
    return new_user_headers(client=client, db=db)


def test_upload_creates_activity(
    client: TestClient, athlete: dict[str, str], db: Session
) -> None:
    content = make_tcx(start=random_start(), laps=[(600, 3.0), (600, 3.5)])
    result = upload_tcx(client, athlete, content, "morning.tcx")
    assert result["status"] == "created"
    activity_id = result["activity_id"]

    r = client.get(f"{API}/{activity_id}", headers=athlete)
    assert r.status_code == 200
    detail = r.json()
    assert detail["distance_m"] == pytest.approx(600 * 3.0 + 600 * 3.5, rel=0.01)
    assert detail["source_filename"] == "morning.tcx"
    assert len(detail["laps"]) == 2
    assert detail["laps"][1]["avg_speed_mps"] == pytest.approx(3.5, rel=0.02)
    assert len(detail["splits"]) == 4
    assert len(detail["hr_zone_bands"]) == 5
    assert isinstance(detail["insights"], list)
    assert detail["workout_type"] in {
        "recovery",
        "easy",
        "long",
        "tempo",
        "intervals",
        "race",
    }

    # tenant_id is stored on children rows too
    lap = db.exec(
        select(Lap).where(Lap.activity_id == uuid.UUID(str(activity_id)))
    ).first()
    stream = db.get(ActivityStream, uuid.UUID(str(activity_id)))
    assert lap is not None and stream is not None
    assert lap.tenant_id == stream.tenant_id


def test_upload_detects_duplicates(client: TestClient, athlete: dict[str, str]) -> None:
    content = make_tcx(start=random_start())
    assert upload_tcx(client, athlete, content)["status"] == "created"
    assert upload_tcx(client, athlete, content)["status"] == "duplicate"


def test_upload_flags_threshold_changes(client: TestClient, db: Session) -> None:
    """A first upload replaces the default thresholds with estimated ones."""
    headers = new_user_headers(client=client, db=db)
    content = make_tcx(start=random_start(), laps=[(900, 3.5)], hr_base=150)
    r = client.post(
        f"{API}/upload",
        headers=headers,
        files=[("files", ("first.tcx", content, "application/xml"))],
    )
    assert r.status_code == 200
    assert r.json()["thresholds_changed"] is True

    # Re-uploading the same file creates nothing, so nothing can change
    r = client.post(
        f"{API}/upload",
        headers=headers,
        files=[("files", ("first.tcx", content, "application/xml"))],
    )
    assert r.json()["results"][0]["status"] == "duplicate"
    assert r.json()["thresholds_changed"] is False

    r = client.post(f"{API}/recompute", headers=headers)
    assert r.status_code == 200
    assert r.json()["updated"] == 1


def test_upload_rejects_invalid_file(
    client: TestClient, athlete: dict[str, str]
) -> None:
    result = upload_tcx(client, athlete, b"<html>nope</html>", "bad.tcx")
    assert result["status"] == "error"
    assert "TCX" in str(result["message"])


def test_upload_gzip_and_zip(client: TestClient, athlete: dict[str, str]) -> None:
    gz = gzip.compress(make_tcx(start=random_start()))
    assert upload_tcx(client, athlete, gz, "run.tcx.gz")["status"] == "created"

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("export/a.tcx", make_tcx(start=random_start()))
        zf.writestr("export/b.tcx", make_tcx(start=random_start()))
        zf.writestr("export/readme.txt", "ignored")
    r = client.post(
        f"{API}/upload",
        headers=athlete,
        files=[("files", ("export.zip", buf.getvalue(), "application/zip"))],
    )
    assert r.status_code == 200
    statuses = [x["status"] for x in r.json()["results"]]
    assert statuses == ["created", "created"]


def test_list_filter_sort_and_paginate(client: TestClient, db: Session) -> None:
    headers = new_user_headers(client=client, db=db)
    for speed in (2.8, 3.2, 3.6):
        upload_tcx(client, headers, make_tcx(start=random_start(), laps=[(900, speed)]))
    r = client.get(
        f"{API}/", headers=headers, params={"sort": "-avg_speed_mps", "limit": 2}
    )
    assert r.status_code == 200
    body = r.json()
    assert body["count"] == 3
    assert len(body["data"]) == 2
    assert body["data"][0]["avg_speed_mps"] > body["data"][1]["avg_speed_mps"]
    r = client.get(f"{API}/", headers=headers, params={"q": "zzz-no-match"})
    assert r.json()["count"] == 0
    r = client.get(f"{API}/", headers=headers, params={"sort": "bogus"})
    assert r.status_code == 422


def test_streams_are_columnar(client: TestClient, athlete: dict[str, str]) -> None:
    activity_id = upload_tcx(client, athlete)["activity_id"]
    r = client.get(f"{API}/{activity_id}/streams", headers=athlete)
    assert r.status_code == 200
    s = r.json()
    n = len(s["time_s"])
    assert n == 1800
    for key in (
        "distance_m",
        "heart_rate",
        "speed_mps",
        "cadence_spm",
        "power_w",
        "gap_speed_mps",
        "moving",
    ):
        assert len(s[key]) == n
    assert s["cadence_spm"][100] == 170


def test_update_download_and_delete(
    client: TestClient, athlete: dict[str, str]
) -> None:
    content = make_tcx(start=random_start())
    activity_id = upload_tcx(client, athlete, content, "orig.tcx")["activity_id"]

    r = client.patch(
        f"{API}/{activity_id}",
        headers=athlete,
        json={
            "name": "Race day",
            "workout_type": "race",
            "rpe": 9,
            "notes": "PB attempt",
        },
    )
    assert r.status_code == 200
    assert r.json()["name"] == "Race day"
    assert r.json()["workout_type"] == "race"
    r = client.patch(
        f"{API}/{activity_id}", headers=athlete, json={"workout_type": "nap"}
    )
    assert r.status_code == 422

    r = client.get(f"{API}/{activity_id}/file", headers=athlete)
    assert r.status_code == 200
    assert r.content == content
    assert "orig.tcx" in r.headers["content-disposition"]

    r = client.delete(f"{API}/{activity_id}", headers=athlete)
    assert r.status_code == 200
    assert client.get(f"{API}/{activity_id}", headers=athlete).status_code == 404


def test_recompute_keeps_user_override(
    client: TestClient, athlete: dict[str, str]
) -> None:
    activity_id = upload_tcx(client, athlete)["activity_id"]
    client.patch(f"{API}/{activity_id}", headers=athlete, json={"workout_type": "race"})
    r = client.post(f"{API}/recompute", headers=athlete)
    assert r.status_code == 200
    assert r.json()["updated"] >= 1
    assert (
        client.get(f"{API}/{activity_id}", headers=athlete).json()["workout_type"]
        == "race"
    )


def test_tenant_isolation(
    client: TestClient, athlete: dict[str, str], other_athlete: dict[str, str]
) -> None:
    activity_id = upload_tcx(client, athlete)["activity_id"]
    for method, suffix in (
        ("get", ""),
        ("get", "/streams"),
        ("get", "/file"),
        ("patch", ""),
        ("delete", ""),
    ):
        kwargs = {"json": {"name": "hijack"}} if method == "patch" else {}
        r = getattr(client, method)(
            f"{API}/{activity_id}{suffix}", headers=other_athlete, **kwargs
        )
        assert r.status_code == 404, (method, suffix)
    assert client.get(f"{API}/", headers=other_athlete).json()["count"] == 0
    # The owner still sees it untouched
    r = client.get(f"{API}/{activity_id}", headers=athlete)
    assert r.status_code == 200 and r.json()["name"] != "hijack"


def test_same_file_can_be_uploaded_by_different_tenants(
    client: TestClient, athlete: dict[str, str], other_athlete: dict[str, str]
) -> None:
    content = make_tcx(start=random_start())
    assert upload_tcx(client, athlete, content)["status"] == "created"
    assert upload_tcx(client, other_athlete, content)["status"] == "created"


def test_requires_authentication(client: TestClient) -> None:
    assert client.get(f"{API}/").status_code == 401


def _post_files(
    client: TestClient, headers: dict[str, str], files: list[tuple[str, bytes]]
) -> list[dict[str, object]]:
    r = client.post(
        f"{API}/upload",
        headers=headers,
        files=[("files", (n, d, "application/octet-stream")) for n, d in files],
    )
    assert r.status_code == 200, r.text
    return r.json()["results"]


def test_upload_fit_files(client: TestClient, db: Session) -> None:
    headers = new_user_headers(client=client, db=db)
    run_start = random_start()
    results = _post_files(
        client,
        headers,
        [
            ("run.fit", make_fit(start=run_start, laps=[(900, 3.1), (300, 4.0)])),
            ("ride.fit", make_fit(start=random_start(), sport="cycling")),
            ("steps.fit", make_fit(file_type="monitoring_b")),
            ("broken.fit", b"\x0e\x10\x00\x00\x10\x00\x00\x00.FIT" + b"\xff" * 64),
        ],
    )
    assert [r["status"] for r in results] == ["created", "skipped", "skipped", "error"]
    assert "cycling" in str(results[1]["message"])
    assert "Not an activity file" in str(results[2]["message"])

    activity_id = results[0]["activity_id"]
    detail = client.get(f"{API}/{activity_id}", headers=headers).json()
    assert detail["sport"] == "Running"
    assert len(detail["laps"]) == 2
    assert detail["avg_cadence_spm"] == pytest.approx(170, abs=1)

    # The original FIT comes back byte-for-byte with the right type
    r = client.get(f"{API}/{activity_id}/file", headers=headers)
    assert r.headers["content-type"] == "application/vnd.ant.fit"
    assert 'filename="run.fit"' in r.headers["content-disposition"]
    assert r.content[8:12] == b".FIT"

    # The same run exported as TCX is recognised as a duplicate
    tcx = make_tcx(start=run_start, laps=[(900, 3.1), (300, 4.0)])
    assert upload_tcx(client, headers, tcx)["status"] == "duplicate"


def test_upload_zip_of_fit_files(client: TestClient, athlete: dict[str, str]) -> None:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("a.fit", make_fit(start=random_start()))
        zf.writestr("b.fit.gz", gzip.compress(make_fit(start=random_start())))
        zf.writestr("c.tcx", make_tcx(start=random_start()))
    results = _post_files(client, athlete, [("bundle.zip", buf.getvalue())])
    assert [r["status"] for r in results] == ["created", "created", "created"]


def test_full_garmin_export_points_to_the_browser_import(
    client: TestClient, athlete: dict[str, str]
) -> None:
    export = make_garmin_export({"x_1.fit": make_fit(start=random_start())})
    [result] = _post_files(client, athlete, [("garmin.zip", export)])
    assert result["status"] == "error"
    assert "Garmin account export" in str(result["message"])
