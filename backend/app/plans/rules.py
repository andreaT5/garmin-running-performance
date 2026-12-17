"""Deterministic side of the training planner.

The language model writes the plan; this module decides the guard rails it
has to respect (computed from the athlete's history, body metrics and the
race), checks what comes back, repairs what can be repaired safely, and lays
the result out on real dates.

The rules follow mainstream endurance-coaching practice: progressive weekly
volume with a capped increase, regular cutback weeks, a long run that grows
gradually and stays a sensible share of the week, a taper sized to the race
distance, mostly easy running. Heavier and older athletes get a smaller
weekly increase and more frequent cutback weeks, because impact load and
recovery time grow with body mass and age.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.models import (
    PlanChange,
    PlanStep,
    PlanStepBlock,
    PlanStepKind,
    PlanWeek,
    PlanWorkout,
)

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
DAY_NAMES = (
    "Monday",
    "Tuesday",
    "Wednesday",
    "Thursday",
    "Friday",
    "Saturday",
    "Sunday",
)
MIN_WEEKS = 2
MAX_WEEKS = 32
RACE_DISTANCE_TOLERANCE = 0.1


def monday(d: date) -> date:
    return d - timedelta(days=d.weekday())


def race_category(distance_m: float) -> Literal["5k", "10k", "half", "marathon"]:
    km = distance_m / 1000
    if km <= 7:
        return "5k"
    if km <= 15:
        return "10k"
    if km <= 30:
        return "half"
    return "marathon"


# ---------------------------------------------------------------------------
# Guidance
# ---------------------------------------------------------------------------


@dataclass
class History:
    """Recent training, from complete weeks before the plan starts."""

    weekly_km: list[float]  # oldest first, last 8 complete weeks
    runs_per_week: float
    longest_km: float  # longest run in the last 8 weeks

    @property
    def recent_avg_km(self) -> float:
        last4 = self.weekly_km[-4:]
        return sum(last4) / len(last4) if last4 else 0.0

    @property
    def recent_max_km(self) -> float:
        return max(self.weekly_km, default=0.0)


@dataclass
class Guidance:
    start_date: date
    race_date: date
    race_distance_m: float
    run_days: list[int]
    long_run_day: int | None
    weeks: int
    first_monday: date
    max_increase_pct: int
    cutback_every: int
    taper_weeks: int
    start_week_km: float
    peak_week_km: float
    start_long_km: float
    long_run_cap_km: float
    quality_per_week: int
    easy_speed_mps: float  # used to turn time-only workouts into km
    bmi: float | None = None
    age: int | None = None
    beginner: bool = False
    reasons: list[str] = field(default_factory=list)

    @property
    def days_per_week(self) -> int:
        return len(self.run_days)

    def week_monday(self, index: int) -> date:
        return self.first_monday + timedelta(weeks=index - 1)

    def as_prompt(self) -> dict[str, Any]:
        return {
            "weeks": self.weeks,
            "runs_per_week": self.days_per_week,
            "run_days": [DAY_NAMES[d] for d in sorted(self.run_days)],
            "long_run_day": (
                DAY_NAMES[self.long_run_day] if self.long_run_day is not None else None
            ),
            "max_weekly_volume_increase_pct": self.max_increase_pct,
            "cutback_week_every": self.cutback_every,
            "taper_weeks": self.taper_weeks,
            "first_full_week_km": round(self.start_week_km),
            "peak_week_km_max": round(self.peak_week_km),
            "first_long_run_km": round(self.start_long_km, 1),
            "long_run_max_km": round(self.long_run_cap_km, 1),
            "quality_sessions_per_week": self.quality_per_week,
            "beginner": self.beginner,
            "why": self.reasons,
        }


def _bmi(weight_kg: float | None, height_cm: float | None) -> float | None:
    if not weight_kg or not height_cm:
        return None
    return weight_kg / (height_cm / 100) ** 2


def build_guidance(
    *,
    start: date,
    race_date: date,
    race_distance_m: float,
    run_days: Sequence[int],
    long_run_day: int | None,
    history: History,
    weight_kg: float | None,
    height_cm: float | None,
    birth_year: int | None,
    easy_speed_mps: float | None,
) -> Guidance:
    first_monday = monday(start)
    weeks = (monday(race_date) - first_monday).days // 7 + 1
    days = len(run_days)
    category = race_category(race_distance_m)
    bmi = _bmi(weight_kg, height_cm)
    age = (race_date.year - birth_year) if birth_year else None
    reasons: list[str] = []

    max_increase = 10
    cutback_every = 4
    if bmi is not None and bmi >= 30:
        max_increase, cutback_every = 6, 3
        reasons.append(
            f"BMI {bmi:.1f}: higher impact load per stride, so volume grows by at"
            " most 6% a week with a cutback every third week; favour soft surfaces"
            " and time-based easy runs, and add two short strength sessions a week."
        )
    elif bmi is not None and bmi >= 25:
        max_increase = 8
        reasons.append(
            f"BMI {bmi:.1f}: volume grows by at most 8% a week to limit impact"
            " load; include strength work for hips, calves and core."
        )
    if age is not None and age >= 60:
        max_increase, cutback_every = min(max_increase, 6), 3
        reasons.append(
            f"Age {age}: slower recovery, so smaller increases, a cutback every"
            " third week and at least one rest day between hard sessions."
        )
    elif age is not None and age >= 50:
        max_increase, cutback_every = min(max_increase, 8), 3
        reasons.append(
            f"Age {age}: recovery takes longer, so a cutback every third week."
        )

    beginner = history.recent_avg_km < 10 or history.runs_per_week < 1.5
    if history.recent_avg_km > 0:
        start_km = min(history.recent_avg_km, history.recent_max_km * 1.1)
        start_km = max(start_km, days * 3.0)
    else:
        start_km = days * (3.0 if (bmi or 0) >= 30 else 4.0)
    if beginner:
        reasons.append(
            "Little recent running: start with short easy runs (walk breaks are"
            " fine) and keep fast running to strides until the body adapts."
        )

    taper = {"5k": 1, "10k": 1, "half": 1 if weeks < 10 else 2, "marathon": 2}[category]
    if category == "marathon" and weeks >= 14:
        taper = 3
    taper = max(0, min(taper, weeks - 1))

    build_weeks = max(weeks - taper - 1, 0)
    growth_weeks = build_weeks * (1 - 1 / cutback_every)
    ceiling = start_km * (1 + max_increase / 100) ** growth_weeks
    per_day = {"5k": 9.0, "10k": 11.0, "half": 13.0, "marathon": 16.0}[category]
    useful_peak = per_day * days + (8 if days <= 4 else 0)
    peak_km = max(min(ceiling, useful_peak), start_km)
    if weeks <= 3:
        reasons.append(
            "Little time before the race: keep the current volume, sharpen a"
            " little and arrive rested; there is no time to build fitness."
        )

    long_cap = {"5k": 12.0, "10k": 16.0, "half": 21.0, "marathon": 32.0}[category]
    # Long run stays a sensible share of the week (bigger share at low volume)
    share = 0.45 if peak_km < 30 else 0.40 if peak_km < 60 else 0.36
    if category == "marathon":
        share += 0.07
    long_cap = min(long_cap, max(peak_km * share, 6.0))
    start_long = min(max(history.longest_km, 5.0), long_cap)

    quality = 1 if days <= 3 or beginner else 2

    easy = easy_speed_mps or (2.6 if beginner else 2.9)
    return Guidance(
        start_date=start,
        race_date=race_date,
        race_distance_m=race_distance_m,
        run_days=sorted(run_days),
        long_run_day=long_run_day,
        weeks=weeks,
        first_monday=first_monday,
        max_increase_pct=max_increase,
        cutback_every=cutback_every,
        taper_weeks=taper,
        start_week_km=round(start_km, 1),
        peak_week_km=round(peak_km, 1),
        start_long_km=round(start_long, 1),
        long_run_cap_km=round(long_cap, 1),
        quality_per_week=quality,
        easy_speed_mps=easy,
        bmi=round(bmi, 1) if bmi else None,
        age=age,
        beginner=beginner,
        reasons=reasons,
    )


# ---------------------------------------------------------------------------
# What the model returns
# ---------------------------------------------------------------------------


class _Out(BaseModel):
    model_config = ConfigDict(extra="ignore")


class DraftStep(_Out):
    # Lenient on purpose: a malformed step is dropped, it never fails a plan
    kind: str = "run"
    distance_km: float | None = None
    duration_min: float | None = None
    target_pace: str | None = None
    target_hr: str | None = None


class DraftStepBlock(_Out):
    reps: int = 1
    steps: list[DraftStep] = Field(default_factory=list)


class DraftWorkout(_Out):
    day: Literal["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
    type: Literal["easy", "recovery", "long", "tempo", "intervals", "race"]
    title: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=1500)
    distance_km: float | None = Field(default=None, ge=0, le=120)
    duration_min: float | None = Field(default=None, ge=0, le=600)
    target_pace: str | None = Field(default=None, max_length=60)
    target_hr: str | None = Field(default=None, max_length=60)
    key: bool = False
    steps: list[DraftStepBlock] = Field(default_factory=list)


class DraftWeek(_Out):
    week: int = Field(ge=1, le=MAX_WEEKS + 1)
    phase: Literal["base", "build", "peak", "taper", "race", "recovery"]
    focus: str = Field(default="", max_length=300)
    workouts: list[DraftWorkout] = Field(default_factory=list, max_length=7)


class PlanDraft(_Out):
    title: str = Field(min_length=1, max_length=200)
    summary: str = Field(max_length=6000)
    weeks: list[DraftWeek]


class ReviewDraft(_Out):
    assessment: str = Field(max_length=6000)
    changes: list[str] = Field(default_factory=list, max_length=20)
    weeks: list[DraftWeek]


def _nullable(kind: str) -> dict[str, Any]:
    return {"type": [kind, "null"]}


STEP_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "kind": {"type": "string", "enum": ["warmup", "run", "recovery", "cooldown"]},
        "distance_km": _nullable("number"),
        "duration_min": _nullable("number"),
        "target_pace": _nullable("string"),
        "target_hr": _nullable("string"),
    },
    "required": ["kind", "distance_km", "duration_min", "target_pace", "target_hr"],
    "additionalProperties": False,
}
STEP_BLOCK_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "reps": {"type": "integer"},
        "steps": {"type": "array", "items": STEP_SCHEMA},
    },
    "required": ["reps", "steps"],
    "additionalProperties": False,
}
WORKOUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "day": {"type": "string", "enum": list(DAYS)},
        "type": {
            "type": "string",
            "enum": ["easy", "recovery", "long", "tempo", "intervals", "race"],
        },
        "title": {"type": "string"},
        "description": {"type": "string"},
        "distance_km": _nullable("number"),
        "duration_min": _nullable("number"),
        "target_pace": _nullable("string"),
        "target_hr": _nullable("string"),
        "key": {"type": "boolean"},
        "steps": {"type": "array", "items": STEP_BLOCK_SCHEMA},
    },
    "required": [
        "day",
        "type",
        "title",
        "description",
        "distance_km",
        "duration_min",
        "target_pace",
        "target_hr",
        "key",
        "steps",
    ],
    "additionalProperties": False,
}
WEEK_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "week": {"type": "integer"},
        "phase": {
            "type": "string",
            "enum": ["base", "build", "peak", "taper", "race", "recovery"],
        },
        "focus": {"type": "string"},
        "workouts": {"type": "array", "items": WORKOUT_SCHEMA},
    },
    "required": ["week", "phase", "focus", "workouts"],
    "additionalProperties": False,
}
PLAN_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "summary": {"type": "string"},
        "weeks": {"type": "array", "items": WEEK_SCHEMA},
    },
    "required": ["title", "summary", "weeks"],
    "additionalProperties": False,
}
REVIEW_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "assessment": {"type": "string"},
        "changes": {"type": "array", "items": {"type": "string"}},
        "weeks": {"type": "array", "items": WEEK_SCHEMA},
    },
    "required": ["assessment", "changes", "weeks"],
    "additionalProperties": False,
}


# ---------------------------------------------------------------------------
# Checking and laying out
# ---------------------------------------------------------------------------


# Limits that keep an exported workout loadable on a Garmin watch
MAX_BLOCKS = 10
MAX_STEPS_PER_BLOCK = 6
MAX_REPS = 30
MAX_FIT_STEPS = 40
_STEP_KINDS: dict[str, PlanStepKind] = {
    "warmup": "warmup",
    "warm-up": "warmup",
    "warm_up": "warmup",
    "cooldown": "cooldown",
    "cool-down": "cooldown",
    "cool_down": "cooldown",
    "recovery": "recovery",
    "rest": "recovery",
    "jog": "recovery",
}


def _text(value: str | None) -> str | None:
    value = (value or "").strip()
    return value[:60] or None


def clean_steps(blocks: list[DraftStepBlock]) -> list[PlanStepBlock]:
    """The model's workout structure, without what a watch cannot load.

    Invalid values are dropped rather than reported: the structure only
    feeds the Garmin export, which falls back to a simple workout.
    """
    out: list[PlanStepBlock] = []
    fit_steps = 0
    for block in blocks[:MAX_BLOCKS]:
        steps: list[PlanStep] = []
        for st in block.steps[:MAX_STEPS_PER_BLOCK]:
            km = (
                st.distance_km
                if st.distance_km and 0.05 <= st.distance_km <= 60
                else None
            )
            mins = (
                st.duration_min
                if st.duration_min and 0.1 <= st.duration_min <= 300
                else None
            )
            steps.append(
                PlanStep(
                    kind=_STEP_KINDS.get(st.kind.strip().lower(), "run"),
                    distance_km=round(km, 3) if km else None,
                    duration_min=round(mins, 2) if mins else None,
                    target_pace=_text(st.target_pace),
                    target_hr=_text(st.target_hr),
                )
            )
        if not steps:
            continue
        reps = min(max(block.reps, 1), MAX_REPS)
        fit_steps += len(steps) + (1 if reps > 1 else 0)
        if fit_steps > MAX_FIT_STEPS:
            break
        out.append(PlanStepBlock(reps=reps, steps=steps))
    return out


def workout_km(w: PlanWorkout | DraftWorkout, easy_speed_mps: float) -> float:
    if w.distance_km:
        return w.distance_km
    if w.duration_min:
        return w.duration_min * 60 * easy_speed_mps / 1000
    return 0.0


@dataclass
class Check:
    weeks: list[PlanWeek]
    issues: list[str]  # worth asking the model to fix
    warnings: list[str]  # left in place after the last attempt


def check_weeks(
    drafts: Sequence[DraftWeek],
    g: Guidance,
    *,
    first_week: int = 1,
    previous_km: Sequence[float] = (),
    frozen_before: date | None = None,
) -> Check:
    """Lay ``drafts`` (weeks ``first_week``..``g.weeks``) on dates and check them.

    For a weekly review, ``previous_km`` are the volumes of the weeks before
    ``first_week`` (for the progression check) and days before
    ``frozen_before`` are kept from the current plan, so the model's workouts
    on those days are ignored. Impossible items are dropped; everything
    questionable is reported in ``issues``.
    """
    issues: list[str] = []
    expected = list(range(first_week, g.weeks + 1))
    by_index: dict[int, DraftWeek] = {}
    for d in drafts:
        if d.week in by_index:
            issues.append(f"Week {d.week} appears twice: give each week once.")
        elif d.week not in expected:
            issues.append(
                f"There is no week {d.week}: weeks go from {first_week} to {g.weeks}."
            )
        else:
            by_index[d.week] = d
    missing = [i for i in expected if i not in by_index]
    if missing:
        issues.append(f"Weeks missing: {', '.join(map(str, missing))}.")

    run_days = set(g.run_days)
    race_day = g.race_date
    weeks: list[PlanWeek] = []
    for index in expected:
        draft = by_index.get(index)
        start = g.week_monday(index)
        if draft is None:
            weeks.append(
                PlanWeek(index=index, start_date=start, phase="base", focus="")
            )
            continue
        seen: dict[date, PlanWorkout] = {}
        for w in draft.workouts:
            day = start + timedelta(days=DAYS.index(w.day))
            label = f"Week {index} {DAY_NAMES[day.weekday()]}"
            if frozen_before is not None and day < frozen_before:
                continue
            if day < g.start_date:
                issues.append(
                    f"{label} ({day}) is before the plan starts on {g.start_date}:"
                    " leave days before the start empty."
                )
                continue
            if day > race_day:
                issues.append(f"{label} ({day}) is after the race: remove it.")
                continue
            if day in seen:
                issues.append(f"{label} has two workouts: one per day at most.")
                continue
            if w.type == "race" and day != race_day:
                issues.append(
                    f"{label} is a race but the race is on {race_day}: use a"
                    " tempo or intervals workout instead."
                )
            if w.type != "race" and day.weekday() not in run_days:
                issues.append(
                    f"{label} is not one of the athlete's running days"
                    f" ({', '.join(DAY_NAMES[d] for d in sorted(run_days))})."
                )
            if not w.distance_km and not w.duration_min:
                issues.append(f"{label} needs a distance or a duration.")
            seen[day] = PlanWorkout(
                date=day,
                type=w.type,
                title=w.title.strip(),
                description=w.description.strip(),
                distance_km=round(w.distance_km, 1) if w.distance_km else None,
                duration_min=round(w.duration_min) if w.duration_min else None,
                target_pace=w.target_pace,
                target_hr=w.target_hr,
                key=w.key,
                steps=clean_steps(w.steps),
            )
        workouts = [seen[d] for d in sorted(seen)]
        runs = [w for w in workouts if w.type != "race"]
        if len(runs) > g.days_per_week:
            issues.append(
                f"Week {index} has {len(runs)} runs; the athlete runs"
                f" {g.days_per_week} days a week."
            )
        planned = round(sum(workout_km(w, g.easy_speed_mps) for w in workouts), 1)
        weeks.append(
            PlanWeek(
                index=index,
                start_date=start,
                phase=draft.phase,
                focus=draft.focus.strip(),
                planned_km=planned,
                workouts=workouts,
            )
        )

    issues += _check_race(weeks, g)
    issues += _check_load(weeks, g, list(previous_km))
    return Check(weeks=weeks, issues=issues, warnings=[])


def _check_race(weeks: list[PlanWeek], g: Guidance) -> list[str]:
    race_week = next((w for w in weeks if w.start_date == monday(g.race_date)), None)
    if race_week is None:
        return []
    race = next((w for w in race_week.workouts if w.date == g.race_date), None)
    km = g.race_distance_m / 1000
    if race is None or race.type != "race":
        return [f"The race ({km:g} km on {g.race_date}) must be the last workout."]
    if race.distance_km and abs(race.distance_km - km) > km * RACE_DISTANCE_TOLERANCE:
        return [f"The race workout must be {km:g} km, not {race.distance_km:g} km."]
    return []


def _check_load(weeks: list[PlanWeek], g: Guidance, previous: list[float]) -> list[str]:
    issues: list[str] = []
    history = list(previous)
    cap = 1 + g.max_increase_pct / 100
    race_monday = monday(g.race_date)
    for week in weeks:
        km = week.planned_km
        if week.start_date == race_monday:
            km -= g.race_distance_m / 1000  # the race itself is not training load
        full_week = week.start_date >= g.start_date
        if full_week and history:
            base = max(history[-2:])  # after a cutback week, the week before it
            allowed = max(base * cap, base + 2.0)
            if km > allowed + 0.5:
                issues.append(
                    f"Week {week.index} has {km:.0f} km after {base:.0f} km: more than"
                    f" +{g.max_increase_pct}% (at most {allowed:.0f} km)."
                )
        elif full_week and km > max(g.start_week_km * 1.15, g.start_week_km + 3):
            issues.append(
                f"Week {week.index} has {km:.0f} km; the athlete currently runs"
                f" about {g.start_week_km:.0f} km a week, so start there."
            )
        if km > g.peak_week_km * 1.1 + 1:
            issues.append(
                f"Week {week.index} has {km:.0f} km; keep every week at or below"
                f" {g.peak_week_km:.0f} km."
            )
        for w in week.workouts:
            if w.type == "long" and (w.distance_km or 0) > g.long_run_cap_km * 1.05:
                issues.append(
                    f"Week {week.index} long run is {w.distance_km:g} km; the cap is"
                    f" {g.long_run_cap_km:g} km."
                )
        if full_week:
            history.append(km)
    return issues


def finalize(check: Check) -> list[PlanWeek]:
    """Last resort after the model's attempts: keep the plan, list what's off."""
    check.warnings = list(dict.fromkeys(check.issues))
    return check.weeks


def merge_from(
    old: Sequence[PlanWeek],
    new: Sequence[PlanWeek],
    from_date: date,
    easy_speed_mps: float,
) -> list[PlanWeek]:
    """Keep ``old`` before ``from_date`` and take ``new`` from that date on."""
    new_by_index = {w.index: w for w in new}
    merged: list[PlanWeek] = []
    for week in old:
        replacement = new_by_index.get(week.index)
        if replacement is None:
            merged.append(week)
            continue
        kept = [w for w in week.workouts if w.date < from_date]
        taken = [w for w in replacement.workouts if w.date >= from_date]
        workouts = sorted(kept + taken, key=lambda w: w.date)
        merged.append(
            PlanWeek(
                index=week.index,
                start_date=week.start_date,
                phase=replacement.phase,
                focus=replacement.focus or week.focus,
                planned_km=round(
                    sum(workout_km(w, easy_speed_mps) for w in workouts), 1
                ),
                workouts=workouts,
            )
        )
    return merged


def diff_weeks(
    old: Sequence[PlanWeek], new: Sequence[PlanWeek], from_date: date
) -> list[PlanChange]:
    def by_date(weeks: Sequence[PlanWeek]) -> dict[date, PlanWorkout]:
        return {
            w.date: w for week in weeks for w in week.workouts if w.date >= from_date
        }

    before, after = by_date(old), by_date(new)
    changes: list[PlanChange] = []
    for day in sorted(set(before) | set(after)):
        a, b = before.get(day), after.get(day)
        if a is None:
            changes.append(PlanChange(date=day, kind="added", after=b))
        elif b is None:
            changes.append(PlanChange(date=day, kind="removed", before=a))
        elif _signature(a) != _signature(b):
            changes.append(PlanChange(date=day, kind="changed", before=a, after=b))
    return changes


def _signature(w: PlanWorkout) -> tuple[Any, ...]:
    return (
        w.type,
        w.title,
        w.distance_km,
        w.duration_min,
        w.target_pace,
        w.target_hr,
        w.description,
    )


def weeks_from_json(raw: Sequence[dict[str, Any]]) -> list[PlanWeek]:
    return [PlanWeek.model_validate(w) for w in raw]


def weeks_to_json(weeks: Sequence[PlanWeek]) -> list[dict[str, Any]]:
    return [w.model_dump(mode="json") for w in weeks]
