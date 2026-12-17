import io
import zipfile
from datetime import date
from typing import Any

import pytest

from app.models import PlanStep, PlanStepBlock, PlanWorkout
from app.plans import garmin
from app.plans.rules import (
    MAX_FIT_STEPS,
    MAX_REPS,
    DraftStep,
    DraftStepBlock,
    clean_steps,
)
from tests.utils.fit import decode

DAY = date(2026, 12, 18)


def steps_of(w: PlanWorkout) -> list[dict[str, Any]]:
    messages = decode(garmin.encode_workout(w))
    (file_id,) = messages["file_id_mesgs"]
    assert file_id["type"] == "workout"
    (workout,) = messages["workout_mesgs"]
    assert workout["sport"] == "running"
    steps: list[dict[str, Any]] = messages["workout_step_mesgs"]
    assert workout["num_valid_steps"] == len(steps)
    assert [s["message_index"] for s in steps] == list(range(len(steps)))
    return steps


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("4:50-5:00/km", (1000 / 300, 1000 / 290)),
        ("5:00–4:50 min/km", (1000 / 300, 1000 / 290)),
        ("5:30/km", (1000 / 340, 1000 / 320)),
        ("8:00-8:20/mi", (1609.344 / 500, 1609.344 / 480)),
        ("easy, conversational", None),
        ("0:30/km", None),
        (None, None),
    ],
)
def test_pace_range(text: str | None, expected: tuple[float, float] | None) -> None:
    got = garmin.pace_range(text)
    if expected is None:
        assert got is None
    else:
        assert got == pytest.approx(expected)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("140-150 bpm", (140, 150)),
        ("Z2 130-145 bpm", (130, 145)),
        ("below 145", (140, 150)),
        ("75-80% HRmax", None),
        ("Z2", None),
        (None, None),
    ],
)
def test_hr_range(text: str | None, expected: tuple[int, int] | None) -> None:
    assert garmin.hr_range(text) == expected


def test_structured_intervals_with_repeat() -> None:
    w = PlanWorkout(
        date=DAY,
        type="intervals",
        title="5 x 1 km a ritmo soglia",
        distance_km=10,
        target_pace="4:10-4:20/km",
        steps=[
            PlanStepBlock(
                steps=[PlanStep(kind="warmup", duration_min=15, target_pace="6:00/km")]
            ),
            PlanStepBlock(
                reps=5,
                steps=[
                    PlanStep(kind="run", distance_km=1),
                    PlanStep(kind="recovery", duration_min=2),
                ],
            ),
            PlanStepBlock(steps=[PlanStep(kind="cooldown", duration_min=10)]),
        ],
    )
    warm, rep, rest, repeat, cool = steps_of(w)
    assert warm["intensity"] == "warmup" and warm["duration_time"] == 900
    assert warm["custom_target_speed_low"] == pytest.approx(1000 / 370, abs=1e-3)
    # The run step has no target of its own: it takes the workout's
    assert rep["intensity"] == "active" and rep["duration_distance"] == 1000
    assert rep["target_type"] == "speed"
    assert rep["custom_target_speed_low"] == pytest.approx(1000 / 260, abs=1e-3)
    assert rep["custom_target_speed_high"] == pytest.approx(1000 / 250, abs=1e-3)
    assert rest["intensity"] == "recovery" and rest["target_type"] == "open"
    assert repeat["duration_type"] == "repeat_until_steps_cmplt"
    assert repeat["duration_step"] == 1 and repeat["repeat_steps"] == 5
    assert cool["intensity"] == "cooldown" and cool["duration_time"] == 600


def test_easy_run_without_steps_is_one_distance_step() -> None:
    w = PlanWorkout(
        date=DAY,
        type="easy",
        title="Corsa facile",
        distance_km=8,
        target_pace="5:40-6:00/km",
        target_hr="Z2 130-145 bpm",
    )
    (step,) = steps_of(w)
    assert step["intensity"] == "active" and step["duration_distance"] == 8000
    # Pace wins over heart rate: one target per step
    assert step["target_type"] == "speed"


def test_heart_rate_target_and_time_duration() -> None:
    w = PlanWorkout(
        date=DAY, type="recovery", title="Recovery", duration_min=30, target_hr="135"
    )
    (step,) = steps_of(w)
    assert step["duration_time"] == 1800
    assert step["target_type"] == "heart_rate"
    # Absolute heart rates are stored as bpm + 100
    assert step["custom_target_value_low"] == 230
    assert step["custom_target_value_high"] == 240


def test_quality_session_without_steps_uses_the_lap_button() -> None:
    w = PlanWorkout(
        date=DAY, type="tempo", title="Tempo", distance_km=10, target_pace="4:50/km"
    )
    warm, main, cool = steps_of(w)
    assert [s["duration_type"] for s in (warm, main, cool)] == ["open"] * 3
    assert [s["intensity"] for s in (warm, main, cool)] == [
        "warmup",
        "active",
        "cooldown",
    ]
    assert main["target_type"] == "speed" and warm["target_type"] == "open"


def test_name_and_filename() -> None:
    w = PlanWorkout(
        date=DAY,
        type="long",
        title="Lungo progressivo con finale veloce a ritmo gara",
        distance_km=18,
    )
    (workout,) = decode(garmin.encode_workout(w))["workout_mesgs"]
    assert workout["wkt_name"] == garmin.workout_name(w)
    assert workout["wkt_name"].startswith("18/12 Lungo")
    assert len(workout["wkt_name"]) <= 40
    assert garmin.filename(w) == (
        "2026-12-18-lungo-progressivo-con-finale-veloce-a-ri.fit"
    )
    accents = PlanWorkout(date=DAY, type="easy", title="Défaticamento — finale")
    assert garmin.filename(accents) == "2026-12-18-defaticamento-finale.fit"


def test_zip_holds_one_file_per_workout() -> None:
    workouts = [
        PlanWorkout(date=DAY, type="easy", title="Easy", distance_km=6),
        PlanWorkout(date=date(2026, 12, 20), type="long", title="Long", distance_km=14),
    ]
    with zipfile.ZipFile(io.BytesIO(garmin.encode_zip(workouts))) as archive:
        names = archive.namelist()
        assert names == ["2026-12-18-easy.fit", "2026-12-20-long.fit"]
        decode(archive.read(names[1]))


def test_clean_steps_drops_what_a_watch_cannot_load() -> None:
    blocks = clean_steps(
        [
            DraftStepBlock(
                reps=1,
                steps=[
                    DraftStep(kind="Warm-up", duration_min=15),
                    DraftStep(kind="sprint", distance_km=0.2, duration_min=-3),
                ],
            ),
            DraftStepBlock(reps=0, steps=[]),
            DraftStepBlock(
                reps=99,
                steps=[
                    DraftStep(kind="run", distance_km=500, target_pace=" 4:00/km "),
                    DraftStep(kind="rest", duration_min=1.5),
                ],
            ),
        ]
    )
    assert len(blocks) == 2
    warm, fast = blocks[0].steps
    assert warm.kind == "warmup" and warm.duration_min == 15
    # Unknown kinds run; a negative duration is dropped
    assert fast.kind == "run" and fast.distance_km == 0.2 and fast.duration_min is None
    assert blocks[1].reps == MAX_REPS
    run, rest = blocks[1].steps
    # 500 km is not a step: lap button instead
    assert run.distance_km is None and run.target_pace == "4:00/km"
    assert rest.kind == "recovery" and rest.duration_min == 1.5


def test_clean_steps_caps_the_number_of_watch_steps() -> None:
    block = DraftStepBlock(
        reps=3, steps=[DraftStep(kind="run", distance_km=0.4) for _ in range(6)]
    )
    blocks = clean_steps([block] * 10)
    total = sum(len(b.steps) + (1 if b.reps > 1 else 0) for b in blocks)
    assert 0 < total <= MAX_FIT_STEPS
