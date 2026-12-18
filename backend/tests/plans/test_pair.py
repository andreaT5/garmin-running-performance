from datetime import date, timedelta

from app.models import PlanStep, PlanStepBlock, PlanWorkout
from app.plans.pair import own_paces, scale_text
from app.plans.rules import History, weakest_history, weakest_runs

DAY0 = date(2027, 1, 1)


def _longest(runs: list[tuple[date, float]], start: date, end: date) -> float:
    return max((km for d, km in runs if start <= d < end), default=0.0)


def test_weakest_runs_hold_the_rule_for_each_partner() -> None:
    a = [(DAY0, 10.0), (DAY0 + timedelta(5), 6.0), (DAY0 + timedelta(20), 12.0)]
    b = [
        (DAY0 + timedelta(2), 8.0),
        (DAY0 + timedelta(12), 9.0),
        (DAY0 + timedelta(25), 5.0),
    ]
    both = weakest_runs(a, b)
    end = DAY0 + timedelta(30)
    # On every 30-day window that a later run looks back on, the longest run
    # is the smaller of the two partners' longest
    for offset in range(-3, 31):
        start = DAY0 + timedelta(offset)
        assert _longest(both, start, end) == min(
            _longest(a, start, end), _longest(b, start, end)
        )
    assert weakest_runs(a) == a
    assert weakest_runs(a, []) == []


def test_weakest_history() -> None:
    strong = History(
        weekly_km=[30, 32, 35, 33, 36], runs_per_week=4, longest_km=16, recent_runs=[]
    )
    weak = History(weekly_km=[12, 30, 10], runs_per_week=2.5, longest_km=9)
    h = weakest_history([strong, weak])
    assert h.weekly_km == [12, 30, 10]  # the last 3 weeks, lowest of each
    assert h.runs_per_week == 2.5 and h.longest_km == 9
    assert weakest_history([strong]) is strong


def test_quality_paces_follow_each_partner() -> None:
    assert scale_text("4:50-5:00/km", 0.9) == "4:21-4:30/km"
    assert scale_text("5:00 min/km", 1.1) == "5:30 min/km"
    # Durations are left alone, paces in the text are converted
    text = "Warm up 10:00, then 3 x 8 min at 4:55/km; jog 1:30 between."
    assert scale_text(text, 0.9) == (
        "Warm up 10:00, then 3 x 8 min at 4:26/km; jog 1:30 between."
    )
    tempo = PlanWorkout(
        date=DAY0,
        type="tempo",
        title="3 x 8 min at 4:55/km",
        target_pace="4:50-5:00/km",
        steps=[
            PlanStepBlock(
                reps=3,
                steps=[
                    PlanStep(kind="run", duration_min=8, target_pace="4:50-5:00/km"),
                    PlanStep(kind="recovery", duration_min=1.5),
                ],
            )
        ],
    )
    mine = own_paces(tempo, 0.9)
    assert mine.title == "3 x 8 min at 4:26/km"
    assert mine.target_pace == "4:21-4:30/km"
    assert mine.steps[0].steps[0].target_pace == "4:21-4:30/km"
    assert mine.steps[0].steps[1].target_pace is None
    assert tempo.target_pace == "4:50-5:00/km"  # the plan itself is unchanged
    # Easy and long runs are run together, at the slower partner's pace
    easy = PlanWorkout(date=DAY0, type="easy", title="Easy", target_pace="6:00/km")
    assert own_paces(easy, 0.9) is easy
    assert own_paces(tempo, None) is tempo
