from datetime import date
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query

from app.api.deps import ScopeDep, SessionDep, TimezoneDep
from app.models import (
    ActivityPoint,
    ActivityPoints,
    FitnessSeries,
    Overview,
    Records,
    Trends,
)
from app.services import analytics as service

router = APIRouter(prefix="/analytics", tags=["analytics"])


@router.get("/overview", response_model=Overview)
def read_overview(session: SessionDep, scope: ScopeDep, tz: TimezoneDep) -> Any:
    """Dashboard: period totals, fitness/fatigue/form, VO2max and insights."""
    return service.overview(session, scope, tz)


@router.get("/trends", response_model=Trends)
def read_trends(
    session: SessionDep,
    scope: ScopeDep,
    tz: TimezoneDep,
    bucket: Literal["week", "month"] = "week",
    start: date | None = None,
    end: date | None = None,
) -> Any:
    """Weekly or monthly aggregates (volume, intensity, efficiency, zones)."""
    return Trends(
        bucket=bucket,
        buckets=service.trends(session, scope, tz, bucket, start, end),  # type: ignore[arg-type]
    )


@router.get("/fitness", response_model=FitnessSeries)
def read_fitness(
    session: SessionDep,
    scope: ScopeDep,
    tz: TimezoneDep,
    days: Annotated[int, Query(ge=7, le=3650)] = 365,
) -> Any:
    """Daily Performance Manager series: load, CTL, ATL, TSB and ACWR."""
    return FitnessSeries(days=service.fitness(session, scope, tz, days))  # type: ignore[arg-type]


@router.get("/records", response_model=Records)
def read_records(session: SessionDep, scope: ScopeDep, tz: TimezoneDep) -> Any:
    """Best efforts, mean-maximal curves, VDOT, race predictions and paces."""
    return service.records(session, scope, tz)


@router.get("/activity-points", response_model=ActivityPoints)
def read_activity_points(
    session: SessionDep,
    scope: ScopeDep,
    tz: TimezoneDep,
    start: date | None = None,
) -> Any:
    """Compact per-activity metrics for scatter / correlation charts."""
    acts = service.activity_points(session, scope, start, tz)
    return ActivityPoints(data=[ActivityPoint.model_validate(a) for a in acts])
