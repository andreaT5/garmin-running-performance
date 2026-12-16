"""Garmin Training Center (TCX v2) parser.

* Uses ``defusedxml`` so untrusted uploads cannot trigger entity expansion
  or external entity resolution.
* Matches elements by local name (``{*}``) so it works regardless of the
  namespace prefixes chosen by the exporter (``ns3:TPX``, ``x:TPX``...).
* Garmin stores ``RunCadence`` per leg (rpm); we convert it to steps/min.
"""

import math
from dataclasses import dataclass, field
from datetime import UTC, datetime
from xml.etree.ElementTree import Element

from defusedxml import ElementTree as SafeET


class TcxParseError(ValueError):
    pass


@dataclass
class ParsedLap:
    start_time: datetime
    total_time_s: float
    distance_m: float
    max_speed_mps: float | None
    calories: int | None
    avg_hr: float | None
    max_hr: float | None
    intensity: str | None
    trigger_method: str | None
    first_point: int
    last_point: int  # exclusive


@dataclass
class ParsedActivity:
    sport: str
    external_id: str | None
    start_time: datetime
    device: str | None
    laps: list[ParsedLap]
    time: list[datetime] = field(default_factory=list)
    distance_m: list[float | None] = field(default_factory=list)
    latitude: list[float | None] = field(default_factory=list)
    longitude: list[float | None] = field(default_factory=list)
    altitude_m: list[float | None] = field(default_factory=list)
    heart_rate: list[float | None] = field(default_factory=list)
    speed_mps: list[float | None] = field(default_factory=list)
    cadence_spm: list[float | None] = field(default_factory=list)
    power_w: list[float | None] = field(default_factory=list)

    @property
    def n_points(self) -> int:
        return len(self.time)


def _parse_time(text: str | None) -> datetime | None:
    if not text:
        return None
    try:
        value = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value


def _float(el: Element | None) -> float | None:
    if el is None or el.text is None:
        return None
    try:
        value = float(el.text.strip())
    except ValueError:
        return None
    if math.isnan(value) or math.isinf(value):
        return None
    return value


def _child_float(parent: Element, path: str) -> float | None:
    return _float(parent.find(path))


def _text(parent: Element, path: str) -> str | None:
    el = parent.find(path)
    if el is None or el.text is None:
        return None
    return el.text.strip() or None


def _parse_activity(activity: Element) -> ParsedActivity | None:
    sport = activity.get("Sport") or "Other"
    external_id = _text(activity, "{*}Id")
    device = _text(activity, "{*}Creator/{*}Name")
    is_run = sport.lower() not in {"biking", "cycling"}

    parsed = ParsedActivity(
        sport=sport,
        external_id=external_id,
        start_time=_parse_time(external_id) or datetime.min,
        device=device,
        laps=[],
    )

    for lap_el in activity.findall("{*}Lap"):
        lap_start = _parse_time(lap_el.get("StartTime"))
        first_point = parsed.n_points
        for tp in lap_el.iterfind("{*}Track/{*}Trackpoint"):
            ts = _parse_time(_text(tp, "{*}Time"))
            if ts is None:
                continue
            parsed.time.append(ts)
            parsed.distance_m.append(_child_float(tp, "{*}DistanceMeters"))
            parsed.latitude.append(_child_float(tp, "{*}Position/{*}LatitudeDegrees"))
            parsed.longitude.append(_child_float(tp, "{*}Position/{*}LongitudeDegrees"))
            parsed.altitude_m.append(_child_float(tp, "{*}AltitudeMeters"))
            parsed.heart_rate.append(_child_float(tp, "{*}HeartRateBpm/{*}Value"))

            tpx = tp.find("{*}Extensions/{*}TPX")
            speed = cadence = power = None
            if tpx is not None:
                speed = _child_float(tpx, "{*}Speed")
                run_cadence = _child_float(tpx, "{*}RunCadence")
                if run_cadence is not None:
                    cadence = run_cadence * 2 if is_run else run_cadence
                power = _child_float(tpx, "{*}Watts")
            if cadence is None:
                plain = _child_float(tp, "{*}Cadence")
                if plain is not None:
                    cadence = plain * 2 if is_run else plain
            parsed.speed_mps.append(speed)
            parsed.cadence_spm.append(cadence)
            parsed.power_w.append(power)

        if lap_start is None:
            lap_start = (
                parsed.time[first_point] if parsed.n_points > first_point else None
            )
        if lap_start is None:
            continue
        calories = _child_float(lap_el, "{*}Calories")
        parsed.laps.append(
            ParsedLap(
                start_time=lap_start,
                total_time_s=_child_float(lap_el, "{*}TotalTimeSeconds") or 0.0,
                distance_m=_child_float(lap_el, "{*}DistanceMeters") or 0.0,
                max_speed_mps=_child_float(lap_el, "{*}MaximumSpeed"),
                calories=int(calories) if calories is not None else None,
                avg_hr=_child_float(lap_el, "{*}AverageHeartRateBpm/{*}Value"),
                max_hr=_child_float(lap_el, "{*}MaximumHeartRateBpm/{*}Value"),
                intensity=_text(lap_el, "{*}Intensity"),
                trigger_method=_text(lap_el, "{*}TriggerMethod"),
                first_point=first_point,
                last_point=parsed.n_points,
            )
        )

    if parsed.n_points < 2:
        return None
    if parsed.start_time == datetime.min:
        parsed.start_time = parsed.laps[0].start_time if parsed.laps else parsed.time[0]
    _normalise_order(parsed)
    return parsed


def _normalise_order(parsed: ParsedActivity) -> None:
    """Sort trackpoints by time and drop duplicated timestamps.

    Lap point ranges are remapped onto the cleaned index space.
    """
    order = sorted(range(parsed.n_points), key=lambda i: parsed.time[i])
    keep: list[int] = []
    last: datetime | None = None
    for i in order:
        if last is not None and parsed.time[i] <= last:
            continue
        keep.append(i)
        last = parsed.time[i]
    if keep == list(range(parsed.n_points)):
        return
    new_pos = {old: new for new, old in enumerate(keep)}
    channels = (
        "time",
        "distance_m",
        "latitude",
        "longitude",
        "altitude_m",
        "heart_rate",
        "speed_mps",
        "cadence_spm",
        "power_w",
    )
    for name in channels:
        values = getattr(parsed, name)
        setattr(parsed, name, [values[i] for i in keep])
    for lap in parsed.laps:
        mapped = [
            new_pos[i] for i in range(lap.first_point, lap.last_point) if i in new_pos
        ]
        lap.first_point = min(mapped) if mapped else 0
        lap.last_point = max(mapped) + 1 if mapped else 0


def parse_tcx(data: bytes) -> list[ParsedActivity]:
    """Parse a TCX document. Returns one entry per ``<Activity>`` with data."""
    try:
        root = SafeET.fromstring(data)
    except Exception as exc:  # defusedxml raises several exception types
        raise TcxParseError(f"Invalid TCX/XML document: {exc}") from exc

    if not root.tag.endswith("TrainingCenterDatabase"):
        raise TcxParseError("Not a TCX file (missing TrainingCenterDatabase root)")

    activities = [
        parsed
        for el in root.iterfind("{*}Activities/{*}Activity")
        if (parsed := _parse_activity(el)) is not None
    ]
    if not activities:
        raise TcxParseError("The TCX file does not contain any trackpoints")
    return activities
