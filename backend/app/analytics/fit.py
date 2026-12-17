"""Garmin FIT activity parser.

Decodes with Garmin's official ``garmin-fit-sdk`` and maps every *running*
session onto the same :class:`ParsedActivity` the TCX parser produces, so
the whole analytics pipeline is format-agnostic.

* Only ``file_id.type == activity`` files are accepted: a Garmin account
  export also contains thousands of monitoring, sleep, settings and ECG FIT
  files, which are reported as "not an activity" rather than as errors.
* Multisport files (brick sessions) yield one activity per running session.
* Positions are converted from semicircles to degrees; running cadence is
  stored by FIT per leg (strides/min + fractional part) and doubled to
  steps/min, matching the TCX ``RunCadence`` handling.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from garmin_fit_sdk import Decoder, Stream

from app.analytics.tcx import ParsedActivity, ParsedLap, normalise_order

SEMICIRCLE_TO_DEG = 180.0 / 2**31
RUNNING_SPORTS = {"running"}
MAX_FIT_BYTES = 25 * 1024 * 1024

# FIT enums -> the TCX vocabulary already used by the UI and lap tables.
_LAP_TRIGGER = {
    "manual": "Manual",
    "time": "Time",
    "distance": "Distance",
    "position_start": "Location",
    "position_lap": "Location",
    "position_waypoint": "Location",
    "position_marked": "Location",
    "session_end": "Manual",
    "fitness_equipment": "Manual",
}
_INTENSITY = {
    "active": "Active",
    "rest": "Resting",
    "warmup": "Warmup",
    "cooldown": "Cooldown",
    "recovery": "Recovery",
    "interval": "Active",
}


class FitParseError(ValueError):
    """The upload is not a decodable FIT file."""


@dataclass
class FitSkipped(Exception):
    """A valid FIT file that holds nothing to import (not a run / not an activity)."""

    reason: str

    def __str__(self) -> str:
        return self.reason


def looks_like_fit(data: bytes) -> bool:
    return len(data) >= 12 and data[8:12] == b".FIT"


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int | float):
        return float(value)
    return None


def _dt(value: Any) -> datetime | None:
    if not isinstance(value, datetime):
        return None
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _first(msg: dict[Any, Any], *keys: str) -> float | None:
    for key in keys:
        value = _num(msg.get(key))
        if value is not None:
            return value
    return None


def _label(value: Any) -> str:
    return str(value).replace("_", " ") if value is not None else "unknown"


def _device(messages: dict[str, list[dict[Any, Any]]]) -> str | None:
    candidates = [*messages.get("file_id_mesgs", [])]
    candidates += [
        d
        for d in messages.get("device_info_mesgs", [])
        if d.get("device_index") in ("creator", 0)
    ]
    for msg in candidates:
        product = msg.get("garmin_product") or msg.get("product_name")
        if isinstance(product, str) and product:
            maker = msg.get("manufacturer")
            prefix = f"{str(maker).title()} " if isinstance(maker, str) else ""
            return f"{prefix}{product}"
    return None


def _cadence_spm(record: dict[Any, Any]) -> float | None:
    cadence = _num(record.get("cadence"))
    if cadence is None:
        return None
    fractional = _num(record.get("fractional_cadence")) or 0.0
    return (cadence + fractional) * 2


def _session_bounds(session: dict[Any, Any]) -> tuple[datetime, datetime] | None:
    start = _dt(session.get("start_time"))
    if start is None:
        return None
    end = _dt(session.get("timestamp"))
    elapsed = _num(session.get("total_elapsed_time"))
    if elapsed is not None:
        end = max(end or start, start + timedelta(seconds=elapsed))
    return start, end or datetime.max.replace(tzinfo=UTC)


def _build_activity(
    session: dict[Any, Any],
    bounds: tuple[datetime, datetime],
    records: list[dict[Any, Any]],
    laps: list[dict[Any, Any]],
    device: str | None,
) -> ParsedActivity | None:
    start, end = bounds
    parsed = ParsedActivity(
        sport="Running",
        external_id=start.isoformat().replace("+00:00", "Z"),
        start_time=start,
        device=device,
        laps=[],
    )
    for rec in records:
        ts = _dt(rec.get("timestamp"))
        if ts is None or ts < start or ts > end:
            continue
        lat = _num(rec.get("position_lat"))
        lon = _num(rec.get("position_long"))
        if lat is None or lon is None or (lat == 0 and lon == 0):
            lat = lon = None
        parsed.time.append(ts)
        parsed.distance_m.append(_num(rec.get("distance")))
        parsed.latitude.append(lat * SEMICIRCLE_TO_DEG if lat is not None else None)
        parsed.longitude.append(lon * SEMICIRCLE_TO_DEG if lon is not None else None)
        parsed.altitude_m.append(_first(rec, "enhanced_altitude", "altitude"))
        parsed.heart_rate.append(_num(rec.get("heart_rate")))
        parsed.speed_mps.append(_first(rec, "enhanced_speed", "speed"))
        parsed.cadence_spm.append(_cadence_spm(rec))
        parsed.power_w.append(_num(rec.get("power")))

    if parsed.n_points < 2:
        return None
    normalise_order(parsed)

    session_laps = sorted(
        (
            lap
            for lap in laps
            if (ls := _dt(lap.get("start_time"))) is not None and start <= ls <= end
        ),
        key=lambda lap: lap["start_time"],
    )
    times = parsed.time

    def first_after(moment: datetime, inclusive: bool) -> int:
        # A sample stamped exactly on a lap boundary closes the previous lap
        # (same convention as TCX, where it sits in that lap's <Track>).
        return next(
            (
                k
                for k, t in enumerate(times)
                if t > moment or (inclusive and t == moment)
            ),
            len(times),
        )

    for i, lap in enumerate(session_laps):
        lap_start = _dt(lap["start_time"])
        assert lap_start is not None
        first = first_after(lap_start, inclusive=i == 0)
        next_start = (
            _dt(session_laps[i + 1]["start_time"])
            if i + 1 < len(session_laps)
            else None
        )
        last = (
            first_after(next_start, inclusive=False)
            if next_start is not None
            else len(times)
        )
        calories = _num(lap.get("total_calories"))
        parsed.laps.append(
            ParsedLap(
                start_time=lap_start,
                total_time_s=_first(lap, "total_timer_time", "total_elapsed_time")
                or 0.0,
                distance_m=_num(lap.get("total_distance")) or 0.0,
                max_speed_mps=_first(lap, "enhanced_max_speed", "max_speed"),
                calories=int(calories) if calories is not None else None,
                avg_hr=_num(lap.get("avg_heart_rate")),
                max_hr=_num(lap.get("max_heart_rate")),
                intensity=_INTENSITY.get(str(lap.get("intensity")), None),
                trigger_method=_LAP_TRIGGER.get(str(lap.get("lap_trigger")), None),
                first_point=first,
                last_point=max(first, last),
            )
        )
    if not parsed.laps:
        parsed.laps.append(
            ParsedLap(
                start_time=start,
                total_time_s=_first(session, "total_timer_time", "total_elapsed_time")
                or (times[-1] - times[0]).total_seconds(),
                distance_m=_num(session.get("total_distance"))
                or next((d for d in reversed(parsed.distance_m) if d), 0.0),
                max_speed_mps=_first(session, "enhanced_max_speed", "max_speed"),
                calories=None,
                avg_hr=_num(session.get("avg_heart_rate")),
                max_hr=_num(session.get("max_heart_rate")),
                intensity="Active",
                trigger_method="Manual",
                first_point=0,
                last_point=parsed.n_points,
            )
        )
    return parsed


def parse_fit(data: bytes) -> list[ParsedActivity]:
    """Parse a FIT file and return one entry per running session.

    Raises :class:`FitParseError` for corrupt input and :class:`FitSkipped`
    for valid files that contain no running activity.
    """
    if len(data) > MAX_FIT_BYTES:
        raise FitParseError("FIT file is too large")
    if not looks_like_fit(data):
        raise FitParseError("Not a FIT file")
    try:
        decoder = Decoder(Stream.from_byte_array(bytearray(data)))
        decoded, errors = decoder.read(
            convert_datetimes_to_dates=True,
            convert_types_to_strings=True,
            merge_heart_rates=True,
        )
    except Exception as exc:  # the SDK raises bare exceptions on bad input
        raise FitParseError(f"Invalid FIT file: {exc}") from exc
    # The SDK types each message kind as its own TypedDict; this module reads
    # them defensively as plain dicts (fields vary across devices/firmware).
    messages = cast(dict[str, list[dict[Any, Any]]], decoded)
    if errors and not messages.get("record_mesgs"):
        raise FitParseError(f"Invalid FIT file: {errors[0]}")

    file_type = (messages.get("file_id_mesgs") or [{}])[0].get("type")
    if file_type != "activity":
        raise FitSkipped(f"Not an activity file ({_label(file_type)})")

    sessions = messages.get("session_mesgs") or []
    if not sessions:
        sports = messages.get("sport_mesgs") or [{}]
        # Truncated activity without a session summary: use the whole file.
        records = messages.get("record_mesgs") or []
        first_ts = next((t for r in records if (t := _dt(r.get("timestamp")))), None)
        if first_ts is None:
            raise FitParseError("The FIT file does not contain any records")
        sessions = [
            {
                "sport": sports[0].get("sport", "running"),
                "start_time": first_ts,
                "timestamp": datetime.max.replace(tzinfo=UTC),
            }
        ]

    running = [s for s in sessions if s.get("sport") in RUNNING_SPORTS]
    if not running:
        names = sorted({_label(s.get("sport")) for s in sessions})
        raise FitSkipped(f"Not a running activity ({', '.join(names)})")

    device = _device(messages)
    records = messages.get("record_mesgs") or []
    laps = messages.get("lap_mesgs") or []
    out: list[ParsedActivity] = []
    for session in running:
        bounds = _session_bounds(session)
        if bounds is None:
            continue
        parsed = _build_activity(session, bounds, records, laps, device)
        if parsed is not None:
            out.append(parsed)
    if not out:
        raise FitParseError("The FIT file does not contain any GPS/sensor records")
    return out
