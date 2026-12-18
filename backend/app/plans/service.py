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
    PlanPartnerPublic,
    PlanPartnerStatus,
    PlanProposal,
    PlanRevision,
    PlanRevisionKind,
    PlanRevisionPublic,
    PlanRevisionStatus,
    PlanRole,
    PlanStatus,
    PlanSummary,
    PlanWeek,
    PlanWeekView,
    PlanWorkoutStatus,
    PlanWorkoutView,
    TrainingPlan,
    User,
    get_datetime_utc,
)
from app.plans import pair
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


def running_plan_job(session: Session, plan_id: uuid.UUID) -> PlanJob | None:
    """A job on this plan by anyone (a shared plan has two athletes)."""
    return session.exec(
        select(PlanJob).where(
            PlanJob.plan_id == plan_id,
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


def summary(plan: TrainingPlan, role: PlanRole = "owner") -> PlanSummary:
    return PlanSummary(
        role=role,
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


def _status(ran: bool, day: date, today: date) -> PlanWorkoutStatus:
    if ran:
        return "done"
    if day < today:
        return "missed"
    return "today" if day == today else "upcoming"


def _sessions(
    weeks: list[PlanWeek], days_run: set[date], today: date, since: date | None = None
) -> tuple[int, int]:
    """Planned sessions so far (from ``since``) and how many were run."""
    planned = done = 0
    for week in weeks:
        for w in week.workouts:
            if since is not None and w.date < since:
                continue
            ran = w.date in days_run
            if w.date < today or ran:
                planned += 1
                done += 1 if ran else 0
    return planned, done


def calendar(
    weeks: list[PlanWeek],
    acts: list[Activity],
    tz: tzinfo,
    today: date,
    *,
    partner_days: set[date] | None = None,
    pace_factor: float | None = None,
) -> tuple[list[PlanWeekView], PlanCompliance]:
    """The weeks with the viewer's runs; on a shared plan, also whether the
    partner ran each session (``partner_days``: the days they ran)."""
    by_day: dict[date, list[Activity]] = defaultdict(list)
    for a in acts:
        by_day[analytics.local_date(a, tz)].append(a)
    views: list[PlanWeekView] = []
    planned_sessions, done_sessions = _sessions(weeks, set(by_day), today)
    planned_km = 0.0
    for week in weeks:
        end = week.start_date + timedelta(days=6)
        workouts: list[PlanWorkoutView] = []
        for w in week.workouts:
            ran = by_day.get(w.date, [])
            if w.date < today or ran:
                planned_km += workout_km(w, DEFAULT_EASY_SPEED)
            workouts.append(
                PlanWorkoutView(
                    **pair.own_paces(w, pace_factor).model_dump(),
                    status=_status(bool(ran), w.date, today),
                    activities=[_ref(a) for a in ran],
                    partner_status=(
                        _status(w.date in partner_days, w.date, today)
                        if partner_days is not None
                        else None
                    ),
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


def viewer_paces(
    session: Session,
    scope: TenantScope,
    plan: TrainingPlan,
    revision: PlanRevision,
    tz: tzinfo,
) -> float | None:
    """The factor turning the revision's quality paces into the viewer's."""
    if revision.pace_user_id is None:
        return None
    people = pair.members(session, plan)
    viewer = next((m for m in people if m.user_id == scope.user_id), None)
    if viewer is None:
        return None
    return pair.pace_factor(
        session, revision.pace_user_id, viewer, people, tz, plan.race_distance_m
    )


def _partner(
    session: Session,
    scope: TenantScope,
    plan: TrainingPlan,
    weeks: list[PlanWeek],
    tz: tzinfo,
    today: date,
) -> tuple[PlanPartnerPublic | None, set[date] | None]:
    """The other person on the plan, and the days they ran (once active)."""
    if plan.partner_user_id is None or plan.partner_status is None:
        return None, None
    status = cast(PlanPartnerStatus, plan.partner_status)
    if scope.user_id == plan.user_id:
        other = session.get(User, plan.partner_user_id)
        role: PlanRole = "partner"
        since = plan.partner_since
    else:
        other = session.get(User, plan.user_id)
        role, since = "owner", None
    info = PlanPartnerPublic(name=pair.display_name(other), status=status, role=role)
    if status != "active" or other is None or other.tenant_id is None:
        return info, None
    other_scope = TenantScope(tenant_id=other.tenant_id, user_id=other.id)
    start = weeks[0].start_date if weeks else plan.start_date
    days = {
        analytics.local_date(a, tz)
        for a in activities_between(session, other_scope, tz, start, plan.race_date)
    }
    info.planned_sessions, info.done_sessions = _sessions(weeks, days, today, since)
    return info, days


def plan_detail(
    session: Session, scope: TenantScope, plan: TrainingPlan, tz: tzinfo
) -> PlanDetail:
    """The plan as ``scope`` (its owner, or the partner) sees it."""
    today = datetime.now(tz).date()
    active = active_revision(session, plan)
    weeks = weeks_from_json(active.weeks)
    start = weeks[0].start_date if weeks else plan.start_date
    acts = activities_between(session, scope, tz, start, plan.race_date)
    partner, partner_days = _partner(session, scope, plan, weeks, tz, today)
    factor = viewer_paces(session, scope, plan, active, tz)
    views, compliance = calendar(
        weeks, acts, tz, today, partner_days=partner_days, pace_factor=factor
    )
    pending = proposal(session, plan)
    role: PlanRole = "owner" if scope.user_id == plan.user_id else "partner"
    history = session.exec(
        select(PlanRevision)
        .where(PlanRevision.plan_id == plan.id)
        .order_by(col(PlanRevision.number).desc())
    ).all()
    if role == "partner":
        # What was written for the owner alone (their body metrics, notes)
        # stays theirs: the partner sees the plan from the day they joined
        first = plan.partner_first_revision
        history = [r for r in history if first is not None and r.number >= first]
    return PlanDetail(
        **summary(plan, role).model_dump(),
        days_per_week=plan.days_per_week,
        ambition=cast(PlanAmbition, plan.ambition),
        run_days=plan.run_days,
        long_run_day=plan.long_run_day,
        notes=plan.notes,
        language=plan.language,
        summary=plan.summary,
        weeks=views,
        active_revision=_revision(active),
        proposal=_proposal(session, scope, plan, weeks, pending, partner, tz, today)
        if pending
        else None,
        history=[_revision(r) for r in history],
        compliance=compliance,
        review_due_week=review_due_week(plan, today, pending is not None),
        predicted_time_s=predicted_time(session, scope, tz, plan.race_distance_m),
        partner=partner,
        pace_factor=factor,
    )


def _proposal(
    session: Session,
    scope: TenantScope,
    plan: TrainingPlan,
    weeks: list[PlanWeek],
    pending: PlanRevision,
    partner: PlanPartnerPublic | None,
    tz: tzinfo,
    today: date,
) -> PlanProposal:
    factor = viewer_paces(session, scope, plan, pending, tz)
    diff = diff_weeks(weeks, weeks_from_json(pending.weeks), today)
    for change in diff:
        for side in ("before", "after"):
            w = getattr(change, side)
            if w is not None:
                setattr(change, side, pair.own_paces(w, factor))
    approvals = set(pending.approvals or [])
    mine = str(scope.user_id) in approvals
    others_pending = (
        partner is not None
        and partner.status == "active"
        and len(approvals - {str(scope.user_id)}) == 0
    )
    return PlanProposal(
        **_revision(pending).model_dump(),
        diff=diff,
        approved_by_me=mine,
        approved_by_partner=bool(approvals - {str(scope.user_id)}),
        waiting_for=partner.name if partner and mine and others_pending else None,
    )
