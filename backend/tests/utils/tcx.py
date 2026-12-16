"""Synthetic Garmin TCX generator for tests (no real athlete data)."""

import math
import random
import uuid
from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from app.core.config import settings

TCX_HEADER = """<?xml version="1.0" encoding="UTF-8"?>
<TrainingCenterDatabase
  xmlns:{ext}="http://www.garmin.com/xmlschemas/ActivityExtension/v2"
  xmlns="http://www.garmin.com/xmlschemas/TrainingCenterDatabase/v2">
  <Activities>
    <Activity Sport="Running">
      <Id>{start}</Id>
"""

TCX_FOOTER = """      <Creator><Name>Synthetic Watch</Name></Creator>
    </Activity>
  </Activities>
</TrainingCenterDatabase>
"""


def _iso(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%S.000Z")


def make_tcx(
    start: datetime | None = None,
    laps: list[tuple[int, float]] | None = None,
    *,
    hr_base: float = 120.0,
    hr_per_mps: float = 10.0,
    hr_drift_per_min: float = 0.0,
    cadence_rpm: float = 85.0,
    power_per_mps: float = 90.0,
    with_gps: bool = True,
    with_power: bool = True,
    hill_amplitude_m: float = 0.0,
    pause_after_s: int | None = None,
    pause_s: int = 60,
    ext_prefix: str = "ns3",
) -> bytes:
    """Build a 1 Hz running TCX.

    ``laps`` is a list of ``(duration_s, speed_mps)`` segments.
    """
    start = start or datetime(2026, 1, 5, 7, 0, tzinfo=UTC)
    laps = laps or [(1800, 3.0)]
    lat0, lon0 = 45.0, 9.0
    out = [TCX_HEADER.format(ext=ext_prefix, start=_iso(start))]
    t = start
    elapsed = 0
    dist = 0.0
    for duration, speed in laps:
        lap_start = t
        lap_dist0 = dist
        points: list[str] = []
        hr_values: list[float] = []
        for _ in range(duration):
            if pause_after_s is not None and elapsed == pause_after_s:
                t += timedelta(seconds=pause_s)
            dist += speed
            elapsed += 1
            t += timedelta(seconds=1)
            hr = hr_base + hr_per_mps * speed + hr_drift_per_min * elapsed / 60.0
            hr_values.append(hr)
            alt = 100.0 + hill_amplitude_m * math.sin(dist / 500.0)
            pos = ""
            if with_gps:
                lon = lon0 + dist / (111_320.0 * math.cos(math.radians(lat0)))
                pos = (
                    f"<Position><LatitudeDegrees>{lat0:.7f}</LatitudeDegrees>"
                    f"<LongitudeDegrees>{lon:.7f}</LongitudeDegrees></Position>"
                )
            watts = (
                f"<{ext_prefix}:Watts>{power_per_mps * speed:.0f}</{ext_prefix}:Watts>"
                if with_power
                else ""
            )
            points.append(
                f"<Trackpoint><Time>{_iso(t)}</Time>{pos}"
                f"<AltitudeMeters>{alt:.2f}</AltitudeMeters>"
                f"<DistanceMeters>{dist:.2f}</DistanceMeters>"
                f"<HeartRateBpm><Value>{hr:.0f}</Value></HeartRateBpm>"
                f"<Extensions><{ext_prefix}:TPX><{ext_prefix}:Speed>{speed:.3f}</{ext_prefix}:Speed>"
                f"<{ext_prefix}:RunCadence>{cadence_rpm:.0f}</{ext_prefix}:RunCadence>{watts}"
                f"</{ext_prefix}:TPX></Extensions></Trackpoint>"
            )
        out.append(
            f'<Lap StartTime="{_iso(lap_start)}">'
            f"<TotalTimeSeconds>{duration}</TotalTimeSeconds>"
            f"<DistanceMeters>{dist - lap_dist0:.2f}</DistanceMeters>"
            f"<MaximumSpeed>{speed:.3f}</MaximumSpeed><Calories>{duration // 6}</Calories>"
            f"<AverageHeartRateBpm><Value>{sum(hr_values) / len(hr_values):.0f}</Value></AverageHeartRateBpm>"
            f"<MaximumHeartRateBpm><Value>{max(hr_values):.0f}</Value></MaximumHeartRateBpm>"
            "<Intensity>Active</Intensity><TriggerMethod>Manual</TriggerMethod>"
            f"<Track>{''.join(points)}</Track></Lap>"
        )
    out.append(TCX_FOOTER)
    return "".join(out).encode()


def random_start() -> datetime:
    """A random recent start time, unique enough to avoid dedup collisions."""
    base = datetime.now(UTC).replace(microsecond=0) - timedelta(
        days=random.randint(1, 60)
    )
    return base - timedelta(seconds=random.randint(0, 86_000))


def upload_tcx(
    client: TestClient,
    headers: dict[str, str],
    content: bytes | None = None,
    filename: str | None = None,
) -> dict[str, object]:
    content = content or make_tcx(start=random_start())
    r = client.post(
        f"{settings.API_V1_STR}/activities/upload",
        headers=headers,
        files=[
            (
                "files",
                (filename or f"{uuid.uuid4().hex}.tcx", content, "application/xml"),
            )
        ],
    )
    assert r.status_code == 200, r.text
    result: dict[str, object] = r.json()["results"][0]
    return result
