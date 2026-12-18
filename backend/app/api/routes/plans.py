import uuid
from collections.abc import Callable, Generator, Iterator
from dataclasses import dataclass
from datetime import date, datetime
from typing import Annotated, Any, cast

from fastapi import APIRouter, Depends, HTTPException, Response
from fastapi.sse import EventSourceResponse, ServerSentEvent
from sqlmodel import Session, col

from app.ai.client import provider_name
from app.api.deps import ScopeDep, SessionDep, TimezoneDep
from app.api.routes.coach import get_ai_client, require_ai
from app.core.config import settings
from app.core.db import engine as db_engine
from app.models import (
    Goal,
    Message,
    PlanCreate,
    PlanDetail,
    PlanJob,
    PlanJobKind,
    PlanJobPublic,
    PlanJobState,
    PlanRegenerateIn,
    PlanReviewIn,
    PlanRevision,
    PlansPublic,
    PlanStatusPublic,
    PlanUpdate,
    PlanWeek,
    TrainingPlan,
    get_datetime_utc,
)
from app.plans import context, engine, garmin, service
from app.plans.engine import CreateSpec, PlanEvent
from app.plans.rules import MAX_WEEKS, MIN_WEEKS, monday, weeks_from_json
from app.services.scope import TenantScope
from app.services.thresholds import get_profile

router = APIRouter(prefix="/plans", tags=["plans"])


def _job_public(job: PlanJob) -> PlanJobPublic:
    return PlanJobPublic(
        id=job.id,
        kind=cast(PlanJobKind, job.kind),
        status=cast(PlanJobState, job.status),
        stage=job.stage,
        weeks_done=job.weeks_done,
        weeks_total=job.weeks_total,
        plan_id=job.plan_id,
        error=job.error,
        created_at=job.created_at,
    )


def _get_plan(session: Session, scope: TenantScope, id: uuid.UUID) -> TrainingPlan:
    plan = scope.get(session, TrainingPlan, id)
    if plan is None:
        raise HTTPException(status_code=404, detail="Plan not found")
    return plan


def _reserve(
    session: Session, scope: TenantScope, kind: str, plan_id: uuid.UUID | None = None
) -> PlanJob:
    """Quota and one-job-at-a-time checks, then the job row (HTTP errors only)."""
    require_ai()
    if service.jobs_today(session, scope.user_id) >= settings.PLAN_DAILY_GENERATIONS:
        raise HTTPException(
            status_code=429,
            detail=(
                f"Daily limit reached ({settings.PLAN_DAILY_GENERATIONS} plan"
                " generations and reviews per 24 h). Try again later."
            ),
        )
    if service.running_job(session, scope.user_id) is not None:
        raise HTTPException(
            status_code=409, detail="A plan is already being prepared: wait for it"
        )
    job = PlanJob(
        tenant_id=scope.tenant_id, user_id=scope.user_id, kind=kind, plan_id=plan_id
    )
    session.add(job)
    session.commit()
    session.refresh(job)
    return job


Work = Callable[[Session, PlanJob], Generator[PlanEvent, None, uuid.UUID]]


@dataclass
class PreparedJob:
    """A validated, reserved job. Built in a dependency, so every HTTP error
    (404/409/422/429/503) is sent before the event stream starts."""

    job: PlanJob
    work: Work


def _stream(prepared: PreparedJob) -> Iterator[ServerSentEvent]:
    job = prepared.job
    events = engine.start_job(
        job_id=job.id, session_factory=lambda: Session(db_engine), work=prepared.work
    )
    yield ServerSentEvent(data={"job_id": str(job.id)}, event="start")
    for ev in engine.drain(events):
        yield ServerSentEvent(data=ev.data, event=ev.event)


@router.get("/status", response_model=PlanStatusPublic)
def read_status(session: SessionDep, scope: ScopeDep) -> Any:
    """Whether AI planning is available, the daily quota and any running job."""
    job = service.running_job(session, scope.user_id)
    return PlanStatusPublic(
        enabled=settings.ai_enabled,
        provider=provider_name() if settings.ai_enabled else None,
        model=settings.AI_MODEL if settings.ai_enabled else None,
        daily_limit=settings.PLAN_DAILY_GENERATIONS,
        used_today=service.jobs_today(session, scope.user_id),
        running_job=_job_public(job) if job else None,
    )


@router.get("/", response_model=PlansPublic)
def read_plans(session: SessionDep, scope: ScopeDep) -> Any:
    """Plans, the active one first."""
    plans = session.exec(
        scope.select(TrainingPlan).order_by(
            col(TrainingPlan.status), col(TrainingPlan.created_at).desc()
        )
    ).all()
    return PlansPublic(data=[service.summary(p) for p in plans], count=len(plans))


@router.get("/jobs/{job_id}", response_model=PlanJobPublic)
def read_job(session: SessionDep, scope: ScopeDep, job_id: uuid.UUID) -> Any:
    """Progress of a plan generation or review (for a page that reconnects)."""
    job = scope.get(session, PlanJob, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    return _job_public(job)


@router.get("/{id}", response_model=PlanDetail)
def read_plan(
    session: SessionDep, scope: ScopeDep, tz: TimezoneDep, id: uuid.UUID
) -> Any:
    """The plan's calendar with what was actually run, and any pending proposal."""
    return service.plan_detail(session, scope, _get_plan(session, scope, id), tz)


def prepare_create(
    session: SessionDep,
    scope: ScopeDep,
    tz: TimezoneDep,
    plan_in: PlanCreate,
    client: Annotated[Any, Depends(get_ai_client)],
) -> PreparedJob:
    require_ai()
    today = datetime.now(tz).date()
    profile = get_profile(session, scope)
    if profile is None or not profile.weight_kg or not profile.height_cm:
        raise HTTPException(
            status_code=422,
            detail="Add your weight and height to your athlete profile first",
        )
    if plan_in.goal_id is not None:
        goal = scope.get(session, Goal, plan_in.goal_id)
        if goal is None:
            raise HTTPException(status_code=404, detail="Goal not found")
        if (
            goal.goal_type != "race_time"
            or not goal.race_distance_m
            or not goal.end_date
        ):
            raise HTTPException(
                status_code=422, detail="A plan needs a race goal with a date"
            )
        race_name, distance = goal.title, goal.race_distance_m
        race_date, target = goal.end_date, goal.target_value
    else:
        assert plan_in.race is not None
        race_name, distance = plan_in.race.name, plan_in.race.distance_m
        race_date, target = plan_in.race.date, plan_in.race.target_time_s
    weeks = (monday(race_date) - monday(today)).days // 7 + 1
    if race_date <= today or not MIN_WEEKS <= weeks <= MAX_WEEKS:
        raise HTTPException(
            status_code=422,
            detail=(
                f"The race must be between {MIN_WEEKS} and {MAX_WEEKS} weeks away"
                f" (it is {max(weeks, 0)} weeks away)"
            ),
        )
    spec = CreateSpec(
        goal_id=plan_in.goal_id,
        race_name=race_name,
        race_distance_m=distance,
        race_date=race_date,
        target_time_s=target,
        run_days=sorted(plan_in.run_days),
        long_run_day=plan_in.long_run_day,
        ambition=plan_in.ambition,
        notes=(plan_in.notes or "").strip() or None,
        language=plan_in.language,
        start_date=today,
    )
    job = _reserve(session, scope, "create")

    def work(s: Session, j: PlanJob) -> Generator[PlanEvent, None, uuid.UUID]:
        return engine.create_plan(
            client=client, session=s, scope=scope, tz=tz, job=j, spec=spec
        )

    return PreparedJob(job, work)


@router.post("/", response_class=EventSourceResponse)
def create_plan(
    prepared: Annotated[PreparedJob, Depends(prepare_create)],
) -> Iterator[ServerSentEvent]:
    """Generate a training plan for a race goal (Server-Sent Events).

    Events: `start` (job id), `status` (stage), `progress` (weeks written),
    then `done` (plan id) or `error`. The plan is saved even if the client
    disconnects; poll `GET /plans/jobs/{job_id}`.
    """
    yield from _stream(prepared)


def _check_open(plan: TrainingPlan, tz: Any) -> None:
    if plan.status != "active":
        raise HTTPException(status_code=409, detail="This plan is archived")
    if datetime.now(tz).date() > plan.race_date:
        raise HTTPException(status_code=409, detail="This plan is over")


def prepare_review(
    session: SessionDep,
    scope: ScopeDep,
    tz: TimezoneDep,
    id: uuid.UUID,
    review_in: PlanReviewIn,
    client: Annotated[Any, Depends(get_ai_client)],
) -> PreparedJob:
    require_ai()
    plan = _get_plan(session, scope, id)
    _check_open(plan, tz)
    job = _reserve(session, scope, "review", plan.id)
    plan_id, note = plan.id, (review_in.note or "").strip() or None

    def work(s: Session, j: PlanJob) -> Generator[PlanEvent, None, uuid.UUID]:
        p = s.get(TrainingPlan, plan_id)
        assert p is not None
        return engine.review_plan(
            client=client, session=s, scope=scope, tz=tz, job=j, plan=p, note=note
        )

    return PreparedJob(job, work)


@router.post("/{id}/review", response_class=EventSourceResponse)
def review_plan(
    prepared: Annotated[PreparedJob, Depends(prepare_review)],
) -> Iterator[ServerSentEvent]:
    """Weekly review: compare the last week with the plan and propose changes.

    The result is a proposal (`proposal` in the plan) to accept or reject.
    Same events as plan creation.
    """
    yield from _stream(prepared)


def prepare_regenerate(
    session: SessionDep,
    scope: ScopeDep,
    tz: TimezoneDep,
    id: uuid.UUID,
    regen_in: PlanRegenerateIn,
    client: Annotated[Any, Depends(get_ai_client)],
) -> PreparedJob:
    require_ai()
    plan = _get_plan(session, scope, id)
    _check_open(plan, tz)
    run_days = sorted(regen_in.run_days) if regen_in.run_days else plan.run_days
    fields = regen_in.model_fields_set
    long_day = regen_in.long_run_day if "long_run_day" in fields else plan.long_run_day
    if long_day is not None and long_day not in run_days:
        raise HTTPException(
            status_code=422, detail="The long-run day must be one of the running days"
        )
    notes = (regen_in.notes or "").strip() or None if "notes" in fields else plan.notes
    ambition = regen_in.ambition or plan.ambition
    job = _reserve(session, scope, "regenerate", plan.id)
    plan_id = plan.id

    def work(s: Session, j: PlanJob) -> Generator[PlanEvent, None, uuid.UUID]:
        p = s.get(TrainingPlan, plan_id)
        assert p is not None
        p.run_days, p.days_per_week = run_days, len(run_days)
        p.long_run_day, p.notes, p.ambition = long_day, notes, ambition
        s.add(p)
        return engine.review_plan(
            client=client,
            session=s,
            scope=scope,
            tz=tz,
            job=j,
            plan=p,
            note=None,
            regenerate=True,
        )

    return PreparedJob(job, work)


@router.post("/{id}/regenerate", response_class=EventSourceResponse)
def regenerate_plan(
    prepared: Annotated[PreparedJob, Depends(prepare_regenerate)],
) -> Iterator[ServerSentEvent]:
    """Rebuild the rest of the plan, e.g. after changing the running days.

    Days already past are kept; the new calendar applies straight away.
    Same events as plan creation.
    """
    yield from _stream(prepared)


def _get_revision(
    session: Session, plan: TrainingPlan, revision_id: uuid.UUID
) -> PlanRevision:
    rev = session.get(PlanRevision, revision_id)
    if rev is None or rev.plan_id != plan.id:
        raise HTTPException(status_code=404, detail="Revision not found")
    if rev.status != "proposed":
        raise HTTPException(status_code=409, detail="This proposal was already handled")
    return rev


@router.post("/{id}/revisions/{revision_id}/accept", response_model=PlanDetail)
def accept_revision(
    session: SessionDep,
    scope: ScopeDep,
    tz: TimezoneDep,
    id: uuid.UUID,
    revision_id: uuid.UUID,
) -> Any:
    """Apply a weekly-review proposal (days already past stay as they were)."""
    plan = _get_plan(session, scope, id)
    rev = _get_revision(session, plan, revision_id)
    speed = context.easy_speed(context.load_records(session, scope, tz))
    engine.apply_revision(
        session,
        plan,
        rev,
        datetime.now(tz).date(),
        speed or service.DEFAULT_EASY_SPEED,
    )
    session.commit()
    return service.plan_detail(session, scope, plan, tz)


@router.post("/{id}/revisions/{revision_id}/reject", response_model=PlanDetail)
def reject_revision(
    session: SessionDep,
    scope: ScopeDep,
    tz: TimezoneDep,
    id: uuid.UUID,
    revision_id: uuid.UUID,
) -> Any:
    """Keep the plan as it is."""
    plan = _get_plan(session, scope, id)
    rev = _get_revision(session, plan, revision_id)
    rev.status = "rejected"
    session.add(rev)
    session.commit()
    return service.plan_detail(session, scope, plan, tz)


@router.patch("/{id}", response_model=PlanDetail)
def update_plan(
    session: SessionDep,
    scope: ScopeDep,
    tz: TimezoneDep,
    id: uuid.UUID,
    plan_in: PlanUpdate,
) -> Any:
    """Rename, archive or re-activate a plan (one active plan at a time)."""
    plan = _get_plan(session, scope, id)
    if plan_in.title is not None:
        plan.title = plan_in.title.strip()
    if plan_in.status == "active" and plan.status != "active":
        for other in session.exec(
            scope.select(TrainingPlan).where(TrainingPlan.status == "active")
        ).all():
            other.status = "archived"
            session.add(other)
    if plan_in.status is not None:
        plan.status = plan_in.status
    plan.updated_at = get_datetime_utc()
    session.add(plan)
    session.commit()
    session.refresh(plan)
    return service.plan_detail(session, scope, plan, tz)


def _active_weeks(session: Session, plan: TrainingPlan) -> list[PlanWeek]:
    return weeks_from_json(service.active_revision(session, plan).weeks)


def _attachment(content: bytes, media_type: str, name: str) -> Response:
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )


@router.get(
    "/{id}/workouts/{day}/fit",
    response_class=Response,
    responses={200: {"content": {"application/vnd.ant.fit": {}}}},
)
def download_workout_fit(
    session: SessionDep, scope: ScopeDep, id: uuid.UUID, day: date
) -> Response:
    """The day's workout as a Garmin FIT workout file.

    Copy it to the watch over USB, into GARMIN/NewFiles.
    """
    plan = _get_plan(session, scope, id)
    for week in _active_weeks(session, plan):
        for w in week.workouts:
            if w.date == day:
                return _attachment(
                    garmin.encode_workout(w),
                    "application/vnd.ant.fit",
                    garmin.filename(w),
                )
    raise HTTPException(status_code=404, detail="No workout on this day")


@router.get(
    "/{id}/weeks/{index}/fit",
    response_class=Response,
    responses={200: {"content": {"application/zip": {}}}},
)
def download_week_fit(
    session: SessionDep, scope: ScopeDep, id: uuid.UUID, index: int
) -> Response:
    """A week's workouts as Garmin FIT workout files, in a zip archive."""
    plan = _get_plan(session, scope, id)
    week = next((w for w in _active_weeks(session, plan) if w.index == index), None)
    if week is None or not week.workouts:
        raise HTTPException(status_code=404, detail="No workouts in this week")
    return _attachment(
        garmin.encode_zip(week.workouts),
        "application/zip",
        f"week-{index}-{week.start_date.isoformat()}.zip",
    )


@router.delete("/{id}")
def delete_plan(session: SessionDep, scope: ScopeDep, id: uuid.UUID) -> Message:
    """Delete a plan and its history (the race goal stays)."""
    plan = _get_plan(session, scope, id)
    session.delete(plan)
    session.commit()
    return Message(message="Plan deleted")
