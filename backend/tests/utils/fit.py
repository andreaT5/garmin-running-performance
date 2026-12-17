"""Synthetic Garmin FIT files and account exports for tests (no real data)."""

import io
import json
import math
import zipfile
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from garmin_fit_sdk import Decoder, Encoder, Profile, Stream

MESG = Profile["mesg_num"]
DEG_TO_SEMICIRCLE = 2**31 / 180.0


def make_fit(
    start: datetime | None = None,
    laps: list[tuple[int, float]] | None = None,
    *,
    sport: str = "running",
    sub_sport: str = "generic",
    file_type: str = "activity",
    hr_base: float = 120.0,
    hr_per_mps: float = 10.0,
    cadence_spm: float = 170.0,
    with_gps: bool = True,
    with_power: bool = False,
    with_session: bool = True,
) -> bytes:
    """Build a 1 Hz FIT activity; ``laps`` is ``[(duration_s, speed_mps), ...]``."""
    start = start or datetime(2026, 1, 5, 7, 0, tzinfo=UTC)
    laps = laps or [(1200, 3.0)]
    enc = Encoder()
    enc.write_mesg(
        {
            "mesg_num": MESG["FILE_ID"],
            "type": file_type,
            "manufacturer": "development",
            "product": 0,
            "serial_number": 4242,
            "time_created": start,
        }
    )
    if file_type != "activity":
        enc.write_mesg(
            {
                "mesg_num": MESG["MONITORING"],
                "timestamp": start,
                "steps": 1000,
            }
        )
        return bytes(enc.close())

    lat0, lon0 = 45.0, 9.0
    t = start
    dist = 0.0
    strides = cadence_spm / 2
    for duration, speed in laps:
        lap_start, lap_dist0 = t, dist
        for _ in range(duration):
            dist += speed
            t += timedelta(seconds=1)
            record: dict[str, object] = {
                "mesg_num": MESG["RECORD"],
                "timestamp": t,
                "distance": dist,
                "enhanced_speed": speed,
                "enhanced_altitude": 100.0,
                "heart_rate": round(hr_base + hr_per_mps * speed),
                "cadence": int(strides),
                "fractional_cadence": strides - int(strides),
            }
            if with_gps:
                lon = lon0 + dist / (111_320.0 * math.cos(math.radians(lat0)))
                record["position_lat"] = round(lat0 * DEG_TO_SEMICIRCLE)
                record["position_long"] = round(lon * DEG_TO_SEMICIRCLE)
            if with_power:
                record["power"] = round(90 * speed)
            enc.write_mesg(record)
        enc.write_mesg(
            {
                "mesg_num": MESG["LAP"],
                "timestamp": t,
                "start_time": lap_start,
                "total_timer_time": float(duration),
                "total_elapsed_time": float(duration),
                "total_distance": dist - lap_dist0,
                "enhanced_max_speed": speed,
                "avg_heart_rate": round(hr_base + hr_per_mps * speed),
                "lap_trigger": "distance",
                "intensity": "active",
                "sport": sport,
            }
        )
    if with_session:
        total = float((t - start).total_seconds())
        enc.write_mesg(
            {
                "mesg_num": MESG["SESSION"],
                "timestamp": t,
                "start_time": start,
                "sport": sport,
                "sub_sport": sub_sport,
                "total_timer_time": total,
                "total_elapsed_time": total,
                "total_distance": dist,
            }
        )
    return bytes(enc.close())


def make_garmin_export(files: dict[str, bytes]) -> bytes:
    """Zip ``files`` the way Garmin's "Export your data" does (nested zip)."""
    inner = io.BytesIO()
    with zipfile.ZipFile(inner, "w", zipfile.ZIP_DEFLATED) as zf:
        for name, data in files.items():
            zf.writestr(name, data)
    outer = io.BytesIO()
    with zipfile.ZipFile(outer, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "DI_CONNECT/DI-Connect-Uploaded-Files/UploadedFiles_0-_Part1.zip",
            inner.getvalue(),
        )
        zf.writestr(
            "DI_CONNECT/DI-Connect-Wellness/athlete_sleepData.json",
            json.dumps([{"calendarDate": "2026-01-05", "deepSleepSeconds": 3600}]),
        )
    return outer.getvalue()


def decode(data: bytes) -> dict[str, Any]:
    """Every message of a FIT file, checked with Garmin's own decoder."""
    decoder = Decoder(Stream.from_byte_array(bytearray(data)))
    assert decoder.is_fit() and decoder.check_integrity()
    decoder = Decoder(Stream.from_byte_array(bytearray(data)))
    messages, errors = decoder.read()
    assert errors == []
    return cast(dict[str, Any], messages)
