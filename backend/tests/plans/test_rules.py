from datetime import date, timedelta

from app.models import PlanWeek, PlanWorkout
from app.plans.rules import (
    DraftWeek,
    DraftWorkout,
    Guidance,
    History,
    build_guidance,
    check_weeks,
    diff_weeks,
    merge_from,
    race_category,
)

THURSDAY = date(2027, 1, 7)
RACE = date(2027, 3, 21)  # a Sunday, 11 weeks counting the partial first one


def _guidance(**overrides: object) -> Guidance:
    args: dict[str, object] = {
        "start": THURSDAY,
        "race_date": RACE,
        "race_distance_m": 21097.5,
        "run_days": [1, 3, 5, 6],
        "long_run_day": 6,
        "history": History(
            weekly_km=[18, 22, 20, 24, 21, 23, 25, 24], runs_per_week=3.5, longest_km=12
        ),
        "weight_kg": 70.0,
        "height_cm": 178.0,
        "birth_year": 1990,
        "easy_speed_mps": 2.9,
    }
    args.update(overrides)
    return build_guidance(**args)  # type: ignore[arg-type]


def test_guidance_follows_history_and_body_metrics() -> None:
    g = _guidance()
    assert g.weeks == 11 and g.first_monday == date(2027, 1, 4)
    assert g.max_increase_pct == 10 and g.cutback_every == 4
    assert g.taper_weeks == 2  # half marathon, 10+ weeks
    assert g.start_week_km == 23.2  # average of the last 4 weeks
    assert g.start_week_km < g.peak_week_km <= 13 * 4 + 8
    assert g.start_long_km == 12 and g.long_run_cap_km <= 21
    assert g.quality_per_week == 2 and not g.beginner
    assert g.reasons == []

    heavy = _guidance(weight_kg=105.0, height_cm=178.0)  # BMI 33
    assert heavy.bmi == 33.1
    assert heavy.max_increase_pct == 6 and heavy.cutback_every == 3
    assert heavy.peak_week_km < g.peak_week_km
    assert "BMI 33.1" in heavy.reasons[0] and "strength" in heavy.reasons[0]

    overweight = _guidance(weight_kg=85.0)  # BMI 26.8
    assert overweight.max_increase_pct == 8 and overweight.cutback_every == 4

    older = _guidance(birth_year=1965)
    assert older.age == 62 and older.max_increase_pct == 6 and older.cutback_every == 3

    beginner = _guidance(
        history=History(weekly_km=[], runs_per_week=0, longest_km=0), run_days=[1, 5]
    )
    assert beginner.beginner and beginner.quality_per_week == 1
    assert beginner.start_week_km == 8.0  # two short runs
    assert any("walk breaks" in r for r in beginner.reasons)

    prompt = heavy.as_prompt()
    assert prompt["run_days"] == ["Tuesday", "Thursday", "Saturday", "Sunday"]
    assert prompt["long_run_day"] == "Sunday" and prompt["why"] == heavy.reasons


def test_race_categories_and_taper() -> None:
    assert [race_category(d) for d in (5000, 10000, 21097.5, 42195)] == [
        "5k",
        "10k",
        "half",
        "marathon",
    ]
    marathon = _guidance(race_distance_m=42195, race_date=RACE + timedelta(weeks=6))
    assert marathon.weeks == 17 and marathon.taper_weeks == 3
    assert marathon.long_run_cap_km > _guidance().long_run_cap_km
    short = _guidance(race_date=THURSDAY + timedelta(days=10))
    assert short.weeks == 2 and short.taper_weeks == 1
    assert any("Little time" in r for r in short.reasons)


def _week(index: int, *workouts: DraftWorkout, phase: str = "base") -> DraftWeek:
    return DraftWeek(week=index, phase=phase, focus="f", workouts=list(workouts))  # type: ignore[arg-type]


def _run(day: str, km: float, kind: str = "easy") -> DraftWorkout:
    return DraftWorkout(day=day, type=kind, title=f"{kind} {km}", distance_km=km)  # type: ignore[arg-type]


def _valid_plan(g: Guidance) -> list[DraftWeek]:
    weeks = [_week(1, _run("sat", 6), _run("sun", 10, "long"))]
    for i in range(2, g.weeks):
        weeks.append(
            _week(
                i,
                _run("tue", 6),
                _run("thu", 6, "tempo"),
                _run("sat", 5),
                _run("sun", 7, "long"),
            )
        )
    weeks.append(
        _week(g.weeks, _run("tue", 5), _run("sun", 21.1, "race"), phase="race")
    )
    return weeks


def test_a_sound_plan_passes_and_is_laid_on_dates() -> None:
    g = _guidance()
    check = check_weeks(_valid_plan(g), g)
    assert check.issues == []
    first, last = check.weeks[0], check.weeks[-1]
    assert first.start_date == date(2027, 1, 4)
    assert [w.date for w in first.workouts] == [date(2027, 1, 9), date(2027, 1, 10)]
    assert first.planned_km == 16
    assert last.workouts[-1].date == RACE and last.workouts[-1].type == "race"


def test_problems_are_reported() -> None:
    g = _guidance()
    weeks = _valid_plan(g)
    weeks[0] = _week(1, _run("mon", 5), _run("sat", 6), _run("sun", 10, "long"))
    weeks[1].workouts.append(_run("wed", 8))  # not a running day, 5th run
    weeks[2].workouts.append(_run("tue", 5))  # second workout on Tuesday
    weeks[3] = _week(4, _run("tue", 20), _run("thu", 20), _run("sun", 25, "long"))
    weeks[4].workouts.append(_run("fri", 4, "race"))
    del weeks[5]
    weeks[-1] = _week(g.weeks, _run("tue", 5), _run("sun", 10, "race"))
    issues = check_weeks(weeks, g).issues
    text = "\n".join(issues)
    assert "before the plan starts" in text
    assert "not one of the athlete's running days" in text
    assert "has 5 runs" in text
    assert "two workouts" in text
    assert "more than +10%" in text
    assert "long run is 25 km" in text
    assert "is a race but the race is on" in text
    assert "Weeks missing: 6." in text
    assert "must be 21.0975 km" in text


def test_review_checks_only_the_rest_of_the_plan() -> None:
    g = _guidance()
    rest = _valid_plan(g)[4:]  # weeks 5..11
    today = g.week_monday(5) + timedelta(days=2)  # Wednesday of week 5
    check = check_weeks(
        rest, g, first_week=5, previous_km=[16, 24, 24, 24], frozen_before=today
    )
    assert check.issues == []
    assert all(w.date >= today for w in check.weeks[0].workouts)
    # Coming back from two light weeks: the jump is flagged
    jump = [
        _week(5, _run("thu", 12), _run("sat", 12), _run("sun", 14, "long")),
        *rest[1:],
    ]
    issues = check_weeks(
        jump, g, first_week=5, previous_km=[24, 10, 8], frozen_before=today
    ).issues
    assert any("Week 5 has 38 km after 10 km" in i for i in issues)


def _plan_week(start: date, *workouts: tuple[int, str, float]) -> PlanWeek:
    return PlanWeek(
        index=1,
        start_date=start,
        phase="build",
        planned_km=sum(km for _, _, km in workouts),
        workouts=[
            PlanWorkout.model_validate(
                {"date": start + timedelta(days=d), "type": kind, "title": kind}
                | {"distance_km": km}
            )
            for d, kind, km in workouts
        ],
    )


def test_merge_keeps_the_past_and_diff_lists_changes() -> None:
    monday = date(2027, 2, 1)
    old = [_plan_week(monday, (1, "easy", 6), (3, "tempo", 8), (6, "long", 14))]
    new = [_plan_week(monday, (1, "easy", 99), (4, "easy", 5), (6, "long", 12))]
    wednesday = monday + timedelta(days=2)
    merged = merge_from(old, new, wednesday, 2.9)
    assert [(w.date.weekday(), w.distance_km) for w in merged[0].workouts] == [
        (1, 6),  # Tuesday is past: kept
        (4, 5),
        (6, 12),
    ]
    assert merged[0].planned_km == 23
    diff = diff_weeks(old, merged, wednesday)
    assert [(c.kind, c.date.weekday()) for c in diff] == [
        ("removed", 3),
        ("added", 4),
        ("changed", 6),
    ]
    assert diff[2].before and diff[2].before.distance_km == 14
    assert diff[2].after and diff[2].after.distance_km == 12
