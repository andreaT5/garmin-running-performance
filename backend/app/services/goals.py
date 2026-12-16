"""Goal progress computation."""

import calendar
from collections import defaultdict
from collections.abc import Sequence
from datetime import date, datetime, timedelta, tzinfo
from typing import Any

from sqlmodel import Session

from app.analytics.performance import time_for_vdot
from app.models import Activity, Goal
from app.services.analytics import load_activities, local_date, week_start
from app.services.thresholds import best_vdot

RACE_VDOT_WINDOW_DAYS = 90


def period_bounds(goal: Goal, today: date) -> tuple[date, date]:
    if goal.period == "week":
        start = week_start(today)
        return start, start + timedelta(days=6)
    if goal.period == "month":
        start = today.replace(day=1)
        last = calendar.monthrange(today.year, today.month)[1]
        return start, today.replace(day=last)
    if goal.period == "year":
        return today.replace(month=1, day=1), today.replace(month=12, day=31)
    start = goal.start_date or today
    end = goal.end_date or today
    return start, end


def _metric(a: Activity, goal_type: str) -> float:
    if goal_type == "distance":
        return a.distance_m
    if goal_type == "duration":
        return a.moving_time_s
    if goal_type == "elevation":
        return a.elevation_gain_m or 0.0
    return 1.0  # activities count


def _race_prediction(
    acts: Sequence[Activity], tz: tzinfo, distance_m: float, as_of: date
) -> float | None:
    window = [
        (a.id, a.start_time, a.best_efforts)
        for a in acts
        if 0 <= (as_of - local_date(a, tz)).days < RACE_VDOT_WINDOW_DAYS
    ]
    vdot, _ = best_vdot(window)
    return time_for_vdot(vdot, distance_m) if vdot else None


def goal_progress(goal: Goal, acts: Sequence[Activity], tz: tzinfo) -> dict[str, Any]:
    today = datetime.now(tz).date()
    start, end = period_bounds(goal, today)
    total_days = (end - start).days + 1
    as_of = min(max(today, start), end)
    elapsed_days = max((as_of - start).days + 1, 0) if today >= start else 0
    elapsed_frac = min(elapsed_days / total_days, 1.0) if total_days > 0 else 1.0
    days_left = max((end - today).days, 0)

    if goal.goal_type == "race_time":
        distance = goal.race_distance_m or 5000.0
        history = []
        # weekly prediction history over the last 12 weeks
        for k in range(11, -1, -1):
            d = today - timedelta(weeks=k)
            pred = _race_prediction(acts, tz, distance, d)
            if pred is not None:
                history.append({"date": d, "value": round(pred, 1)})
        current = _race_prediction(acts, tz, distance, today)
        if current is None:
            status, pct = "no_data", 0.0
        else:
            pct = min(goal.target_value / current * 100.0, 100.0)
            if current <= goal.target_value:
                status = "achieved"
            elif current <= goal.target_value * 1.03:
                status = "on_track"
            elif current <= goal.target_value * 1.08:
                status = "behind"
            else:
                status = "at_risk"
        return {
            "period_start": start,
            "period_end": end,
            "current_value": round(current, 1) if current else None,
            "target_value": goal.target_value,
            "expected_value": None,
            "projected_value": None,
            "pct": round(pct, 1),
            "status": status,
            "days_left": days_left,
            "history": history,
        }

    per_day: dict[date, float] = defaultdict(float)
    for a in acts:
        d = local_date(a, tz)
        if start <= d <= end:
            per_day[d] += _metric(a, goal.goal_type)
    current = sum(per_day.values())
    cumulative = 0.0
    history = []
    d = start
    while d <= min(end, today):
        cumulative += per_day.get(d, 0.0)
        history.append({"date": d, "value": round(cumulative, 1)})
        d += timedelta(days=1)

    expected = goal.target_value * elapsed_frac
    projected = current / elapsed_frac if elapsed_frac >= 0.05 else None
    pct = current / goal.target_value * 100.0
    if current >= goal.target_value:
        status = "achieved"
    elif today < start:
        status = "on_track"
    elif current >= expected * 0.95 or (
        projected is not None and projected >= goal.target_value
    ):
        status = "on_track"
    elif projected is not None and projected >= goal.target_value * 0.8:
        status = "behind"
    else:
        status = "at_risk"
    return {
        "period_start": start,
        "period_end": end,
        "current_value": round(current, 1),
        "target_value": goal.target_value,
        "expected_value": round(expected, 1),
        "projected_value": round(projected, 1) if projected is not None else None,
        "pct": round(pct, 1),
        "status": status,
        "days_left": days_left,
        "history": history,
    }


def goals_with_progress(
    session: Session, goals: Sequence[Goal], scope: Any, tz: tzinfo
) -> list[dict[str, Any]]:
    if not goals:
        return []
    acts = load_activities(session, scope)
    return [{**g.model_dump(), "progress": goal_progress(g, acts, tz)} for g in goals]
