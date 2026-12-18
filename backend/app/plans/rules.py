"""Deterministic side of the training planner.

The language model writes the plan; this module decides the guard rails it
has to respect (computed from the athlete's history, body metrics and the
race), checks what comes back, repairs what can be repaired safely, and lays
the result out on real dates.

The code, not the model, decides the shape of the plan: every week gets a
phase, a volume target and a long-run distance (``WeekTarget``), and the
model fills the weeks with workouts. The shape follows endurance-coaching
practice and the evidence:

- The long run grows towards a distance that prepares for the race (about
  18 km for a half marathon) and no single run is more than 10% longer than
  the longest run of the previous 30 days: in Garmin-RUNSAFE (5,205 runners,
  Frandsen et al., BJSM 2025) larger single-session spikes raised the
  overuse-injury rate, while week-to-week volume changes did not.
- Weekly volume grows by a capped percentage with regular cutback weeks, up
  to a peak that fits the number of running days.
- A taper of 10-14 days for a half marathon (one lighter week and the race
  week), longer for a marathon, then a single race week.

Heavier and older athletes get smaller increases and more frequent cutback
weeks, because impact load and recovery time grow with body mass and age.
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

Category = Literal["5k", "10k", "half", "marathon"]
Phase = Literal["base", "build", "peak", "taper", "race", "recovery"]
Ambition = Literal["steady", "balanced", "ambitious"]

# Single-session rule (Garmin-RUNSAFE): no run more than 10% longer than the
# longest run of the previous 30 days. Runs up to MIN_SESSION_KM are always
# fine: at that distance 10% is less than the noise of a route.
SESSION_SPIKE = 0.10
SESSION_WINDOW_DAYS = 30
MIN_SESSION_KM = 5.0
# Long run the plan builds towards, by the athlete's ambition (a beginner
# aims a little lower whatever the ambition), and the most it goes to for
# athletes who already run longer.
PEAK_LONG_KM: dict[Ambition, dict[Category, float]] = {
    "steady": {"5k": 10.0, "10k": 14.0, "half": 18.0, "marathon": 30.0},
    "balanced": {"5k": 11.0, "10k": 15.0, "half": 19.0, "marathon": 32.0},
    "ambitious": {"5k": 12.0, "10k": 16.0, "half": 21.0, "marathon": 34.0},
}
BEGINNER_PEAK_LONG_KM: dict[Category, float] = {
    "5k": 8.0,
    "10k": 12.0,
    "half": 16.0,
    "marathon": 30.0,
}
MAX_LONG_KM: dict[Category, float] = {
    "5k": 14.0,
    "10k": 18.0,
    "half": 22.0,
    "marathon": 35.0,
}
# The other runs of a peak week, on average (easy runs and quality sessions)
OTHER_RUN_KM: dict[Category, float] = {
    "5k": 6.0,
    "10k": 8.0,
    "half": 9.0,
    "marathon": 12.0,
}
OTHER_RUN_SCALE: dict[Ambition, float] = {
    "steady": 0.85,
    "balanced": 1.0,
    "ambitious": 1.2,
}
# Share of the weeks before the peak over which long run and volume rise:
# all of them (steady), or faster, then held at the peak.
RAMP: dict[Ambition, float] = {"steady": 1.0, "balanced": 0.7, "ambitious": 0.45}
EASY_MIN_KM = 4.0  # the shortest run worth planning
# In build and peak weeks (not for beginners): easy runs of at least 5 km and
# quality sessions of about 6 km or more, so the volume is spread out
BUILD_EASY_MIN_KM = 5.0
BUILD_OTHER_MIN_KM = 5.5
QUALITY_TYPES = ("tempo", "intervals")
CUTBACK = 0.75  # a cutback week: volume and long run at 75%
# Taper weeks before the race week, as shares of the peak week and long run
TAPER_VOLUME = {1: (0.7,), 2: (0.75, 0.6)}
TAPER_LONG = {1: (0.65,), 2: (0.75, 0.55)}
RACE_WEEK_SHARE = {"5k": 0.5, "10k": 0.45, "half": 0.35, "marathon": 0.3}
RACE_WEEK_RUN_KM = 6.0  # longest sensible run in the race week
# How far a week may stray from its targets before the model is asked to fix it
VOLUME_TOLERANCE = 0.1
LONG_TOLERANCE_KM = 1.0


def monday(d: date) -> date:
    return d - timedelta(days=d.weekday())


def race_category(distance_m: float) -> Category:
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
    longest_km: float  # longest run in the 30 days before the plan starts
    # (day, km) of the runs in those 30 days, for the single-session rule
    recent_runs: list[tuple[date, float]] = field(default_factory=list)

    @property
    def recent_avg_km(self) -> float:
        last4 = self.weekly_km[-4:]
        return sum(last4) / len(last4) if last4 else 0.0

    @property
    def recent_max_km(self) -> float:
        return max(self.weekly_km, default=0.0)


def weakest_runs(
    *athletes: Sequence[tuple[date, float]],
) -> list[tuple[date, float]]:
    """One run list for several athletes training together.

    The single-session rule compares a run with the longest run of the 30
    days before it. On every possible window this list's longest run is
    the smallest of the athletes' longest runs, so a plan that respects it
    respects the rule for each of them (for runs after all of these).
    """
    if len(athletes) == 1:
        return sorted(athletes[0])
    lists = [sorted(a) for a in athletes]

    def longest_from(runs: list[tuple[date, float]], day: date) -> float:
        return max((km for d, km in runs if d >= day), default=0.0)

    days = sorted({d for runs in lists for d, _ in runs})
    out = [(d, min(longest_from(runs, d) for runs in lists)) for d in days]
    return [(d, km) for d, km in out if km > 0]


def weakest_history(histories: Sequence[History]) -> History:
    """The training of several athletes, at its lowest in each respect."""
    if len(histories) == 1:
        return histories[0]
    n = min(len(h.weekly_km) for h in histories)
    weekly = [
        min(h.weekly_km[len(h.weekly_km) - n + i] for h in histories) for i in range(n)
    ]
    return History(
        weekly_km=weekly,
        runs_per_week=min(h.runs_per_week for h in histories),
        longest_km=min(h.longest_km for h in histories),
        recent_runs=weakest_runs(*(h.recent_runs for h in histories)),
    )


@dataclass
class WeekTarget:
    """What one week of the plan has to deliver."""

    index: int
    phase: Phase
    km: float  # running volume, the race itself excluded
    long_km: float | None  # None: no long run this week
    cutback: bool = False

    @property
    def hard(self) -> bool:
        """A build or peak week (not a cutback): quality sessions expected."""
        return self.phase in ("build", "peak") and not self.cutback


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
    ambition: Ambition = "balanced"
    established: bool = False  # running every week lately: no base phase needed
    targets: list[WeekTarget] = field(default_factory=list)
    recent_runs: list[tuple[date, float]] = field(default_factory=list)
    longest_recent_km: float = 0.0

    @property
    def days_per_week(self) -> int:
        return len(self.run_days)

    def week_monday(self, index: int) -> date:
        return self.first_monday + timedelta(weeks=index - 1)

    def target(self, index: int) -> WeekTarget | None:
        return next((t for t in self.targets if t.index == index), None)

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
            "taper_weeks_before_race_week": self.taper_weeks,
            "longest_run_last_30_days_km": round(self.longest_recent_km, 1),
            "peak_week_km": round(self.peak_week_km),
            "peak_long_run_km": round(self.long_run_cap_km, 1),
            "quality_sessions_per_week": self.quality_per_week,
            "ambition": self.ambition,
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
    ambition: Ambition = "balanced",
    shared: bool = False,
) -> Guidance:
    """The plan's skeleton. ``shared``: the inputs are the weakest of two
    athletes (see app.plans.pair), so the reasons name no one's numbers."""
    first_monday = monday(start)
    weeks = (monday(race_date) - first_monday).days // 7 + 1
    days = len(run_days)
    category = race_category(race_distance_m)
    bmi = _bmi(weight_kg, height_cm)
    age = (race_date.year - birth_year) if birth_year else None
    reasons: list[str] = []

    max_increase = 10
    cutback_every = 4
    bmi_label = "One partner's BMI is 30 or more" if shared else f"BMI {bmi or 0:.1f}"
    if bmi is not None and bmi >= 30:
        max_increase, cutback_every = 6, 3
        reasons.append(
            f"{bmi_label}: higher impact load per stride, so volume grows by at"
            " most 6% a week with a cutback every third week; favour soft surfaces"
            " and time-based easy runs, and add two short strength sessions a week."
        )
    elif bmi is not None and bmi >= 25:
        max_increase = 8
        if shared:
            bmi_label = "One partner's BMI is 25 or more"
        reasons.append(
            f"{bmi_label}: volume grows by at most 8% a week to limit impact"
            " load; include strength work for hips, calves and core."
        )
    age_label = "One partner is 60 or older" if shared else f"Age {age}"
    if age is not None and age >= 60:
        max_increase, cutback_every = min(max_increase, 6), 3
        reasons.append(
            f"{age_label}: slower recovery, so smaller increases, a cutback every"
            " third week and at least one rest day between hard sessions."
        )
    elif age is not None and age >= 50:
        max_increase, cutback_every = min(max_increase, 8), 3
        age_label = "One partner is 50 or older" if shared else f"Age {age}"
        reasons.append(
            f"{age_label}: recovery takes longer, so a cutback every third week."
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
    recent = history.weekly_km[-4:]
    established = not beginner and len(recent) == 4 and min(recent) > 0
    base_share = 0.4 if beginner else 0.3
    if established:
        base_share = 0.25 if ambition == "steady" else 0.0
        if not base_share:
            reasons.append(
                "Already training every week: no base phase, quality sessions"
                " start in the first week."
            )

    taper = {"5k": 0, "10k": 1, "half": 1, "marathon": 2 if weeks >= 14 else 1}[
        category
    ]
    taper = max(0, min(taper, weeks - 2))
    if weeks <= 3:
        reasons.append(
            "Little time before the race: keep the current volume, sharpen a"
            " little and arrive rested; there is no time to build fitness."
        )

    peak_long = (
        BEGINNER_PEAK_LONG_KM[category]
        if beginner
        else PEAK_LONG_KM[ambition][category]
    )
    peak_long = min(max(peak_long, history.longest_km), MAX_LONG_KM[category])
    other_km = OTHER_RUN_KM[category] * OTHER_RUN_SCALE[ambition]
    useful_peak = peak_long + (days - 1) * other_km
    if ambition == "ambitious":
        reasons.append(
            "Ambitious plan (the athlete's choice): the long run grows as fast as"
            f" the 10% rule allows, up to {peak_long:g} km, then holds; weeks are"
            " bigger and the quality sessions demanding."
        )
    elif ambition == "steady":
        reasons.append(
            "Steady plan (the athlete's choice): gentle, even progression over the"
            " whole plan."
        )
    if days < 3 and category in ("half", "marathon"):
        reasons.append(
            f"{days} running day(s) a week is little for a"
            f" {'half marathon' if category == 'half' else 'marathon'}: the"
            " long run carries the preparation and the other run is the quality"
            " session. A third easy run makes the race much more comfortable."
        )

    targets = _targets(
        start=start,
        race_date=race_date,
        weeks=weeks,
        taper=taper,
        category=category,
        run_days=sorted(run_days),
        long_run_day=long_run_day,
        start_km=start_km,
        useful_peak=useful_peak,
        longest_km=history.longest_km,
        peak_long=peak_long,
        increase=max_increase / 100,
        cutback_every=cutback_every,
        grow=weeks > 3,
        ramp=RAMP[ambition],
        base_share=base_share,
        other_min=EASY_MIN_KM if beginner else BUILD_OTHER_MIN_KM,
    )
    build = [t for t in targets if t.phase not in ("taper", "race")]
    peak_km = max((t.km for t in build), default=start_km)
    longs = [t.long_km for t in targets if t.long_km]
    if beginner or days <= 2:
        quality = 1
    elif days == 3:
        # Three days: quality, easy, long; ambitious: two quality sessions
        # and the long run (as in the FIRST three-run programme)
        quality = 2 if ambition == "ambitious" else 1
    else:
        quality = 2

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
        start_long_km=longs[0] if longs else 0.0,
        long_run_cap_km=max(longs, default=0.0),
        quality_per_week=quality,
        easy_speed_mps=easy,
        bmi=round(bmi, 1) if bmi else None,
        age=age,
        beginner=beginner,
        reasons=reasons,
        ambition=ambition,
        established=established,
        targets=targets,
        recent_runs=list(history.recent_runs)
        or (
            [(start - timedelta(days=1), history.longest_km)]
            if history.longest_km
            else []
        ),
        longest_recent_km=history.longest_km,
    )


def _floor_half(km: float) -> float:
    """Round down to 0.5 km: rounding must never break the 10% rule."""
    return int(km * 2 + 1e-9) / 2


def _phase_of(position: int, total: int, base_share: float) -> Phase:
    """Base, build and peak over the weeks before the taper (peak: last 20%)."""
    if total <= 2:
        return "build"
    share = position / total
    return "base" if share <= base_share else "build" if share <= 0.8 else "peak"


def _targets(
    *,
    start: date,
    race_date: date,
    weeks: int,
    taper: int,
    category: Category,
    run_days: list[int],
    long_run_day: int | None,
    start_km: float,
    useful_peak: float,
    longest_km: float,
    peak_long: float,
    increase: float,
    cutback_every: int,
    grow: bool,
    ramp: float = 1.0,
    base_share: float = 0.4,
    other_min: float = EASY_MIN_KM,
) -> list[WeekTarget]:
    """Phase, volume and long run of every week: the plan's skeleton.

    The long run and the volume rise evenly from where the athlete is to the
    peak over ``ramp`` of the weeks before the peak week (two weeks before the
    taper), then hold. The long run starts at the
    athlete's longest recent run and never grows by more than ``increase``
    (at most 10%) on the longest of the previous four weeks, so it always
    respects the single-session rule; volume grows by at most ``increase``
    a week and is at least the long run plus short easy runs on the other
    days. Every ``cutback_every``-th week is a cutback week, then come the
    taper and the race week.
    """
    first_monday = monday(start)
    build_weeks = weeks - taper - 1
    days = len(run_days)
    if long_run_day not in run_days:
        long_run_day = None
    # The long run follows the single-session rule (10%); the weekly-volume
    # limit for BMI or age applies to it only in a steady plan, or for the
    # athletes with the smallest allowed increase (BMI 30+, age 60+)
    long_increase = (
        SESSION_SPIKE if ramp < 1 and increase > 0.06 else min(increase, SESSION_SPIKE)
    )
    targets: list[WeekTarget] = []

    def available(index: int) -> list[int]:
        week_start = first_monday + timedelta(weeks=index - 1)
        return [d for d in run_days if week_start + timedelta(days=d) >= start]

    cutbacks = {
        i
        for i in range(1, build_weeks)
        if grow and i % cutback_every == 0  # the last build week: the taper follows
    }
    first_full = 1 if len(available(1)) == days else 2
    peak_week = build_weeks - 2 if build_weeks > 4 else build_weeks

    def steps(index: int) -> int:
        return sum(1 for i in range(first_full + 1, index + 1) if i not in cutbacks)

    total = max(round(steps(peak_week) * ramp), 1)
    first_long = min(
        max(_floor_half(longest_km), min(MIN_SESSION_KM, peak_long)), peak_long
    )
    longs: list[float] = []  # long runs planned so far
    level: float | None = None  # volume of the last full, normal week
    for index in range(1, build_weeks + 1):
        days_left = available(index)
        partial = len(days_left) < days
        has_long = bool(days_left) and (
            long_run_day is None or long_run_day in days_left
        )
        cutback = index in cutbacks
        progress = min(steps(index) / total, 1.0) if grow else 0.0
        # The longest run of the previous four weeks (the 30-day window)
        recent = max([*longs[-4:], *([first_long] if len(longs) < 4 else [])])
        if not longs:
            long_km = first_long
        elif cutback:
            long_km = _floor_half(recent * CUTBACK)
        else:
            ideal = first_long + max(peak_long - first_long, 0) * progress
            allowed = _floor_half(max(recent * (1 + long_increase), MIN_SESSION_KM))
            long_km = max(min(round(ideal * 2) / 2, allowed), longs[-1])
        ideal_volume = start_km + max(useful_peak - start_km, 0) * progress
        if level is None:
            volume = start_km
        elif cutback:
            volume = level * CUTBACK
        else:
            volume = max(min(ideal_volume, level * (1 + increase)), level)
        phase: Phase = (
            "recovery" if cutback else _phase_of(index, build_weeks, base_share)
        )
        others = max(len(days_left) - (1 if has_long else 0), 0)
        shortest = other_min if phase in ("build", "peak") else EASY_MIN_KM
        week_km = volume * len(days_left) / days if partial else volume
        week_km = max(week_km, (long_km if has_long else 0) + others * shortest)
        if not cutback and not partial:
            level = week_km
        if has_long:
            longs.append(long_km)
        targets.append(
            WeekTarget(
                index=index,
                phase=phase,
                km=round(week_km),
                long_km=long_km if has_long else None,
                cutback=cutback,
            )
        )

    peak_km = max((t.km for t in targets), default=start_km)
    top_long = max(longs, default=first_long)
    for k in range(taper):
        long_k = _floor_half(top_long * TAPER_LONG[taper][k])
        km = max(peak_km * TAPER_VOLUME[taper][k], long_k + (days - 1) * EASY_MIN_KM)
        targets.append(
            WeekTarget(
                index=build_weeks + k + 1,
                phase="taper",
                km=round(km),
                long_km=long_k,
            )
        )

    before_race = [d for d in run_days if d < race_date.weekday()]
    race_week_km = min(
        peak_km * RACE_WEEK_SHARE[category], len(before_race) * RACE_WEEK_RUN_KM
    )
    targets.append(
        WeekTarget(index=weeks, phase="race", km=round(race_week_km), long_km=None)
    )
    return targets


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
    done_runs: Sequence[tuple[date, float]] | None = None,
) -> Check:
    """Lay ``drafts`` (weeks ``first_week``..``g.weeks``) on dates and check them.

    A new plan has to meet each week's targets. For a weekly review the
    targets are a ceiling (after missed sessions the plan resumes lower),
    ``previous_km`` are the volumes of the weeks before ``first_week`` (for
    the progression check), ``done_runs`` the runs before ``frozen_before``
    (for the single-session rule) and days before ``frozen_before`` are kept
    from the current plan, so the model's workouts on those days are
    ignored. Phases always come from the targets. Impossible items are
    dropped; everything questionable is reported in ``issues``.
    """
    review = frozen_before is not None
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
        target = g.target(index)
        phase: Phase = target.phase if target else "base"
        if draft is None:
            weeks.append(PlanWeek(index=index, start_date=start, phase=phase, focus=""))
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
                phase=target.phase if target else draft.phase,
                focus=draft.focus.strip(),
                planned_km=planned,
                workouts=workouts,
            )
        )

    issues += _check_race(weeks, g)
    issues += _check_targets(weeks, g, minimums=not review)
    issues += _check_mix(weeks, g, minimums=not review)
    if frozen_before is not None:
        issues += _check_progression(
            weeks, g, list(previous_km), first_week, frozen_before
        )
    issues += _check_sessions(
        weeks, g, g.recent_runs if done_runs is None else done_runs
    )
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


def _training_km(week: PlanWeek, g: Guidance) -> float:
    """The week's planned volume, the race itself excluded."""
    km = week.planned_km
    if week.start_date == monday(g.race_date):
        km -= g.race_distance_m / 1000
    return round(km, 1)


def _check_targets(weeks: list[PlanWeek], g: Guidance, *, minimums: bool) -> list[str]:
    """Each week's volume and long run against the skeleton."""
    issues: list[str] = []
    for week in weeks:
        t = g.target(week.index)
        if t is None:
            continue
        km = _training_km(week, g)
        most = t.km * (1 + VOLUME_TOLERANCE) + 1
        least = t.km * (1 - VOLUME_TOLERANCE) - 1
        if km > most:
            issues.append(
                f"Week {week.index} has {km:g} km; its target is {t.km:g} km"
                f" (at most {most:.0f})."
            )
        elif minimums and km < least:
            issues.append(
                f"Week {week.index} has {km:g} km; its target is {t.km:g} km"
                f" (at least {max(least, 0):.0f}): add easy running."
            )
        longs = [w for w in week.workouts if w.type == "long"]
        longest = max((w.distance_km or 0 for w in longs), default=0.0)
        if t.long_km is None:
            continue
        if longest > t.long_km + LONG_TOLERANCE_KM / 2:
            issues.append(
                f"Week {week.index} long run is {longest:g} km; this week's long"
                f" run is {t.long_km:g} km."
            )
        elif minimums and not longs:
            issues.append(
                f"Week {week.index} needs a long run (type long) of {t.long_km:g} km."
            )
        elif minimums and longest < t.long_km - LONG_TOLERANCE_KM:
            issues.append(
                f"Week {week.index} long run is {longest:g} km; it should be"
                f" {t.long_km:g} km."
            )
    return issues


def _check_mix(weeks: list[PlanWeek], g: Guidance, *, minimums: bool) -> list[str]:
    """Quality sessions where the phase asks for them, easy runs worth running."""
    issues: list[str] = []
    for week in weeks:
        t = g.target(week.index)
        if t is None or t.phase == "race":
            continue
        runs = [w for w in week.workouts if w.type != "race"]
        quality = [w for w in runs if w.type in QUALITY_TYPES]
        if len(quality) > g.quality_per_week:
            issues.append(
                f"Week {week.index} has {len(quality)} quality sessions; at most"
                f" {g.quality_per_week} a week."
            )
        if not (minimums and t.hard):
            continue
        if not quality and len(runs) >= 2:
            issues.append(
                f"Week {week.index} is a {t.phase} week: include a quality session"
                " (tempo or intervals)."
            )
        if g.beginner:
            continue
        for w in runs:
            km = workout_km(w, g.easy_speed_mps)
            if w.type == "easy" and km < BUILD_EASY_MIN_KM - 0.25:
                issues.append(
                    f"{w.date} ({w.title}): {km:.1f} km; easy runs in build and"
                    f" peak weeks are at least {BUILD_EASY_MIN_KM:g} km: take the"
                    " volume from the quality session."
                )
    return issues


def _check_progression(
    weeks: list[PlanWeek],
    g: Guidance,
    previous: list[float],
    first_week: int,
    frozen_before: date,
) -> list[str]:
    """After missed or light weeks a review resumes gradually.

    ``previous`` are the full weeks before ``first_week``. A week that is
    only partly in the review (already under way, or the plan's first week)
    is checked but not used as a base, and the allowed increase compounds
    over the weeks since the base week.
    """
    issues: list[str] = []
    start = first_week - len(previous)
    history = [(start + i, km) for i, km in enumerate(previous)]
    cap = 1 + g.max_increase_pct / 100
    for week in weeks:
        km = _training_km(week, g)
        if history:
            base_index, base = max(history[-2:], key=lambda h: h[1])
            allowed = max(base * cap ** (week.index - base_index), base + 2.0)
            if km > allowed + 1.0:  # targets are whole km, runs tenths
                issues.append(
                    f"Week {week.index} has {km:.0f} km after {base:.0f} km: more than"
                    f" +{g.max_increase_pct}% a week (at most {allowed:.0f} km)."
                )
        if week.start_date >= max(g.start_date, frozen_before):
            history.append((week.index, km))
    return issues


def _check_sessions(
    weeks: list[PlanWeek], g: Guidance, done: Sequence[tuple[date, float]]
) -> list[str]:
    """No run more than 10% longer than the longest of the previous 30 days."""
    issues: list[str] = []
    runs = sorted(done)
    for week in weeks:
        for w in week.workouts:
            km = workout_km(w, g.easy_speed_mps)
            if w.type != "race" and km:
                window = w.date - timedelta(days=SESSION_WINDOW_DAYS)
                longest = max((k for d, k in runs if window <= d < w.date), default=0.0)
                allowed = max(longest * (1 + SESSION_SPIKE), MIN_SESSION_KM)
                if km > allowed + 0.25:
                    issues.append(
                        f"{w.date} ({w.title}): {km:.1f} km is more than 10% above"
                        f" the longest run of the previous 30 days ({longest:g} km);"
                        f" at most {_floor_half(allowed):g} km."
                    )
            runs.append((w.date, km))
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
