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
from collections.abc import Callable, Generator, Iterator, Sequence
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta, tzinfo
from typing import Any, cast

from pydantic import BaseModel, ValidationError
from sqlmodel import Session, select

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
from app.plans import context, pair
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
    weakest_history,
    weakest_runs,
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


@dataclass
class PlanSettings:
    """What the athletes chose: days, long-run day, ambition, notes."""

    run_days: list[int]
    long_run_day: int | None
    ambition: Ambition
    notes: str | None

    @classmethod
    def of(cls, plan: TrainingPlan) -> PlanSettings:
        return cls(
            run_days=list(plan.run_days),
            long_run_day=plan.long_run_day,
            ambition=cast(Ambition, plan.ambition),
            notes=plan.notes,
        )

    def apply(self, plan: TrainingPlan) -> None:
        plan.run_days, plan.days_per_week = sorted(self.run_days), len(self.run_days)
        plan.long_run_day, plan.ambition = self.long_run_day, self.ambition
        plan.notes = self.notes


JOIN_REQUEST = (
    "A running partner just joined this plan: rebuild the remaining weeks for"
    " both athletes. The guidance and the calendar targets are now the weaker"
    " of the two; follow them and keep the race."
)
REGENERATE_REQUEST = (
    "The athlete changed their availability or notes: rebuild the remaining"
    " weeks around the new availability, keeping the same race and the"
    " progression so far."
)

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
    athletes: Sequence[TenantScope],
    tz: tzinfo,
    *,
    start: date,
    race_date: date,
    race_distance_m: float,
    run_days: list[int],
    long_run_day: int | None,
    ambition: Ambition = "balanced",
) -> Guidance:
    """The skeleton for one athlete, or for partners: built from the weakest
    of their histories, the highest BMI, the oldest age, the slowest pace."""
    profiles = [p for p in (get_profile(session, a) for a in athletes) if p]
    bodies = [p for p in profiles if p.weight_kg and p.height_cm]
    body = max(
        bodies,
        key=lambda p: (p.weight_kg or 0) / ((p.height_cm or 1) / 100) ** 2,
        default=None,
    )
    births = [p.birth_year for p in profiles if p.birth_year]
    speeds = [
        s
        for s in (
            context.easy_speed(context.load_records(session, a, tz)) for a in athletes
        )
        if s
    ]
    return build_guidance(
        start=start,
        race_date=race_date,
        race_distance_m=race_distance_m,
        run_days=run_days,
        long_run_day=long_run_day,
        history=weakest_history(
            [context.history_before(session, a, tz, start) for a in athletes]
        ),
        weight_kg=body.weight_kg if body else None,
        height_cm=body.height_cm if body else None,
        birth_year=min(births, default=None),
        easy_speed_mps=min(speeds, default=None),
        ambition=ambition,
        shared=len(athletes) > 1,
    )


def _plan_guidance(
    session: Session,
    people: Sequence[pair.Member],
    tz: tzinfo,
    plan: TrainingPlan,
    settings: PlanSettings,
) -> Guidance:
    return _guidance(
        session,
        [m.scope for m in people],
        tz,
        start=plan.start_date,
        race_date=plan.race_date,
        race_distance_m=plan.race_distance_m,
        run_days=settings.run_days,
        long_run_day=settings.long_run_day,
        ambition=settings.ambition,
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
    g = _guidance(
        session,
        [scope],
        tz,
        start=spec.start_date,
        race_date=spec.race_date,
        race_distance_m=spec.race_distance_m,
        run_days=spec.run_days,
        long_run_day=spec.long_run_day,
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
    # One active plan at a time: the athlete's own, or one shared with them
    _leave_active_plans(session, scope)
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


def _leave_active_plans(session: Session, scope: TenantScope) -> None:
    """Archive the athlete's active plan and leave any plan shared with them."""
    for old in session.exec(
        scope.select(TrainingPlan).where(TrainingPlan.status == "active")
    ).all():
        old.status = "archived"
        session.add(old)
    for shared in session.exec(
        select(TrainingPlan).where(
            TrainingPlan.partner_user_id == scope.user_id,
            TrainingPlan.partner_status == "active",
        )
    ).all():
        clear_partner(shared)
        session.add(shared)


def clear_partner(plan: TrainingPlan) -> None:
    plan.partner_user_id = plan.partner_status = None
    plan.partner_since = plan.partner_first_revision = None


def _rest_of_plan(
    session: Session,
    people: Sequence[pair.Member],
    tz: tzinfo,
    plan: TrainingPlan,
    settings: PlanSettings,
) -> tuple[date, int, list[Any], Guidance]:
    today = datetime.now(tz).date()
    if today > plan.race_date:
        raise PlanError("This plan is over: the race date has passed.")
    active = active_revision(session, plan)
    weeks = weeks_from_json(active.weeks)
    current = next(
        (w.index for w in weeks if w.start_date <= today < w.start_date + timedelta(7)),
        weeks[0].index if weeks else 1,
    )
    g = _plan_guidance(session, people, tz, plan, settings)
    return today, current, weeks, g


def _previous_km(
    weeks: list[Any],
    acts: list[Any],
    tz: tzinfo,
    current: int,
    g: Guidance,
    since: date | None = None,
) -> list[float]:
    """Volume each past week counts for in the progression check.

    What was actually run, but at least 70% of what was planned: a week with
    unrecorded runs should not force the plan back to zero. Only for weeks
    the athlete followed the plan (a partner: from the week they joined).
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
        following = since is None or w.start_date >= monday(since)
        out.append(max(ran, 0.7 * w.planned_km) if following else ran)
    return out


def _done_runs(
    weeks: list[Any],
    acts: list[Any],
    tz: tzinfo,
    today: date,
    g: Guidance,
    since: date | None = None,
) -> list[tuple[date, float]]:
    """Runs before today, for the single-session rule.

    The recorded runs, and 70% of a planned run on a past day with nothing
    recorded (as in ``_previous_km``: unrecorded runs should not force the
    long run back to the start), from the day the athlete followed the plan.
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
            if (
                w.date < today
                and w.date not in recorded
                and w.type != "race"
                and (since is None or w.date >= since)
            ):
                runs.append((w.date, 0.7 * workout_km(w, g.easy_speed_mps)))
    return runs


def _per_athlete(people: Sequence[pair.Member], values: dict[uuid.UUID, Any]) -> Any:
    """One athlete: the value; partners: the values by name."""
    if len(people) == 1:
        return values[people[0].user_id]
    return {m.name: values[m.user_id] for m in people}


def _without_hr(weeks: list[Any]) -> None:
    """Heart-rate targets are personal: a shared plan has paces only."""
    for week in weeks:
        for w in week.workouts:
            w.target_hr = None
            for block in w.steps:
                for step in block.steps:
                    step.target_hr = None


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
    settings: PlanSettings | None = None,
    apply_now: bool = False,
    request: str | None = None,
) -> Generator[PlanEvent, None, uuid.UUID]:
    """A weekly review (a proposal to accept) or a regeneration.

    A regeneration of a plan with one athlete applies straight away, with
    its ``settings``; on a shared plan it is a proposal the partner accepts
    too (``apply_now``: both already agreed, e.g. when the partner joins).
    ``scope`` is the athlete who asked.
    """
    yield _status("reading")
    people = pair.members(session, plan)
    shared = len(people) > 1
    chosen = settings or PlanSettings.of(plan)
    today, current, weeks, g = _rest_of_plan(session, people, tz, plan, chosen)
    acts = {
        m.user_id: context.activities_between(
            session, m.scope, tz, weeks[0].start_date, plan.race_date
        )
        for m in people
    }
    setter = pair.pace_setter(session, people, tz, plan.race_distance_m)
    review_week = monday(today) - timedelta(weeks=1)
    past = [w for w in weeks if w.index < current]
    last = next((w for w in past if w.start_date == review_week), None)
    this_week = next(w for w in weeks if w.index == current)

    def compare(week: Any, brief: bool = False) -> Any:
        return _per_athlete(
            people,
            {
                m.user_id: {
                    k: v
                    for k, v in context.week_comparison(
                        week, acts[m.user_id], tz, g.easy_speed_mps
                    ).items()
                    if not (brief and k == "days")
                }
                for m in people
            },
        )

    payload: dict[str, Any] = {
        "today": f"{today} ({today:%A})",
        "current_week": current,
        "race": context.race_block(
            name=plan.race_name,
            distance_m=plan.race_distance_m,
            race_date=plan.race_date,
            target_time_s=plan.target_time_s,
            predicted_s=context.predicted_time(
                session, setter.scope, tz, plan.race_distance_m
            ),
        ),
        "availability": _availability(
            chosen.run_days, chosen.long_run_day, chosen.notes
        ),
        "guidance": g.as_prompt(),
        "calendar": context.calendar_block(g, first_week=current),
        "weeks_so_far": [compare(w, brief=True) for w in past],
        "last_week": compare(last) if last else None,
        "this_week_so_far": compare(this_week),
        "remaining_plan": context.draft_weeks([w for w in weeks if w.index >= current]),
        "athlete_note": note,
        "athlete": context.athlete_block(session, setter.scope, tz),
    }
    if shared:
        other = next(m for m in people if m.user_id != setter.user_id)
        payload["shared_plan"] = {
            "athletes": [m.name for m in people],
            "pace_setter": setter.name,
            "note_from": (
                next((m.name for m in people if m.scope == scope), None)
                if note
                else None
            ),
        }
        payload["partner"] = {
            "name": other.name,
            **context.athlete_block(session, other.scope, tz),
        }
        payload["athlete"] = {"name": setter.name, **payload["athlete"]}
    if regenerate:
        payload["request"] = request or REGENERATE_REQUEST
    messages = [
        {"role": "system", "content": REVIEW_SYSTEM_PROMPT},
        {"role": "user", "content": context.request_text(payload, plan.language)},
    ]
    previous = [
        min(column)
        for column in zip(
            *(
                _previous_km(weeks, acts[m.user_id], tz, current, g, m.since)
                for m in people
            ),
            strict=True,
        )
    ]
    done = weakest_runs(
        *(_done_runs(weeks, acts[m.user_id], tz, today, g, m.since) for m in people)
    )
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
    if shared:
        _without_hr(answer.check.weeks)
    merged = merge_from(weeks, answer.check.weeks, today, g.easy_speed_mps)
    stale = proposal(session, plan)
    if stale is not None:  # a newer review replaces an unanswered one
        stale.status = "rejected"
        session.add(stale)
    revision = PlanRevision(
        plan_id=plan.id,
        # Revisions belong to the plan (its owner), whoever asked
        tenant_id=plan.tenant_id,
        user_id=plan.user_id,
        number=next_number(session, plan),
        kind="regenerate" if regenerate else "review",
        status="proposed",
        summary=answer.draft.assessment.strip(),
        changes=[c.strip() for c in answer.draft.changes if c.strip()],
        warnings=answer.check.warnings,
        weeks=weeks_to_json(merged),
        review_week_start=None if regenerate else review_week,
        athlete_note=note,
        # Asking for a rebuild is accepting it; a review is accepted later
        approvals=[str(scope.user_id)] if regenerate else [],
        settings=asdict(chosen) if regenerate else None,
        pace_user_id=setter.user_id if shared else None,
        model=answer.model,
        input_tokens=answer.usage.input,
        output_tokens=answer.usage.output,
    )
    session.add(revision)
    if regenerate and (apply_now or not shared):
        apply_revision(session, plan, revision, today, g.easy_speed_mps)
    elif not regenerate:
        plan.last_review_week = review_week
    plan.updated_at = get_datetime_utc()
    session.add(plan)
    _account(job, answer)
    job.plan_id = plan.id
    return plan.id


def join_plan(
    *,
    client: Any,
    session: Session,
    scope: TenantScope,
    tz: tzinfo,
    job: PlanJob,
    plan: TrainingPlan,
) -> Generator[PlanEvent, None, uuid.UUID]:
    """The invited partner accepts: the plan becomes theirs too and is rebuilt
    for the weaker of the two. If the rebuild fails, nothing changes."""
    _leave_active_plans(session, scope)
    plan.partner_status = "active"
    plan.partner_since = datetime.now(tz).date()
    plan.partner_first_revision = next_number(session, plan)  # the rebuild's
    session.add(plan)
    return (
        yield from review_plan(
            client=client,
            session=session,
            scope=scope,
            tz=tz,
            job=job,
            plan=plan,
            note=None,
            regenerate=True,
            apply_now=True,
            request=JOIN_REQUEST,
        )
    )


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
    if revision.settings:
        PlanSettings(**revision.settings).apply(plan)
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
