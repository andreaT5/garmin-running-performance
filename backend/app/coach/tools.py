"""Read-only, tenant-scoped data tools the coach can call.

Every tool runs inside the requesting athlete's :class:`TenantScope`, so the
model can only ever see that athlete's data. Outputs are compact JSON with
paces/durations already formatted (``"4:52/km"``, ``"1:02:10"``) so the model
does not have to do unit conversions. GPS tracks are never exposed.
"""

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, tzinfo
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlmodel import Session, col

from app.models import (
    Activity,
    ActivityDetail,
    EffectiveThresholds,
    Goal,
    GoalPublic,
    Insight,
    Overview,
    Records,
    TrendBucket,
)
from app.services import analytics
from app.services.activities import activity_detail
from app.services.goals import goals_with_progress
from app.services.scope import TenantScope
from app.services.thresholds import get_profile, resolve_thresholds, zone_bands

MAX_RESULT_CHARS = 60_000

logger = logging.getLogger(__name__)


@dataclass
class ToolContext:
    session: Session
    scope: TenantScope
    tz: tzinfo


class ToolInputError(ValueError):
    pass


# ---------------------------------------------------------------------------
# Formatting helpers
# ---------------------------------------------------------------------------


def pace(speed_mps: float | None) -> str | None:
    if not speed_mps or speed_mps <= 0.3:
        return None
    total = round(1000 / speed_mps)
    return f"{total // 60}:{total % 60:02d}/km"


def duration(seconds: float | None) -> str | None:
    if seconds is None:
        return None
    s = round(seconds)
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"


def km(meters: float | None) -> float | None:
    return round(meters / 1000, 2) if meters is not None else None


def r(value: float | None, digits: int = 1) -> float | None:
    return round(value, digits) if value is not None else None


def _clean(obj: Any) -> Any:
    """Drop ``None`` values recursively to save tokens."""
    if isinstance(obj, dict):
        return {k: _clean(v) for k, v in obj.items() if v is not None and v != []}
    if isinstance(obj, list):
        return [_clean(v) for v in obj]
    return obj


def _local(dt: datetime, tz: tzinfo) -> str:
    return dt.astimezone(tz).strftime("%Y-%m-%d %H:%M")


def _insights(items: list[Insight]) -> list[dict[str, Any]]:
    return [
        {
            "severity": i.severity,
            "title": i.title,
            "message": i.message,
            "recommendation": i.recommendation,
        }
        for i in items
    ]


def _activity_row(a: Any, tz: tzinfo) -> dict[str, Any]:
    return {
        "id": str(a.id),
        "start": _local(a.start_time, tz),
        "name": a.name,
        "type": a.workout_type,
        "distance_km": km(a.distance_m),
        "moving_time": duration(a.moving_time_s),
        "pace": pace(a.avg_speed_mps),
        "gap_pace": pace(a.gap_speed_mps),
        "avg_hr": r(a.avg_hr, 0),
        "max_hr": r(a.max_hr, 0),
        "cadence_spm": r(a.avg_cadence_spm, 0),
        "avg_power_w": r(a.avg_power_w, 0),
        "elevation_gain_m": r(a.elevation_gain_m, 0),
        "training_load": r(a.training_load, 0),
        "efficiency_factor": r(a.efficiency_factor, 2),
        "decoupling_pct": r(a.decoupling_pct, 1),
        "rpe": a.rpe,
        "notes": (a.notes[:200] if a.notes else None),
    }


def _zone_minutes(
    seconds: list[float] | None, bands: list[dict[str, Any]]
) -> list[str] | None:
    if not seconds or not any(seconds):
        return None
    return [
        f"Z{b['zone']} {b['name']}: {round(s / 60)} min"
        for b, s in zip(bands, seconds, strict=False)
    ]


# ---------------------------------------------------------------------------
# Tool inputs
# ---------------------------------------------------------------------------


class _Input(BaseModel):
    model_config = ConfigDict(extra="ignore")


class NoInput(_Input):
    pass


class ListActivitiesInput(_Input):
    start_date: date | None = None
    end_date: date | None = None
    workout_type: (
        Literal["recovery", "easy", "long", "tempo", "intervals", "race"] | None
    ) = None
    limit: int = Field(default=20, ge=1, le=100)


class ActivityInput(_Input):
    activity_id: uuid.UUID


class TrendsInput(_Input):
    bucket: Literal["week", "month"] = "week"
    periods: int = Field(default=12, ge=1, le=104)


class FitnessInput(_Input):
    days: int = Field(default=90, ge=14, le=730)


# ---------------------------------------------------------------------------
# Tool implementations
# ---------------------------------------------------------------------------


def athlete_profile(
    session: Session, scope: TenantScope, today: date
) -> dict[str, Any]:
    """Body metrics: they shape safe progression (impact load, recovery)."""
    p = get_profile(session, scope)
    if p is None:
        return {}
    bmi = (
        round(p.weight_kg / (p.height_cm / 100) ** 2, 1)
        if p.weight_kg and p.height_cm
        else None
    )
    return {
        "sex": p.sex,
        "age": today.year - p.birth_year if p.birth_year else None,
        "weight_kg": p.weight_kg,
        "height_cm": p.height_cm,
        "bmi": bmi,
    }


def athlete_snapshot(ctx: ToolContext, _: NoInput) -> dict[str, Any]:
    ov = Overview.model_validate(analytics.overview(ctx.session, ctx.scope, ctx.tz))
    resolved = resolve_thresholds(ctx.session, ctx.scope)
    eff = EffectiveThresholds.model_validate(resolved.effective)
    bands = zone_bands(resolved.thresholds)

    def totals(p: Any) -> dict[str, Any]:
        return {
            "runs": p.count,
            "distance_km": km(p.distance_m),
            "moving_time": duration(p.moving_time_s),
            "elevation_gain_m": r(p.elevation_gain_m, 0),
            "training_load": r(p.training_load, 0),
        }

    def band(b: dict[str, Any], fmt: Callable[[Any], Any]) -> str:
        low, high = fmt(b["low"]), fmt(b["high"])
        rng = f"{low}-{high}" if low and high else (f"<{high}" if high else f">{low}")
        return f"Z{b['zone']} {b['name']}: {rng}"

    today = datetime.now(ctx.tz).date()
    return {
        "today": today.isoformat(),
        "profile": athlete_profile(ctx.session, ctx.scope, today),
        "history_starts": ov.first_activity_date,
        "periods": {
            "this_week": totals(ov.this_week),
            "last_week": totals(ov.last_week),
            "this_month": totals(ov.this_month),
            "this_year": totals(ov.this_year),
            "all_time": totals(ov.all_time),
        },
        "fitness": {
            "ctl_fitness": r(ov.fitness.ctl),
            "atl_fatigue": r(ov.fitness.atl),
            "tsb_form": r(ov.fitness.tsb),
            "acwr": r(ov.fitness.acwr, 2),
            "ramp_rate_ctl_per_week": r(ov.fitness.ramp_rate),
            "monotony": r(ov.fitness.monotony, 2),
        },
        "vo2max_estimate": r(ov.vo2max),
        "vo2max_change_30d": r(ov.vo2max_delta_30d),
        "vdot": r(ov.vdot),
        "thresholds": {
            "max_hr": f"{eff.max_hr.value:.0f} bpm ({eff.max_hr.source})",
            "resting_hr": f"{eff.resting_hr.value:.0f} bpm ({eff.resting_hr.source})",
            "lthr": f"{eff.lthr.value:.0f} bpm ({eff.lthr.source})",
            "threshold_pace": (
                f"{pace(eff.threshold_speed_mps.value)} "
                f"({eff.threshold_speed_mps.source})"
            ),
            "critical_power": (
                f"{eff.critical_power_w.value:.0f} W ({eff.critical_power_w.source})"
                if eff.critical_power_w
                else None
            ),
            "hr_zone_method": resolved.thresholds.hr_zone_method,
        },
        "hr_zones": [
            band(b, lambda v: f"{v:.0f}" if v else None) for b in bands["hr_zones"]
        ],
        "pace_zones": [band(b, pace) for b in bands["pace_zones"]],
        "current_insights": _insights(ov.insights),
        "latest_activity_id": str(ov.last_activity_id) if ov.last_activity_id else None,
    }


def list_activities(ctx: ToolContext, args: ListActivitiesInput) -> dict[str, Any]:
    stmt = ctx.scope.select(Activity)
    if args.start_date:
        stmt = stmt.where(
            Activity.start_time >= datetime.combine(args.start_date, time.min, ctx.tz)
        )
    if args.end_date:
        stmt = stmt.where(
            Activity.start_time
            < datetime.combine(args.end_date + timedelta(days=1), time.min, ctx.tz)
        )
    if args.workout_type:
        stmt = stmt.where(Activity.workout_type == args.workout_type)
    rows = ctx.session.exec(
        stmt.order_by(col(Activity.start_time).desc()).limit(args.limit + 1)
    ).all()
    return {
        "activities": [_activity_row(a, ctx.tz) for a in rows[: args.limit]],
        "truncated": len(rows) > args.limit,
        "order": "newest first",
    }


def activity_details(ctx: ToolContext, args: ActivityInput) -> dict[str, Any]:
    activity = ctx.scope.get(ctx.session, Activity, args.activity_id)
    if activity is None:
        raise ToolInputError(f"No activity with id {args.activity_id}")
    d = ActivityDetail.model_validate(activity_detail(ctx.session, ctx.scope, activity))
    hr_bands = [b.model_dump() for b in d.hr_zone_bands]
    pace_bands = [b.model_dump() for b in d.pace_zone_bands]
    return {
        **_activity_row(d, ctx.tz),
        "sport": d.sport,
        "device": d.device,
        "auto_classified_as": d.workout_type_auto,
        "elapsed_time": duration(d.elapsed_time_s),
        "max_pace": pace(d.max_speed_mps),
        "pace_variability_pct": r(d.pace_variability_pct),
        "split_type": d.split_type,
        "elevation_loss_m": r(d.elevation_loss_m, 0),
        "normalized_power_w": r(d.normalized_power_w, 0),
        "intensity_factor": r(d.intensity_factor, 2),
        "trimp": r(d.trimp, 0),
        "vo2max_estimate": r(d.vo2max_estimate),
        "avg_stride_m": r(d.avg_stride_m, 2),
        "time_in_hr_zones": _zone_minutes(d.hr_zones_s, hr_bands),
        "time_in_pace_zones": _zone_minutes(d.pace_zones_s, pace_bands),
        "best_efforts_in_this_run": {
            label: duration(e.time_s) for label, e in (d.best_efforts or {}).items()
        },
        "laps": [
            {
                "lap": lap.lap_index + 1,
                "distance_km": km(lap.distance_m),
                "time": duration(lap.moving_time_s or lap.duration_s),
                "pace": pace(lap.avg_speed_mps),
                "gap_pace": pace(lap.gap_speed_mps),
                "avg_hr": r(lap.avg_hr, 0),
                "max_hr": r(lap.max_hr, 0),
                "cadence_spm": r(lap.avg_cadence_spm, 0),
                "power_w": r(lap.avg_power_w, 0),
                "elev_gain_m": r(lap.elevation_gain_m, 0),
                "elev_loss_m": r(lap.elevation_loss_m, 0),
                "intensity": lap.intensity,
            }
            for lap in d.laps[:80]
        ],
        "km_splits": [
            {
                "km": s.index + 1,
                "distance_km": km(s.distance_m),
                "pace": pace(s.avg_speed_mps),
                "gap_pace": pace(s.gap_speed_mps),
                "avg_hr": r(s.avg_hr, 0),
                "cadence_spm": r(s.avg_cadence_spm, 0),
                "elev_delta_m": r(s.elevation_delta_m, 0),
            }
            for s in d.splits[:60]
        ],
        "insights": _insights(d.insights),
    }


def training_trends(ctx: ToolContext, args: TrendsInput) -> dict[str, Any]:
    today = datetime.now(ctx.tz).date()
    span = (
        timedelta(weeks=args.periods)
        if args.bucket == "week"
        else timedelta(days=31 * args.periods)
    )
    buckets = [
        TrendBucket.model_validate(b)
        for b in analytics.trends(
            ctx.session, ctx.scope, ctx.tz, args.bucket, today - span, today
        )
    ][-args.periods :]
    return {
        "bucket": args.bucket,
        "periods": [
            {
                "start": b.start.isoformat(),
                "runs": b.count,
                "distance_km": km(b.distance_m),
                "moving_time": duration(b.moving_time_s),
                "longest_km": km(b.longest_m),
                "elevation_gain_m": r(b.elevation_gain_m, 0),
                "training_load": r(b.training_load, 0),
                "pace": pace(b.avg_speed_mps),
                "gap_pace": pace(b.gap_speed_mps),
                "avg_hr": r(b.avg_hr, 0),
                "cadence_spm": r(b.avg_cadence_spm, 0),
                "efficiency_factor": r(b.efficiency_factor, 2),
                "decoupling_pct": r(b.decoupling_pct, 1),
                "vo2max": r(b.vo2max),
                "hr_zone_minutes": (
                    [round(s / 60) for s in b.hr_zones_s] if b.hr_zones_s else None
                ),
                "km_by_workout_type": (
                    {k: km(v) for k, v in b.distance_by_type.items() if v}
                    if b.distance_by_type
                    else None
                ),
            }
            for b in buckets
        ],
    }


def fitness_history(ctx: ToolContext, args: FitnessInput) -> dict[str, Any]:
    days = analytics.fitness(ctx.session, ctx.scope, ctx.tz, args.days)
    step = 1 if args.days <= 60 else 7
    sampled = days[::-1][::step][::-1]  # always keep the most recent day
    return {
        "sampling": "daily" if step == 1 else "weekly (every 7th day)",
        "days": [
            {
                "date": str(d["date"]),
                "load": r(d.get("load"), 0),
                "ctl": r(d.get("ctl")),
                "atl": r(d.get("atl")),
                "tsb": r(d.get("tsb")),
                "acwr": r(d.get("acwr"), 2),
            }
            for d in sampled
        ],
    }


def records_and_predictions(ctx: ToolContext, _: NoInput) -> dict[str, Any]:
    rec = Records.model_validate(analytics.records(ctx.session, ctx.scope, ctx.tz))

    def entry(e: Any) -> str | None:
        return f"{duration(e.value)} on {e.date}" if e else None

    return {
        "best_efforts": [
            {
                "distance": b.label,
                "all_time": entry(b.all_time),
                "last_365_days": entry(b.last_365),
                "last_90_days": entry(b.last_90),
            }
            for b in rec.best_efforts
            if b.all_time
        ],
        "vdot": r(rec.vdot),
        "vdot_based_on": (
            f"{km(rec.vdot_effort_distance_m)} km in {duration(rec.vdot_effort_time_s)}"
            if rec.vdot_effort_distance_m
            else None
        ),
        "vo2max_estimate": r(rec.vo2max_estimate),
        "race_predictions": [
            {
                "distance": p.label,
                "vdot": duration(p.vdot_time_s),
                "riegel": duration(p.riegel_time_s),
                "vo2max": duration(p.vo2max_time_s),
            }
            for p in rec.predictions
        ],
        "training_paces": [
            {
                "name": t.name,
                "range": f"{pace(t.max_speed_mps)} - {pace(t.min_speed_mps)}",
                "purpose": t.description,
            }
            for t in rec.training_paces
        ],
    }


def goals(ctx: ToolContext, _: NoInput) -> dict[str, Any]:
    rows = ctx.session.exec(ctx.scope.select(Goal).where(col(Goal.is_active))).all()
    data = [
        GoalPublic.model_validate(g)
        for g in goals_with_progress(ctx.session, rows, ctx.scope, ctx.tz)
    ]
    return {
        "active_goals": [
            {
                "title": g.title,
                "type": g.goal_type,
                "period": g.period,
                "target": g.target_value,
                "race_distance_km": km(g.race_distance_m),
                "period_start": g.progress.period_start.isoformat(),
                "period_end": g.progress.period_end.isoformat(),
                "current": r(g.progress.current_value, 1),
                "expected_by_now": r(g.progress.expected_value, 1),
                "projected": r(g.progress.projected_value, 1),
                "pct": r(g.progress.pct, 0),
                "status": g.progress.status,
                "days_left": g.progress.days_left,
            }
            for g in data
        ],
        "units": "distance in km, duration in hours, elevation in m, race_time in s",
    }


def training_plan(ctx: ToolContext, _: NoInput) -> dict[str, Any]:
    # Imported here: the planner itself builds on these tools.
    from app.models import TrainingPlan
    from app.plans.service import plan_detail

    plan = ctx.session.exec(
        ctx.scope.select(TrainingPlan).where(TrainingPlan.status == "active")
    ).first()
    if plan is None:
        return {"plan": None, "hint": "No active plan: the athlete can create one"}
    d = plan_detail(ctx.session, ctx.scope, plan, ctx.tz)
    current = next((w for w in d.weeks if w.is_current), None)
    shown = [w for w in d.weeks if current and 0 <= w.index - current.index <= 1]

    def workout(w: Any) -> dict[str, Any]:
        return {
            "date": f"{w.date} ({w.date:%a})",
            "type": w.type,
            "title": w.title,
            "distance_km": w.distance_km,
            "duration_min": w.duration_min,
            "target_pace": w.target_pace,
            "target_hr": w.target_hr,
            "status": w.status,
        }

    return {
        "title": d.title,
        "race": {
            "name": d.race_name,
            "distance_km": km(d.race_distance_m),
            "date": d.race_date.isoformat(),
            "target_time": duration(d.target_time_s),
            "predicted_time_now": duration(d.predicted_time_s),
        },
        "weeks_total": len(d.weeks),
        "current_week": current.index if current else None,
        "approach": d.summary,
        "volume_by_week": [
            {
                "week": w.index,
                "phase": w.phase,
                "planned_km": w.planned_km,
                "actual_km": w.actual_km,
            }
            for w in d.weeks
        ],
        "this_and_next_week": [
            {
                "week": w.index,
                "focus": w.focus,
                "workouts": [workout(x) for x in w.workouts],
            }
            for w in shown
        ],
        "compliance_so_far": d.compliance.model_dump(),
        "pending_proposal": d.proposal.summary if d.proposal else None,
    }


# ---------------------------------------------------------------------------
# Registry and JSON schemas sent to the model
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Tool:
    name: str
    label: str  # shown in the UI while the tool runs
    description: str
    input_model: type[_Input]
    schema: dict[str, Any]
    run: Callable[[ToolContext, Any], dict[str, Any]]


_EMPTY = {"type": "object", "properties": {}, "additionalProperties": False}
_DATE = {"type": "string", "format": "date"}

TOOLS: tuple[Tool, ...] = (
    Tool(
        name="get_athlete_snapshot",
        label="Reading your current fitness",
        description=(
            "Current state of the athlete: today's date, training volume for this/last"
            " week, month, year and all time, fitness (CTL), fatigue (ATL), form"
            " (TSB), acute:chronic workload ratio, VO2max/VDOT estimates, the"
            " effective thresholds with their source (profile/estimated/default),"
            " heart-rate and pace zones, and the app's current coaching insights."
            " Call this first in every new conversation, and whenever you need"
            " zones, thresholds or the current training status."
        ),
        input_model=NoInput,
        schema=_EMPTY,
        run=athlete_snapshot,
    ),
    Tool(
        name="list_activities",
        label="Looking through your runs",
        description=(
            "List runs (newest first) with distance, time, pace, grade-adjusted"
            " pace, heart rate, cadence, training load, efficiency factor,"
            " aerobic decoupling, RPE and notes. Call this when the athlete asks"
            " about recent training, a period, a type of workout, or to find the"
            " id of a run before calling get_activity_details."
        ),
        input_model=ListActivitiesInput,
        schema={
            "type": "object",
            "properties": {
                "start_date": {
                    **_DATE,
                    "description": "Inclusive start date (YYYY-MM-DD), local time",
                },
                "end_date": {
                    **_DATE,
                    "description": "Inclusive end date (YYYY-MM-DD), local time",
                },
                "workout_type": {
                    "type": "string",
                    "enum": ["recovery", "easy", "long", "tempo", "intervals", "race"],
                    "description": "Only runs of this type",
                },
                "limit": {
                    "type": "integer",
                    "description": "Max runs to return, 1-100 (default 20)",
                },
            },
            "additionalProperties": False,
        },
        run=list_activities,
    ),
    Tool(
        name="get_activity_details",
        label="Analysing the run",
        description=(
            "Full analysis of one run: summary metrics, time in heart-rate and"
            " pace zones, laps, km splits, best efforts inside the run and the"
            " app's rule-based insights for it. Call this whenever the athlete"
            " asks about a specific run, for a debrief, or before commenting on"
            " how a session went."
        ),
        input_model=ActivityInput,
        schema={
            "type": "object",
            "properties": {
                "activity_id": {
                    "type": "string",
                    "format": "uuid",
                    "description": "Run id from list_activities or the context",
                }
            },
            "required": ["activity_id"],
            "additionalProperties": False,
        },
        run=activity_details,
    ),
    Tool(
        name="get_training_trends",
        label="Checking your training trends",
        description=(
            "Weekly or monthly aggregates: volume, long run, load, pace, GAP, heart"
            " rate, cadence, efficiency factor, decoupling, VO2max, minutes per HR"
            " zone and km per workout type. Call this for questions about"
            " progress, consistency, volume build-up or intensity distribution."
        ),
        input_model=TrendsInput,
        schema={
            "type": "object",
            "properties": {
                "bucket": {"type": "string", "enum": ["week", "month"]},
                "periods": {
                    "type": "integer",
                    "description": "How many recent weeks/months (default 12)",
                },
            },
            "additionalProperties": False,
        },
        run=training_trends,
    ),
    Tool(
        name="get_fitness_history",
        label="Reviewing fitness and fatigue",
        description=(
            "Performance-manager history: daily training load with fitness (CTL),"
            " fatigue (ATL), form (TSB) and acute:chronic ratio. Call this for"
            " questions about load management, tapering, freshness for a race or"
            " injury risk from load spikes."
        ),
        input_model=FitnessInput,
        schema={
            "type": "object",
            "properties": {
                "days": {
                    "type": "integer",
                    "description": "Days of history, 14-730 (default 90)",
                }
            },
            "additionalProperties": False,
        },
        run=fitness_history,
    ),
    Tool(
        name="get_records_and_predictions",
        label="Checking records and race predictions",
        description=(
            "Personal bests (all time, last 365 and 90 days), VDOT and the effort"
            " it comes from, race-time predictions (VDOT, Riegel, VO2max) and"
            " Daniels training paces. Call this for race targets, pacing plans,"
            " training-pace questions or progress on PBs."
        ),
        input_model=NoInput,
        schema=_EMPTY,
        run=records_and_predictions,
    ),
    Tool(
        name="get_goals",
        label="Checking your goals",
        description=(
            "Active goals with progress, expected value by today, projection and"
            " status. Call this when the athlete mentions goals, targets or plans."
        ),
        input_model=NoInput,
        schema=_EMPTY,
        run=goals,
    ),
    Tool(
        name="get_training_plan",
        label="Checking your training plan",
        description=(
            "The athlete's active training plan: race and target, the approach,"
            " planned vs actual volume per week, this and next week's workouts"
            " with their status, compliance and any pending weekly-review"
            " proposal. Call this for questions about the plan, the next"
            " sessions or how training is going against it."
        ),
        input_model=NoInput,
        schema=_EMPTY,
        run=training_plan,
    ),
)

TOOLS_BY_NAME = {t.name: t for t in TOOLS}


def tool_definitions() -> list[dict[str, Any]]:
    """Chat Completions tools (stable order: part of the cached prefix).

    Arguments are validated in :func:`run_tool` before anything runs.
    """
    return [
        {
            "type": "function",
            "function": {
                "name": t.name,
                "description": t.description,
                "parameters": t.schema,
            },
        }
        for t in TOOLS
    ]


def run_tool(ctx: ToolContext, name: str, raw_input: Any) -> tuple[str, bool]:
    """Execute a tool call. Returns ``(content, is_error)``."""
    tool = TOOLS_BY_NAME.get(name) or next(
        (t for t in TOOLS if t.name.lower() == str(name).lower()), None
    )
    if tool is None:
        names = ", ".join(TOOLS_BY_NAME)
        return f"Unknown tool {name!r}. Available tools: {names}", True
    if not isinstance(raw_input, dict):
        return json.dumps({"INVALID_JSON": json.dumps(raw_input, default=str)}), True
    try:
        args = tool.input_model.model_validate(raw_input)
    except ValidationError as exc:
        return f"Invalid input for {tool.name}: {exc.errors(include_url=False)}", True
    try:
        result = tool.run(ctx, args)
    except ToolInputError as exc:
        return str(exc), True
    except Exception:  # a broken tool must not abort the conversation
        logger.exception("Coach tool %s failed", tool.name)
        ctx.session.rollback()
        return f"{tool.name} failed with an internal error", True
    text = json.dumps(_clean(result), ensure_ascii=False, default=str)
    if len(text) > MAX_RESULT_CHARS:
        text = text[:MAX_RESULT_CHARS] + "... [truncated]"
    return text, False
