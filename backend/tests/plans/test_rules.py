import itertools
from datetime import date, timedelta

from app.models import PlanWeek, PlanWorkout
from app.plans.rules import (
    DAYS,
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
    assert g.taper_weeks == 1  # half marathon: one taper week, then race week
    assert g.start_week_km == 23.2  # average of the last 4 weeks
    assert g.start_long_km == 12 and g.long_run_cap_km == 18  # half: up to 18
    assert g.quality_per_week == 2 and not g.beginner
    assert g.reasons == [
        "Already training every week: no base phase, quality sessions start in"
        " the first week."
    ]

    heavy = _guidance(weight_kg=105.0, height_cm=178.0)  # BMI 33
    assert heavy.bmi == 33.1
    assert heavy.max_increase_pct == 6 and heavy.cutback_every == 3
    assert heavy.peak_week_km < g.peak_week_km
    assert heavy.long_run_cap_km < g.long_run_cap_km
    assert "BMI 33.1" in heavy.reasons[0] and "strength" in heavy.reasons[0]

    overweight = _guidance(weight_kg=85.0)  # BMI 26.8
    assert overweight.max_increase_pct == 8 and overweight.cutback_every == 4

    older = _guidance(birth_year=1965)
    assert older.age == 62 and older.max_increase_pct == 6 and older.cutback_every == 3

    beginner = _guidance(
        history=History(weekly_km=[], runs_per_week=0, longest_km=0),
        run_days=[1, 5],
        long_run_day=5,
    )
    assert beginner.beginner and beginner.quality_per_week == 1
    assert beginner.start_week_km == 8.0  # two short runs
    assert beginner.start_long_km == 5
    assert any("walk breaks" in r for r in beginner.reasons)
    assert any("2 running day(s)" in r for r in beginner.reasons)

    prompt = heavy.as_prompt()
    assert prompt["run_days"] == ["Tuesday", "Thursday", "Saturday", "Sunday"]
    assert prompt["long_run_day"] == "Sunday" and prompt["why"] == heavy.reasons
    assert prompt["longest_run_last_30_days_km"] == 12


def test_targets_shape_the_plan() -> None:
    g = _guidance()
    t = g.targets
    assert [w.index for w in t] == list(range(1, 12))
    # Running every week already: no base phase, quality from week 1
    assert g.established
    assert [w.phase for w in t] == [
        "build",
        "build",
        "build",
        "recovery",
        "build",
        "build",
        "build",
        "recovery",
        "peak",
        "taper",
        "race",
    ]
    # Week 1 starts on Thursday: Saturday and Sunday only, with the long run
    assert t[0].long_km == 12 and t[0].km < g.start_week_km
    longs = [w.long_km for w in t if w.long_km]
    # The long run grows to 18 km and never by more than 10% on the last 4 weeks
    assert max(longs) == 18 and t[8].long_km == 18
    for i in range(1, len(longs)):
        assert longs[i] <= max(longs[max(i - 4, 0) : i]) * 1.1
    assert t[3].cutback and t[3].long_km == 9.5 and t[3].km < t[2].km
    # Volume grows by at most 10% a week between normal full weeks
    normal = [w.km for w in t[1:9] if not w.cutback]
    assert all(b <= a * 1.1 + 1 for a, b in itertools.pairwise(normal))
    assert t[9].km < t[8].km and t[9].long_km == 11.5  # taper
    assert t[10].long_km is None and t[10].km <= 3 * 6  # race week: short runs

    marathon = _guidance(race_distance_m=42195, race_date=RACE + timedelta(weeks=6))
    assert marathon.taper_weeks == 2
    assert [w.phase for w in marathon.targets[-3:]] == ["taper", "taper", "race"]

    little = _guidance(race_date=THURSDAY + timedelta(days=17))  # 3 weeks
    assert [w.phase for w in little.targets] == ["build", "taper", "race"]
    assert little.targets[0].long_km == 12  # no time to build


def test_ambition_changes_the_pace_not_the_safety_rules() -> None:
    history = History(
        weekly_km=[12, 16, 12, 18, 15, 18, 14, 17],
        runs_per_week=2.3,
        longest_km=11.6,
        recent_runs=[(THURSDAY - timedelta(days=5), 11.6)],
    )
    args: dict[str, object] = {
        "race_date": THURSDAY + timedelta(weeks=20, days=3),  # 21 weeks
        "run_days": [0, 2, 5],
        "long_run_day": 5,
        "history": history,
        "weight_kg": 70.0,
        "height_cm": 160.0,  # BMI 27.3: weekly volume +8% at most
    }
    steady = _guidance(**args, ambition="steady")
    balanced = _guidance(**args)
    ambitious = _guidance(**args, ambition="ambitious")
    assert balanced.ambition == "balanced" and balanced.max_increase_pct == 8

    def first_week_at(g: Guidance, km: float) -> int:
        return next(t.index for t in g.targets if (t.long_km or 0) >= km)

    # Steady keeps a short base; the others start with build weeks
    assert [t.phase for t in steady.targets[:2]] == ["base", "base"]
    assert balanced.targets[0].phase == ambitious.targets[0].phase == "build"
    assert any("no base phase" in r for r in balanced.reasons)
    # Peaks and pace
    assert (steady.long_run_cap_km, balanced.long_run_cap_km) == (18, 19)
    assert ambitious.long_run_cap_km == 21
    assert steady.peak_week_km < balanced.peak_week_km < ambitious.peak_week_km
    assert first_week_at(ambitious, 18) < first_week_at(balanced, 18)
    assert first_week_at(balanced, 18) < first_week_at(steady, 18)
    assert first_week_at(ambitious, 18) <= 10
    assert any("Ambitious plan" in r for r in ambitious.reasons)
    # Three days: ambitious means two quality sessions and the long run
    assert (balanced.quality_per_week, ambitious.quality_per_week) == (1, 2)
    # Whatever the ambition, no long run beyond +10% of the previous four weeks
    for g in (steady, balanced, ambitious):
        longs = [t.long_km for t in g.targets if t.long_km]
        for i in range(1, len(longs)):
            assert longs[i] <= max([11.6, *longs[max(i - 4, 0) : i]]) * 1.1
        assert check_weeks(_valid_plan(g), g).issues == []


def test_race_categories_and_taper() -> None:
    assert [race_category(d) for d in (5000, 10000, 21097.5, 42195)] == [
        "5k",
        "10k",
        "half",
        "marathon",
    ]
    marathon = _guidance(race_distance_m=42195, race_date=RACE + timedelta(weeks=6))
    assert marathon.weeks == 17 and marathon.taper_weeks == 2
    assert marathon.long_run_cap_km > _guidance().long_run_cap_km
    short = _guidance(race_date=THURSDAY + timedelta(days=10))
    assert short.weeks == 2 and short.taper_weeks == 0
    assert any("Little time" in r for r in short.reasons)
    five = _guidance(race_distance_m=5000)
    assert five.taper_weeks == 0
    assert five.long_run_cap_km == 12  # keeps the athlete's long run, no more


def _week(index: int, *workouts: DraftWorkout, phase: str = "base") -> DraftWeek:
    return DraftWeek(week=index, phase=phase, focus="f", workouts=list(workouts))  # type: ignore[arg-type]


def _run(day: str, km: float, kind: str = "easy") -> DraftWorkout:
    return DraftWorkout(day=day, type=kind, title=f"{kind} {km}", distance_km=km)  # type: ignore[arg-type]


def _valid_plan(g: Guidance) -> list[DraftWeek]:
    """Every week on target: the long run on the long-run day, the rest spread
    evenly, the first of them a tempo run in build and peak weeks."""
    long_day = g.long_run_day if g.long_run_day is not None else 6
    weeks = []
    for t in g.targets:
        start = g.week_monday(t.index)
        days = [
            d
            for d in g.run_days
            if start + timedelta(days=d) >= g.start_date
            and start + timedelta(days=d) < g.race_date
            and d != long_day
        ]
        rest = t.km - (t.long_km or 0)
        runs = [
            _run(DAYS[d], round(rest / len(days), 1), "tempo" if i == 0 else "easy")
            if t.hard
            else _run(DAYS[d], round(rest / len(days), 1))
            for i, d in enumerate(days)
        ]
        if t.long_km:
            runs.append(_run(DAYS[long_day], t.long_km, "long"))
        if t.phase == "race":
            runs.append(_run("sun", 21.1, "race"))
        weeks.append(_week(t.index, *runs, phase="base"))
    return weeks


def test_a_sound_plan_passes_and_is_laid_on_dates() -> None:
    g = _guidance()
    check = check_weeks(_valid_plan(g), g)
    assert check.issues == []
    first, last = check.weeks[0], check.weeks[-1]
    assert first.start_date == date(2027, 1, 4)
    assert [w.date for w in first.workouts] == [
        date(2027, 1, 7),  # the plan starts on Thursday
        date(2027, 1, 9),
        date(2027, 1, 10),
    ]
    assert first.planned_km == g.targets[0].km
    assert last.workouts[-1].date == RACE and last.workouts[-1].type == "race"
    # Phases come from the targets, whatever the model wrote
    assert [w.phase for w in check.weeks] == [t.phase for t in g.targets]


def test_problems_are_reported() -> None:
    g = _guidance()
    weeks = _valid_plan(g)
    weeks[0] = _week(1, _run("mon", 5), _run("sat", 6), _run("sun", 10, "long"))
    weeks[1].workouts.append(_run("wed", 8))  # not a running day, 5th run
    weeks[2].workouts.append(_run("tue", 5))  # second workout on Tuesday
    weeks[3] = _week(4, _run("tue", 20), _run("thu", 20), _run("sun", 25, "long"))
    weeks[4].workouts.append(_run("fri", 4, "race"))
    weeks[6] = _week(7, _run("tue", 3), _run("sun", 9, "long"))  # far too light
    weeks[8] = _week(9, _run("tue", 8), _run("thu", 8), _run("sat", 8))  # no long
    del weeks[5]
    weeks[-1] = _week(g.weeks, _run("tue", 5), _run("sun", 10, "race"))
    issues = check_weeks(weeks, g).issues
    text = "\n".join(issues)
    assert "before the plan starts" in text
    assert "not one of the athlete's running days" in text
    assert "has 5 runs" in text
    assert "two workouts" in text
    assert "Week 4 has 65 km; its target is" in text
    assert "Week 4 long run is 25 km; this week's long run is 9.5 km" in text
    assert (
        "20.0 km is more than 10% above the longest run of the previous 30 days"
        " (13 km); at most 14 km" in text
    )
    assert "is a race but the race is on" in text
    assert "Weeks missing: 6." in text
    assert "Week 7 has 12 km; its target is" in text and "add easy running" in text
    assert "Week 7 long run is 9 km; it should be" in text
    assert "Week 7 is a build week: include a quality session" in text
    assert "Week 9 needs a long run (type long) of 18 km." in text
    assert "must be 21.0975 km" in text


def test_quality_sessions_and_easy_runs() -> None:
    g = _guidance()  # balanced, 4 days: two quality sessions at most
    weeks = _valid_plan(g)
    # Week 2 (build): all easy, one of them short
    weeks[1] = _week(
        2,
        _run("tue", 12),
        _run("thu", 12),
        _run("sat", 3),
        _run("sun", 12, "long"),
    )
    # Week 3: three quality sessions
    weeks[2] = _week(
        3,
        _run("tue", 6, "intervals"),
        _run("thu", 6, "tempo"),
        _run("sat", 6, "tempo"),
        _run("sun", 13, "long"),
    )
    issues = check_weeks(weeks, g).issues
    text = "\n".join(issues)
    assert "Week 2 is a build week: include a quality session" in text
    assert "3.0 km; easy runs in build and peak weeks are at least 5 km" in text
    assert "Week 3 has 3 quality sessions; at most 2 a week." in text
    # Recovery, taper and race weeks need no quality session
    assert not any(f"Week {i} is a" in t for t in issues for i in (4, 8, 10, 11))


def test_single_runs_respect_the_last_30_days() -> None:
    g = _guidance(
        history=History(
            weekly_km=[18, 22, 20, 24, 21, 23, 25, 24],
            runs_per_week=3.5,
            longest_km=12,
            recent_runs=[(THURSDAY - timedelta(days=3), 12.0)],
        )
    )
    weeks = _valid_plan(g)
    weeks[0].workouts[-1] = _run("sun", 13.5, "long")  # 12.5% more than 12 km
    issues = check_weeks(weeks, g).issues
    assert any(
        "13.5 km is more than 10% above the longest run of the previous 30 days"
        " (12 km); at most 13 km" in i
        for i in issues
    )
    # In a review, the runs actually done count
    rest = _valid_plan(g)[4:]
    today = g.week_monday(5)
    done = [(today - timedelta(days=1), 9.0)]  # a month of short runs only
    issues = check_weeks(
        rest,
        g,
        first_week=5,
        previous_km=[24, 24, 20, 24],
        frozen_before=today,
        done_runs=done,
    ).issues
    assert any("more than 10% above" in i and "(9 km)" in i for i in issues)


def test_review_checks_only_the_rest_of_the_plan() -> None:
    g = _guidance()
    plan = _valid_plan(g)
    rest = plan[4:]  # weeks 5..11
    today = g.week_monday(5) + timedelta(days=2)  # Wednesday of week 5
    done = [
        (g.week_monday(i) + timedelta(days=6), t.long_km or 0)
        for i, t in enumerate(g.targets[:4], start=1)
    ]
    previous = [t.km for t in g.targets[:4]]
    check = check_weeks(
        rest,
        g,
        first_week=5,
        previous_km=previous,
        frozen_before=today,
        done_runs=done,
    )
    assert check.issues == []
    assert all(w.date >= today for w in check.weeks[0].workouts)
    # Targets are a ceiling in a review: a lighter week is fine...
    long5 = g.targets[4].long_km or 0
    light = [_week(5, _run("thu", 5), _run("sun", long5, "long")), *rest[1:]]
    assert (
        check_weeks(
            light,
            g,
            first_week=5,
            previous_km=previous,
            frozen_before=today,
            done_runs=done,
        ).issues
        == []
    )
    # ...but coming back from two light weeks, the jump is flagged
    jump = [
        _week(5, _run("thu", 9), _run("sat", 9), _run("sun", 12, "long")),
        *rest[1:],
    ]
    issues = check_weeks(
        jump,
        g,
        first_week=5,
        previous_km=[24, 10, 8],
        frozen_before=today,
        done_runs=done,
    ).issues
    assert any("Week 5 has 30 km after 10 km" in i for i in issues)
    # A week that has started is not a base for the next one
    started = check_weeks(
        rest,
        g,
        first_week=5,
        previous_km=previous,
        frozen_before=today,
        done_runs=done,
    )
    assert started.issues == []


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
