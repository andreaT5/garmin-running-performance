"""Training-plan generation, weekly reviews and regeneration.

Each request is a :class:`PlanJob` run in a background thread, so a plan is
still saved if the browser goes away; progress is streamed to the page that
started it (Server-Sent Events) and kept on the job row for anyone polling.

The model gets the athlete's data plus the guard rails computed in
``rules``; its JSON is validated, checked against the rules and sent back
with the list of problems (at most twice) before anything is saved.
"""

from __future__ import annotations

import json
import logging
import queue
import re
import threading
import uuid
from collections.abc import Callable, Generator, Iterator
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, tzinfo
from typing import Any, cast

from pydantic import BaseModel, ValidationError
from sqlmodel import Session

from app.ai.client import (
    JSON_SCHEMA,
    REASONING,
    STREAM_USAGE,
    Usage,
    friendly_error,
    json_response_format,
    stream_chat,
)
from app.core.config import settings
from app.models import (
    Goal,
    PlanJob,
    PlanRevision,
    TrainingPlan,
    get_datetime_utc,
)
from app.plans import context
from app.plans.prompt import PLAN_SYSTEM_PROMPT, REVIEW_SYSTEM_PROMPT
from app.plans.rules import (
    DAY_NAMES,
    PLAN_SCHEMA,
    REVIEW_SCHEMA,
    Ambition,
    Check,
    Guidance,
    PlanDraft,
    ReviewDraft,
    build_guidance,
    check_weeks,
    finalize,
    merge_from,
    monday,
    weeks_from_json,
    weeks_to_json,
    workout_km,
)
from app.plans.service import active_revision, next_number, proposal
from app.services import analytics
from app.services.scope import TenantScope
from app.services.thresholds import get_profile

logger = logging.getLogger(__name__)

MAX_ATTEMPTS = 3
_WEEK_KEY = re.compile(r'"week"\s*:')


class PlanError(Exception):
    """A failure with a message fit for the athlete."""


@dataclass
class PlanEvent:
    event: str  # status | progress | done | error
    data: dict[str, Any] = field(default_factory=dict)


@dataclass
class CreateSpec:
    goal_id: uuid.UUID | None
    race_name: str
    race_distance_m: float
    race_date: date
    target_time_s: float | None
    run_days: list[int]
    long_run_day: int | None
    notes: str | None
    language: str
    start_date: date
    ambition: Ambition = "balanced"


STAGES = {
    "reading": "Reading your training history",
    "designing": "Designing your plan",
    "reviewing": "Reviewing your week",
    "thinking": "Thinking it through",
    "fixing": "Checking and fixing the plan",
    "saving": "Saving",
}


def _status(stage: str, **extra: Any) -> PlanEvent:
    return PlanEvent("status", {"stage": stage, "message": STAGES[stage], **extra})


# ---------------------------------------------------------------------------
# Asking the model
# ---------------------------------------------------------------------------


def _parse_json(text: str) -> Any:
    text = text.strip()
    if text.startswith("```"):
        text = text.strip("`")
        text = text[text.find("{") :]
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("no JSON object found")
    return json.loads(text[start : end + 1])


def _validation_summary(exc: ValidationError) -> str:
    parts = []
    for err in exc.errors(include_url=False)[:12]:
        where = ".".join(str(p) for p in err["loc"])
        parts.append(f"{where}: {err['msg']}")
    return "; ".join(parts)


@dataclass
class Answer[DraftT: BaseModel]:
    draft: DraftT
    check: Check
    usage: Usage
    model: str | None


def _ask[DraftT: BaseModel](
    client: Any,
    messages: list[dict[str, Any]],
    *,
    name: str,
    schema: dict[str, Any],
    draft_type: type[DraftT],
    check: Callable[[DraftT], Check],
    weeks_total: int,
    first_stage: str,
) -> Generator[PlanEvent, None, Answer[DraftT]]:
    usage = Usage()
    model: str | None = None
    best: tuple[DraftT, Check] | None = None
    convo = list(messages)
    for attempt in range(MAX_ATTEMPTS):
        if attempt:
            yield _status("fixing", attempt=attempt + 1)
        else:
            yield _status(first_stage)
        params = {
            "model": settings.AI_MODEL,
            "messages": convo,
            "max_tokens": settings.AI_PLAN_MAX_TOKENS,
            "temperature": 0.3,
            "response_format": json_response_format(name, schema),
        }
        result = None
        tail = ""
        seen = 0
        for ev in stream_chat(
            client, params, features=[STREAM_USAGE, REASONING, JSON_SCHEMA]
        ):
            if ev.kind == "thinking":
                yield _status("thinking")
            elif ev.kind == "text":
                # Count the weeks written so far (cheap: only the new text)
                window = tail + ev.text
                new = sum(1 for m in _WEEK_KEY.finditer(window) if m.end() > len(tail))
                tail = window[-16:]
                if new:
                    seen += new
                    yield PlanEvent(
                        "progress",
                        {"weeks_done": max(seen - 1, 0), "weeks_total": weeks_total},
                    )
            elif ev.completion is not None:
                result = ev.completion
        assert result is not None
        usage.input += result.usage.input
        usage.output += result.usage.output
        usage.cached += result.usage.cached
        model = result.model or settings.AI_MODEL
        if result.refused:
            raise PlanError("The AI service declined this request.")

        if result.truncated:
            feedback = (
                "Your answer was cut off before the end. Return the complete JSON"
                " again, with shorter descriptions (one or two sentences)."
            )
        else:
            try:
                draft = draft_type.model_validate(_parse_json(result.text))
            except ValidationError as exc:
                feedback = (
                    "The JSON did not match the required format ("
                    + _validation_summary(exc)
                    + "). Return the complete corrected JSON."
                )
            except ValueError:
                feedback = "That was not valid JSON. Return only the JSON object."
            else:
                checked = check(draft)
                best = (draft, checked)
                if not checked.issues:
                    break
                feedback = (
                    "Fix these problems and return the complete corrected JSON:\n- "
                    + "\n- ".join(checked.issues[:25])
                )
        if attempt < MAX_ATTEMPTS - 1:
            convo = [
                *messages,
                {"role": "assistant", "content": result.text or "{}"},
                {"role": "user", "content": feedback},
            ]
    if best is None:
        raise PlanError(
            "The AI service did not return a usable plan. Please try again."
        )
    draft, checked = best
    if checked.issues:
        finalize(checked)
    yield PlanEvent("progress", {"weeks_done": weeks_total, "weeks_total": weeks_total})
    return Answer(draft=draft, check=checked, usage=usage, model=model)


# ---------------------------------------------------------------------------
# Inputs shared by creation, review and regeneration
# ---------------------------------------------------------------------------


def _guidance(
    session: Session,
    scope: TenantScope,
    tz: tzinfo,
    *,
    start: date,
    race_date: date,
    race_distance_m: float,
    run_days: list[int],
    long_run_day: int | None,
    records: Any,
    ambition: Ambition = "balanced",
) -> Guidance:
    profile = get_profile(session, scope)
    return build_guidance(
        start=start,
        race_date=race_date,
        race_distance_m=race_distance_m,
        run_days=run_days,
        long_run_day=long_run_day,
        history=context.history_before(session, scope, tz, start),
        weight_kg=profile.weight_kg if profile else None,
        height_cm=profile.height_cm if profile else None,
        birth_year=profile.birth_year if profile else None,
        easy_speed_mps=context.easy_speed(records),
        ambition=ambition,
    )


def _plan_guidance(
    session: Session,
    scope: TenantScope,
    tz: tzinfo,
    plan: TrainingPlan,
    records: Any,
) -> Guidance:
    return _guidance(
        session,
        scope,
        tz,
        start=plan.start_date,
        race_date=plan.race_date,
        race_distance_m=plan.race_distance_m,
        run_days=plan.run_days,
        long_run_day=plan.long_run_day,
        records=records,
        ambition=cast(Ambition, plan.ambition),
    )


def _availability(
    run_days: list[int], long_run_day: int | None, notes: str | None
) -> dict[str, Any]:
    return {
        "run_days": [DAY_NAMES[d] for d in sorted(run_days)],
        "long_run_day": DAY_NAMES[long_run_day] if long_run_day is not None else None,
        "athlete_notes": notes,
    }


# ---------------------------------------------------------------------------
# The three jobs
# ---------------------------------------------------------------------------


def create_plan(
    *,
    client: Any,
    session: Session,
    scope: TenantScope,
    tz: tzinfo,
    job: PlanJob,
    spec: CreateSpec,
) -> Generator[PlanEvent, None, uuid.UUID]:
    yield _status("reading")
    records = context.load_records(session, scope, tz)
    g = _guidance(
        session,
        scope,
        tz,
        start=spec.start_date,
        race_date=spec.race_date,
        race_distance_m=spec.race_distance_m,
        run_days=spec.run_days,
        long_run_day=spec.long_run_day,
        records=records,
        ambition=spec.ambition,
    )
    predicted = context.predicted_time(session, scope, tz, spec.race_distance_m)
    payload = {
        "today": datetime.now(tz).date().isoformat(),
        "plan_start": spec.start_date.isoformat(),
        "race": context.race_block(
            name=spec.race_name,
            distance_m=spec.race_distance_m,
            race_date=spec.race_date,
            target_time_s=spec.target_time_s,
            predicted_s=predicted,
        ),
        "availability": _availability(spec.run_days, spec.long_run_day, spec.notes),
        "guidance": g.as_prompt(),
        "calendar": context.calendar_block(g),
        "athlete": context.athlete_block(session, scope, tz),
    }
    messages = [
        {"role": "system", "content": PLAN_SYSTEM_PROMPT},
        {"role": "user", "content": context.request_text(payload, spec.language)},
    ]
    answer = yield from _ask(
        client,
        messages,
        name="training_plan",
        schema=PLAN_SCHEMA,
        draft_type=PlanDraft,
        check=lambda d: check_weeks(d.weeks, g),
        weeks_total=g.weeks,
        first_stage="designing",
    )
    yield _status("saving")
    goal_id = spec.goal_id
    if goal_id is None:
        goal = Goal(
            tenant_id=scope.tenant_id,
            user_id=scope.user_id,
            title=spec.race_name,
            goal_type="race_time",
            period="custom",
            target_value=spec.target_time_s or 1,
            race_distance_m=spec.race_distance_m,
            start_date=spec.start_date,
            end_date=spec.race_date,
        )
        session.add(goal)
        session.flush()
        goal_id = goal.id
    # One active plan at a time
    for old in session.exec(
        scope.select(TrainingPlan).where(TrainingPlan.status == "active")
    ).all():
        old.status = "archived"
        session.add(old)
    plan = TrainingPlan(
        tenant_id=scope.tenant_id,
        user_id=scope.user_id,
        goal_id=goal_id,
        title=answer.draft.title.strip()[:200],
        race_name=spec.race_name,
        race_distance_m=spec.race_distance_m,
        race_date=spec.race_date,
        target_time_s=spec.target_time_s,
        start_date=spec.start_date,
        days_per_week=len(spec.run_days),
        run_days=sorted(spec.run_days),
        long_run_day=spec.long_run_day,
        ambition=spec.ambition,
        notes=spec.notes,
        language=spec.language,
        summary=answer.draft.summary.strip(),
    )
    session.add(plan)
    session.flush()
    session.add(
        PlanRevision(
            plan_id=plan.id,
            tenant_id=scope.tenant_id,
            user_id=scope.user_id,
            number=1,
            kind="initial",
            status="active",
            summary=plan.summary,
            warnings=answer.check.warnings,
            weeks=weeks_to_json(answer.check.weeks),
            model=answer.model,
            input_tokens=answer.usage.input,
            output_tokens=answer.usage.output,
        )
    )
    _account(job, answer)
    job.plan_id = plan.id
    return plan.id


def _rest_of_plan(
    session: Session,
    scope: TenantScope,
    tz: tzinfo,
    plan: TrainingPlan,
) -> tuple[date, int, list[Any], Any, Guidance]:
    today = datetime.now(tz).date()
    if today > plan.race_date:
        raise PlanError("This plan is over: the race date has passed.")
    active = active_revision(session, plan)
    weeks = weeks_from_json(active.weeks)
    current = next(
        (w.index for w in weeks if w.start_date <= today < w.start_date + timedelta(7)),
        weeks[0].index if weeks else 1,
    )
    records = context.load_records(session, scope, tz)
    g = _plan_guidance(session, scope, tz, plan, records)
    return today, current, weeks, records, g


def _previous_km(
    weeks: list[Any], acts: list[Any], tz: tzinfo, current: int, g: Guidance
) -> list[float]:
    """Volume each past week counts for in the progression check.

    What was actually run, but at least 70% of what was planned: a week with
    unrecorded runs should not force the plan back to zero.
    """
    out = []
    for w in weeks:
        if w.index >= current or w.start_date < g.start_date:
            continue
        ran = sum(
            (a.distance_m or 0) / 1000
            for a in acts
            if w.start_date <= analytics.local_date(a, tz) < w.start_date + timedelta(7)
        )
        out.append(max(ran, 0.7 * w.planned_km))
    return out


def _done_runs(
    weeks: list[Any], acts: list[Any], tz: tzinfo, today: date, g: Guidance
) -> list[tuple[date, float]]:
    """Runs before today, for the single-session rule.

    The recorded runs, and 70% of a planned run on a past day with nothing
    recorded (as in ``_previous_km``: unrecorded runs should not force the
    long run back to the start).
    """
    runs = [(d, km) for d, km in g.recent_runs if d < g.start_date]
    recorded = set()
    for a in acts:
        day = analytics.local_date(a, tz)
        if day < today:
            runs.append((day, (a.distance_m or 0) / 1000))
            recorded.add(day)
    for week in weeks:
        for w in week.workouts:
            if w.date < today and w.date not in recorded and w.type != "race":
                runs.append((w.date, 0.7 * workout_km(w, g.easy_speed_mps)))
    return runs


def review_plan(
    *,
    client: Any,
    session: Session,
    scope: TenantScope,
    tz: tzinfo,
    job: PlanJob,
    plan: TrainingPlan,
    note: str | None,
    regenerate: bool = False,
) -> Generator[PlanEvent, None, uuid.UUID]:
    """A weekly review (a proposal to accept) or a regeneration (applied)."""
    yield _status("reading")
    today, current, weeks, records, g = _rest_of_plan(session, scope, tz, plan)
    acts = context.activities_between(
        session, scope, tz, weeks[0].start_date, plan.race_date
    )
    review_week = monday(today) - timedelta(weeks=1)
    past = [w for w in weeks if w.index < current]
    last = next((w for w in past if w.start_date == review_week), None)
    payload: dict[str, Any] = {
        "today": f"{today} ({today:%A})",
        "current_week": current,
        "race": context.race_block(
            name=plan.race_name,
            distance_m=plan.race_distance_m,
            race_date=plan.race_date,
            target_time_s=plan.target_time_s,
            predicted_s=context.predicted_time(
                session, scope, tz, plan.race_distance_m
            ),
        ),
        "availability": _availability(plan.run_days, plan.long_run_day, plan.notes),
        "guidance": g.as_prompt(),
        "calendar": context.calendar_block(g, first_week=current),
        "weeks_so_far": [
            {
                k: v
                for k, v in context.week_comparison(
                    w, acts, tz, g.easy_speed_mps
                ).items()
                if k != "days"
            }
            for w in past
        ],
        "last_week": (
            context.week_comparison(last, acts, tz, g.easy_speed_mps) if last else None
        ),
        "this_week_so_far": context.week_comparison(
            next(w for w in weeks if w.index == current), acts, tz, g.easy_speed_mps
        ),
        "remaining_plan": context.draft_weeks([w for w in weeks if w.index >= current]),
        "athlete_note": note,
        "athlete": context.athlete_block(session, scope, tz),
    }
    if regenerate:
        payload["request"] = (
            "The athlete changed their availability or notes: rebuild the remaining"
            " weeks around the new availability, keeping the same race and the"
            " progression so far."
        )
    messages = [
        {"role": "system", "content": REVIEW_SYSTEM_PROMPT},
        {"role": "user", "content": context.request_text(payload, plan.language)},
    ]
    previous = _previous_km(weeks, acts, tz, current, g)
    done = _done_runs(weeks, acts, tz, today, g)
    answer = yield from _ask(
        client,
        messages,
        name="plan_review",
        schema=REVIEW_SCHEMA,
        draft_type=ReviewDraft,
        check=lambda d: check_weeks(
            d.weeks,
            g,
            first_week=current,
            previous_km=previous,
            frozen_before=today,
            done_runs=done,
        ),
        weeks_total=g.weeks - current + 1,
        first_stage="reviewing",
    )
    yield _status("saving")
    merged = merge_from(weeks, answer.check.weeks, today, g.easy_speed_mps)
    stale = proposal(session, plan)
    if stale is not None:  # a newer review replaces an unanswered one
        stale.status = "rejected"
        session.add(stale)
    revision = PlanRevision(
        plan_id=plan.id,
        tenant_id=scope.tenant_id,
        user_id=scope.user_id,
        number=next_number(session, plan),
        kind="regenerate" if regenerate else "review",
        status="proposed",
        summary=answer.draft.assessment.strip(),
        changes=[c.strip() for c in answer.draft.changes if c.strip()],
        warnings=answer.check.warnings,
        weeks=weeks_to_json(merged),
        review_week_start=None if regenerate else review_week,
        athlete_note=note,
        model=answer.model,
        input_tokens=answer.usage.input,
        output_tokens=answer.usage.output,
    )
    session.add(revision)
    if regenerate:
        apply_revision(session, plan, revision, today, g.easy_speed_mps)
    else:
        plan.last_review_week = review_week
    plan.updated_at = get_datetime_utc()
    session.add(plan)
    _account(job, answer)
    job.plan_id = plan.id
    return plan.id


def apply_revision(
    session: Session,
    plan: TrainingPlan,
    revision: PlanRevision,
    today: date,
    easy_speed_mps: float,
) -> None:
    """Make ``revision`` the plan's calendar, keeping the days already past."""
    current = active_revision(session, plan)
    merged = merge_from(
        weeks_from_json(current.weeks),
        weeks_from_json(revision.weeks),
        today,
        easy_speed_mps,
    )
    revision.weeks = weeks_to_json(merged)
    revision.status = "active"
    current.status = "superseded"
    if revision.kind == "regenerate" and revision.summary:
        plan.summary = revision.summary
    plan.updated_at = get_datetime_utc()
    session.add_all([current, revision, plan])


def _account(job: PlanJob, answer: Answer[Any]) -> None:
    job.input_tokens += answer.usage.input
    job.output_tokens += answer.usage.output
    job.model = (answer.model or "")[:64] or None


# ---------------------------------------------------------------------------
# Background runner
# ---------------------------------------------------------------------------

_streams: dict[uuid.UUID, queue.Queue[PlanEvent | None]] = {}
_streams_lock = threading.Lock()


def start_job(
    *,
    job_id: uuid.UUID,
    session_factory: Callable[[], Session],
    work: Callable[[Session, PlanJob], Generator[PlanEvent, None, uuid.UUID]],
) -> queue.Queue[PlanEvent | None]:
    """Run ``work`` in a thread; its events go to the returned queue.

    The job row records the stage and the outcome, so the work finishes and
    is saved even when nobody reads the queue any more.
    """
    events: queue.Queue[PlanEvent | None] = queue.Queue()
    with _streams_lock:
        _streams[job_id] = events

    def run() -> None:
        try:
            with session_factory() as session:
                job = session.get(PlanJob, job_id)
                assert job is not None
                try:
                    gen = work(session, job)
                    while True:
                        try:
                            ev = next(gen)
                        except StopIteration as stop:
                            plan_id = stop.value
                            break
                        _track(session_factory, job_id, ev)
                        events.put(ev)
                    job.status = "done"
                    job.stage = None
                    job.finished_at = get_datetime_utc()
                    session.add(job)
                    session.commit()
                    events.put(PlanEvent("done", {"plan_id": str(plan_id)}))
                except Exception as exc:
                    session.rollback()
                    if isinstance(exc, PlanError):
                        message = str(exc)
                    else:
                        logger.exception("Plan job %s failed", job_id)
                        message = friendly_error(exc)
                    job = session.get(PlanJob, job_id)
                    assert job is not None
                    job.status = "error"
                    job.error = message[:500]
                    job.finished_at = get_datetime_utc()
                    session.add(job)
                    session.commit()
                    events.put(PlanEvent("error", {"message": message}))
        finally:
            events.put(None)
            with _streams_lock:
                _streams.pop(job_id, None)

    threading.Thread(target=run, name=f"plan-job-{job_id}", daemon=True).start()
    return events


def _track(
    session_factory: Callable[[], Session], job_id: uuid.UUID, ev: PlanEvent
) -> None:
    """Record progress on the job row, in its own transaction.

    The work itself is committed only at the end (or rolled back on failure),
    so progress must not ride on the work session.
    """
    if ev.event not in ("status", "progress"):
        return
    with session_factory() as session:
        job = session.get(PlanJob, job_id)
        if job is None:
            return
        if ev.event == "status":
            job.stage = ev.data["stage"]
        else:
            job.weeks_done = ev.data["weeks_done"]
            job.weeks_total = ev.data["weeks_total"]
        session.add(job)
        session.commit()


def drain(events: queue.Queue[PlanEvent | None]) -> Iterator[PlanEvent]:
    while (ev := events.get()) is not None:
        yield ev
