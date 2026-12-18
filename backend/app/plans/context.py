"""What the planner tells the model: athlete, history, race, plan and calendar.

Reuses the coach's data tools (same formatting, same tenant scope) so both
features describe the athlete the same way.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import date, datetime, time, timedelta, tzinfo
from typing import Any

from sqlmodel import Session, col

from app.analytics.performance import time_for_vdot
from app.coach.tools import (
    ListActivitiesInput,
    NoInput,
    ToolContext,
    TrendsInput,
    _activity_row,
    athlete_snapshot,
    duration,
    list_activities,
    pace,
    records_and_predictions,
    training_trends,
)
from app.models import Activity, PlanWeek, PlanWorkout, Records
from app.plans.prompt import language_name
from app.plans.rules import (
    DAY_NAMES,
    DAYS,
    SESSION_WINDOW_DAYS,
    Guidance,
    History,
    monday,
    workout_km,
)
from app.services import analytics
from app.services.scope import TenantScope
from app.services.thresholds import best_vdot

RECENT_VDOT_DAYS = 90


def activities_between(
    session: Session, scope: TenantScope, tz: tzinfo, start: date, end: date
) -> list[Activity]:
    """Runs from ``start`` to ``end`` inclusive (local dates), oldest first."""
    stmt = (
        scope.select(Activity)
        .where(Activity.start_time >= datetime.combine(start, time.min, tz))
        .where(
            Activity.start_time
            < datetime.combine(end + timedelta(days=1), time.min, tz)
        )
        .order_by(col(Activity.start_time))
    )
    return list(session.exec(stmt).all())


def history_before(
    session: Session, scope: TenantScope, tz: tzinfo, start: date
) -> History:
    """The 8 complete weeks before the week of ``start``, and the runs of the
    30 days before ``start`` (for the single-session rule)."""
    first = monday(start) - timedelta(weeks=8)
    acts = activities_between(session, scope, tz, first, start - timedelta(1))
    weekly = [0.0] * 8
    recent: list[tuple[date, float]] = []
    window = start - timedelta(days=SESSION_WINDOW_DAYS)
    for a in acts:
        day = analytics.local_date(a, tz)
        km = (a.distance_m or 0) / 1000
        if day >= window:
            recent.append((day, round(km, 2)))
        if day < monday(start):
            weekly[(day - first).days // 7] += km
    acts = [a for a in acts if analytics.local_date(a, tz) < monday(start)]
    # Weeks before the first ever run are not "zero weeks"
    first_run = next((i for i, km in enumerate(weekly) if km > 0), len(weekly))
    weekly = weekly[first_run:]
    return History(
        weekly_km=[round(k, 1) for k in weekly],
        runs_per_week=len(acts) / max(len(weekly), 1) if weekly else 0.0,
        longest_km=round(max((km for _, km in recent), default=0.0), 1),
        recent_runs=recent,
    )


def load_records(session: Session, scope: TenantScope, tz: tzinfo) -> Records:
    return Records.model_validate(analytics.records(session, scope, tz))


def easy_speed(records: Records) -> float | None:
    easy = next(
        (t for t in records.training_paces if t.name.lower().startswith("easy")), None
    )
    return (easy.min_speed_mps + easy.max_speed_mps) / 2 if easy else None


def predicted_time(
    session: Session, scope: TenantScope, tz: tzinfo, distance_m: float
) -> float | None:
    """Race time the athlete's best effort of the last 90 days points to."""
    today = datetime.now(tz).date()
    acts = activities_between(
        session, scope, tz, today - timedelta(days=RECENT_VDOT_DAYS), today
    )
    vdot, _ = best_vdot([(a.id, a.start_time, a.best_efforts) for a in acts])
    return round(time_for_vdot(vdot, distance_m)) if vdot else None


def athlete_block(session: Session, scope: TenantScope, tz: tzinfo) -> dict[str, Any]:
    ctx = ToolContext(session=session, scope=scope, tz=tz)
    snapshot = athlete_snapshot(ctx, NoInput())  # includes the body profile
    snapshot.pop("latest_activity_id", None)
    rec = records_and_predictions(ctx, NoInput())
    today = datetime.now(tz).date()
    return {
        **snapshot,
        "records": {
            "vdot": rec.get("vdot"),
            "vdot_based_on": rec.get("vdot_based_on"),
            "best_efforts": rec.get("best_efforts"),
            "race_predictions": rec.get("race_predictions"),
            "training_paces": rec.get("training_paces"),
        },
        "weekly_history": training_trends(ctx, TrendsInput(bucket="week", periods=12))[
            "periods"
        ],
        "runs_last_3_weeks": list_activities(
            ctx,
            ListActivitiesInput(start_date=today - timedelta(days=21), limit=30),
        )["activities"],
    }


def race_block(
    *,
    name: str,
    distance_m: float,
    race_date: date,
    target_time_s: float | None,
    predicted_s: float | None,
) -> dict[str, Any]:
    return {
        "name": name,
        "distance_km": round(distance_m / 1000, 3),
        "date": f"{race_date} ({DAY_NAMES[race_date.weekday()]})",
        "target_time": duration(target_time_s),
        "target_pace": pace(distance_m / target_time_s) if target_time_s else None,
        "predicted_time_now": duration(predicted_s),
        "predicted_pace_now": pace(distance_m / predicted_s) if predicted_s else None,
        "target_vs_prediction": target_gap(target_time_s, predicted_s),
    }


def target_gap(target_s: float | None, predicted_s: float | None) -> str | None:
    """How far the target time is from what current fitness predicts."""
    if not target_s or not predicted_s:
        return None
    pct = (predicted_s - target_s) / predicted_s * 100
    if pct <= 0:
        return "within current fitness"
    if pct <= 3:
        return f"{pct:.0f}% faster than now: realistic with good training"
    if pct <= 7:
        return f"{pct:.0f}% faster than now: ambitious, needs consistent training"
    return (
        f"{pct:.0f}% faster than now: very ambitious; say so and set paces from"
        " current fitness"
    )


def calendar_block(g: Guidance, first_week: int = 1) -> list[dict[str, Any]]:
    weeks = []
    for index in range(first_week, g.weeks + 1):
        start = g.week_monday(index)
        entry: dict[str, Any] = {
            "week": index,
            "monday": start.isoformat(),
            "sunday": (start + timedelta(days=6)).isoformat(),
        }
        if start < g.start_date <= start + timedelta(days=6):
            entry["first_day"] = f"{g.start_date} ({DAY_NAMES[g.start_date.weekday()]})"
        if start <= g.race_date <= start + timedelta(days=6):
            entry["race_day"] = f"{g.race_date} ({DAY_NAMES[g.race_date.weekday()]})"
        target = g.target(index)
        if target is not None:
            entry["phase"] = target.phase
            entry["target_km"] = target.km
            entry["long_run_km"] = target.long_km
            if target.cutback:
                entry["cutback"] = True
        weeks.append(entry)
    return weeks


def draft_weeks(weeks: Sequence[PlanWeek]) -> list[dict[str, Any]]:
    """Weeks in the model's own output format (for a review to copy or edit)."""
    return [
        {
            "week": w.index,
            "phase": w.phase,
            "focus": w.focus,
            "workouts": [
                {
                    "day": DAYS[x.date.weekday()],
                    "type": x.type,
                    "title": x.title,
                    "description": x.description,
                    "distance_km": x.distance_km,
                    "duration_min": x.duration_min,
                    "target_pace": x.target_pace,
                    "target_hr": x.target_hr,
                    "key": x.key,
                }
                for x in w.workouts
            ],
        }
        for w in weeks
    ]


def week_comparison(
    week: PlanWeek, acts: Sequence[Activity], tz: tzinfo, easy_speed_mps: float
) -> dict[str, Any]:
    planned: dict[date, PlanWorkout] = {w.date: w for w in week.workouts}
    days = []
    for offset in range(7):
        day = week.start_date + timedelta(days=offset)
        done = [a for a in acts if analytics.local_date(a, tz) == day]
        plan = planned.get(day)
        if plan is None and not done:
            continue
        days.append(
            {
                "date": f"{day} ({DAY_NAMES[day.weekday()]})",
                "planned": (
                    {
                        "type": plan.type,
                        "title": plan.title,
                        "distance_km": plan.distance_km,
                        "duration_min": plan.duration_min,
                        "target_pace": plan.target_pace,
                        "target_hr": plan.target_hr,
                    }
                    if plan
                    else None
                ),
                "done": [_activity_row(a, tz) for a in done] or "nothing",
            }
        )
    return {
        "week": week.index,
        "planned_km": week.planned_km,
        "actual_km": round(sum((a.distance_m or 0) for a in acts) / 1000, 1),
        "planned_sessions": len(week.workouts),
        "done_sessions": sum(
            1
            for w in week.workouts
            if any(analytics.local_date(a, tz) == w.date for a in acts)
        ),
        "planned_km_by_easy_pace": round(
            sum(workout_km(w, easy_speed_mps) for w in week.workouts), 1
        ),
        "days": days,
    }


def request_text(payload: dict[str, Any], language: str) -> str:
    body = json.dumps(payload, ensure_ascii=False, default=str, separators=(",", ":"))
    return (
        f"Language for all text: {language_name(language)}.\n\n<data>\n{body}\n</data>"
    )
