"""Plan workouts as Garmin FIT workout files.

Copied to a watch over USB (into GARMIN/NewFiles) a file becomes a structured
workout: the watch guides each step with its duration and its pace or heart
rate range. Quality sessions follow the steps the plan generated; any other
workout, or one without steps, becomes a single step or a lap-button
structure built from its distance, duration and targets.

Step names are left out on purpose: the watch labels each step from its
intensity (warm-up, run, recovery, cool-down) in its own language.
"""

import io
import re
import unicodedata
import zipfile
from datetime import UTC, datetime
from typing import Any

from garmin_fit_sdk import Encoder, Profile

from app.models import PlanStep, PlanStepBlock, PlanWorkout

_MESG = Profile["mesg_num"]
_PACE = re.compile(r"(\d{1,2}):([0-5]\d)")
_NUMBER = re.compile(r"\d{2,3}")
_MILE_M = 1609.344
# A single pace or heart rate becomes a range this wide on each side
_PACE_SLACK_S = 10
_HR_SLACK_BPM = 5
_NAME_MAX = 40
_INTENSITY = {
    "warmup": "warmup",
    "run": "active",
    "recovery": "recovery",
    "cooldown": "cooldown",
}


def pace_range(text: str | None) -> tuple[float, float] | None:
    """(slowest, fastest) speed in m/s from "4:50-5:00/km", "5:30/km", "8:00/mi"."""
    if not text:
        return None
    unit = _MILE_M if re.search(r"/\s*mi", text, re.I) else 1000.0
    paces = [int(m) * 60 + int(s) for m, s in _PACE.findall(text)]
    paces = [p for p in paces if 120 <= p <= 1200][:2]
    if not paces:
        return None
    slow, fast = max(paces), min(paces)
    if slow == fast:
        slow, fast = slow + _PACE_SLACK_S, fast - _PACE_SLACK_S
    return unit / slow, unit / fast


def hr_range(text: str | None) -> tuple[int, int] | None:
    """(low, high) beats per minute from "140-150 bpm" or "145 bpm".

    Percentages and zone names ("75% HRmax", "Z2") are not beats: no target.
    """
    if not text or "%" in text:
        return None
    beats = [int(n) for n in _NUMBER.findall(text) if 60 <= int(n) <= 230][:2]
    if not beats:
        return None
    low, high = min(beats), max(beats)
    if low == high:
        low, high = low - _HR_SLACK_BPM, high + _HR_SLACK_BPM
    return low, high


def _target(pace: str | None, hr: str | None) -> dict[str, Any]:
    speeds = pace_range(pace)
    if speeds:
        return {
            "target_type": "speed",
            "target_value": 0,
            "custom_target_value_low": round(speeds[0] * 1000),
            "custom_target_value_high": round(speeds[1] * 1000),
        }
    beats = hr_range(hr)
    if beats:
        # Heart rates above 100 are absolute: bpm + 100 (below: % of max)
        return {
            "target_type": "heart_rate",
            "target_value": 0,
            "custom_target_value_low": beats[0] + 100,
            "custom_target_value_high": beats[1] + 100,
        }
    return {"target_type": "open"}


def _duration(km: float | None, minutes: float | None) -> dict[str, Any]:
    if km:
        return {"duration_type": "distance", "duration_value": round(km * 100_000)}
    if minutes:
        return {"duration_type": "time", "duration_value": round(minutes * 60_000)}
    return {"duration_type": "open"}


def _structured(w: PlanWorkout) -> list[PlanStepBlock]:
    """The workout's steps, or a structure derived from its plain fields."""
    if w.steps:
        return w.steps
    main = PlanStep(
        kind="run",
        distance_km=w.distance_km,
        duration_min=None if w.distance_km else w.duration_min,
        target_pace=w.target_pace,
        target_hr=w.target_hr,
    )
    if w.type in ("tempo", "intervals"):
        # Without steps the distance includes warm-up and cool-down: every
        # part ends with the lap button and the main set keeps the target
        main = main.model_copy(update={"distance_km": None, "duration_min": None})
        return [
            PlanStepBlock(steps=[PlanStep(kind="warmup")]),
            PlanStepBlock(steps=[main]),
            PlanStepBlock(steps=[PlanStep(kind="cooldown")]),
        ]
    return [PlanStepBlock(steps=[main])]


def fit_steps(w: PlanWorkout) -> list[dict[str, Any]]:
    """The workout_step messages, repeats included, in order."""
    out: list[dict[str, Any]] = []
    for block in _structured(w):
        first = len(out)
        for st in block.steps:
            pace, hr = st.target_pace, st.target_hr
            if st.kind == "run" and not pace and not hr:
                # A run step without its own target takes the workout's
                pace, hr = w.target_pace, w.target_hr
            out.append(
                {
                    "mesg_num": _MESG["WORKOUT_STEP"],
                    "message_index": len(out),
                    "intensity": _INTENSITY[st.kind],
                    **_duration(st.distance_km, st.duration_min),
                    **_target(pace, hr),
                }
            )
        if block.reps > 1:
            out.append(
                {
                    "mesg_num": _MESG["WORKOUT_STEP"],
                    "message_index": len(out),
                    "duration_type": "repeat_until_steps_cmplt",
                    "duration_value": first,
                    "target_value": block.reps,
                }
            )
    return out


def workout_name(w: PlanWorkout) -> str:
    """The name on the watch: the day first, to find today's workout."""
    return f"{w.date:%d/%m} {w.title}"[:_NAME_MAX].strip()


def encode_workout(w: PlanWorkout) -> bytes:
    steps = fit_steps(w)
    encoder = Encoder()
    encoder.write_mesg(
        {
            "mesg_num": _MESG["FILE_ID"],
            "type": "workout",
            "manufacturer": "development",
            "product": 0,
            "serial_number": int(w.date.strftime("%Y%m%d")),
            "time_created": datetime.now(UTC),
        }
    )
    encoder.write_mesg(
        {
            "mesg_num": _MESG["WORKOUT"],
            "sport": "running",
            "sub_sport": "generic",
            "num_valid_steps": len(steps),
            "wkt_name": workout_name(w),
        }
    )
    for step in steps:
        encoder.write_mesg(step)
    return encoder.close()


def filename(w: PlanWorkout) -> str:
    ascii_title = (
        unicodedata.normalize("NFKD", w.title).encode("ascii", "ignore").decode()
    )
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_title.lower()).strip("-")[:40]
    return f"{w.date.isoformat()}-{slug or w.type}.fit"


def encode_zip(workouts: list[PlanWorkout]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for w in workouts:
            archive.writestr(filename(w), encode_workout(w))
    return buffer.getvalue()
