"""Plan views (calendar with what was actually run), reviews due, quotas."""

from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import date, datetime, timedelta, tzinfo
from typing import cast

from sqlmodel import Session, col, func, select

from app.models import (
    Activity,
    PlanActivityRef,
    PlanAmbition,
    PlanCompliance,
    PlanDetail,
    PlanJob,
    PlanProposal,
    PlanRevision,
    PlanRevisionKind,
    PlanRevisionPublic,
    PlanRevisionStatus,
    PlanStatus,
    PlanSummary,
    PlanWeek,
    PlanWeekView,
    PlanWorkoutStatus,
    PlanWorkoutView,
    TrainingPlan,
    get_datetime_utc,
)
from app.plans.context import activities_between, predicted_time
from app.plans.rules import diff_weeks, monday, weeks_from_json, workout_km
from app.services import analytics
from app.services.scope import TenantScope

JOB_TIMEOUT = timedelta(minutes=10)
DEFAULT_EASY_SPEED = 2.8


def active_revision(session: Session, plan: TrainingPlan) -> PlanRevision:
    rev = session.exec(
        select(PlanRevision)
        .where(PlanRevision.plan_id == plan.id, PlanRevision.status == "active")
        .order_by(col(PlanRevision.number).desc())
    ).first()
    assert rev is not None, "a plan always has an active revision"
    return rev


def proposal(session: Session, plan: TrainingPlan) -> PlanRevision | None:
    return session.exec(
        select(PlanRevision)
        .where(PlanRevision.plan_id == plan.id, PlanRevision.status == "proposed")
        .order_by(col(PlanRevision.number).desc())
    ).first()


def next_number(session: Session, plan: TrainingPlan) -> int:
    last = session.exec(
        select(func.max(PlanRevision.number)).where(PlanRevision.plan_id == plan.id)
    ).one()
    return (last or 0) + 1


def review_due_week(plan: TrainingPlan, today: date, has_proposal: bool) -> date | None:
    """Monday of the last complete week, if it has not been reviewed yet."""
    if plan.status != "active" or has_proposal or today > plan.race_date:
        return None
    last_week = monday(today) - timedelta(weeks=1)
    if last_week < monday(plan.start_date):
        return None
    if plan.last_review_week is not None and plan.last_review_week >= last_week:
        return None
    return last_week


def jobs_today(session: Session, user_id: uuid.UUID) -> int:
    return session.exec(
        select(func.count())
        .select_from(PlanJob)
        .where(
            PlanJob.user_id == user_id,
            PlanJob.created_at >= get_datetime_utc() - timedelta(hours=24),
        )
    ).one()


def running_job(session: Session, user_id: uuid.UUID) -> PlanJob | None:
    return session.exec(
        select(PlanJob).where(
            PlanJob.user_id == user_id,
            PlanJob.status == "running",
            PlanJob.created_at >= get_datetime_utc() - JOB_TIMEOUT,
        )
    ).first()


def _ref(a: Activity) -> PlanActivityRef:
    return PlanActivityRef(
        id=a.id,
        name=a.name,
        workout_type=a.workout_type,
        distance_m=a.distance_m or 0,
        moving_time_s=a.moving_time_s or 0,
    )


def _revision(rev: PlanRevision) -> PlanRevisionPublic:
    return PlanRevisionPublic(
        id=rev.id,
        number=rev.number,
        kind=cast(PlanRevisionKind, rev.kind),
        status=cast(PlanRevisionStatus, rev.status),
        summary=rev.summary,
        changes=rev.changes or [],
        warnings=rev.warnings or [],
        review_week_start=rev.review_week_start,
        athlete_note=rev.athlete_note,
        model=rev.model,
        created_at=rev.created_at,
    )


def summary(plan: TrainingPlan) -> PlanSummary:
    return PlanSummary(
        id=plan.id,
        title=plan.title,
        status=cast(PlanStatus, plan.status),
        goal_id=plan.goal_id,
        race_name=plan.race_name,
        race_distance_m=plan.race_distance_m,
        race_date=plan.race_date,
        target_time_s=plan.target_time_s,
        start_date=plan.start_date,
        created_at=plan.created_at,
    )


def calendar(
    weeks: list[PlanWeek], acts: list[Activity], tz: tzinfo, today: date
) -> tuple[list[PlanWeekView], PlanCompliance]:
    by_day: dict[date, list[Activity]] = defaultdict(list)
    for a in acts:
        by_day[analytics.local_date(a, tz)].append(a)
    views: list[PlanWeekView] = []
    planned_sessions = done_sessions = 0
    planned_km = 0.0
    for week in weeks:
        end = week.start_date + timedelta(days=6)
        workouts: list[PlanWorkoutView] = []
        for w in week.workouts:
            ran = by_day.get(w.date, [])
            status: PlanWorkoutStatus
            if ran:
                status = "done"
            elif w.date < today:
                status = "missed"
            elif w.date == today:
                status = "today"
            else:
                status = "upcoming"
            if w.date < today or ran:
                planned_sessions += 1
                planned_km += workout_km(w, DEFAULT_EASY_SPEED)
                done_sessions += 1 if ran else 0
            workouts.append(
                PlanWorkoutView(
                    **w.model_dump(), status=status, activities=[_ref(a) for a in ran]
                )
            )
        planned_days = {w.date for w in week.workouts}
        week_acts = [
            a
            for d in range(7)
            for a in by_day.get(week.start_date + timedelta(days=d), [])
        ]
        views.append(
            PlanWeekView(
                index=week.index,
                start_date=week.start_date,
                end_date=end,
                phase=week.phase,
                focus=week.focus,
                planned_km=week.planned_km,
                actual_km=round(sum(a.distance_m or 0 for a in week_acts) / 1000, 1),
                is_current=week.start_date <= today <= end,
                workouts=workouts,
                extra_activities=[
                    _ref(a)
                    for a in week_acts
                    if analytics.local_date(a, tz) not in planned_days
                ],
            )
        )
    actual_km = sum(
        (a.distance_m or 0) / 1000 for a in acts if analytics.local_date(a, tz) <= today
    )
    return views, PlanCompliance(
        planned_sessions=planned_sessions,
        done_sessions=done_sessions,
        planned_km=round(planned_km, 1),
        actual_km=round(actual_km, 1),
    )


def plan_detail(
    session: Session, scope: TenantScope, plan: TrainingPlan, tz: tzinfo
) -> PlanDetail:
    today = datetime.now(tz).date()
    active = active_revision(session, plan)
    weeks = weeks_from_json(active.weeks)
    start = weeks[0].start_date if weeks else plan.start_date
    acts = activities_between(session, scope, tz, start, plan.race_date)
    views, compliance = calendar(weeks, acts, tz, today)
    pending = proposal(session, plan)
    history = session.exec(
        select(PlanRevision)
        .where(PlanRevision.plan_id == plan.id)
        .order_by(col(PlanRevision.number).desc())
    ).all()
    return PlanDetail(
        **summary(plan).model_dump(),
        days_per_week=plan.days_per_week,
        ambition=cast(PlanAmbition, plan.ambition),
        run_days=plan.run_days,
        long_run_day=plan.long_run_day,
        notes=plan.notes,
        language=plan.language,
        summary=plan.summary,
        weeks=views,
        active_revision=_revision(active),
        proposal=(
            PlanProposal(
                **_revision(pending).model_dump(),
                diff=diff_weeks(weeks, weeks_from_json(pending.weeks), today),
            )
            if pending
            else None
        ),
        history=[_revision(r) for r in history],
        compliance=compliance,
        review_due_week=review_due_week(plan, today, pending is not None),
        predicted_time_s=predicted_time(session, scope, tz, plan.race_distance_m),
    )
