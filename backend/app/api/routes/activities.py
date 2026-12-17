import gzip
import uuid
from datetime import date, datetime, time, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, File, HTTPException, Query, UploadFile
from fastapi.responses import Response
from sqlmodel import col, func, select

from app.analytics.fit import looks_like_fit
from app.analytics.zones import thresholds_differ
from app.api.deps import ScopeDep, SessionDep, TimezoneDep
from app.models import (
    ActivitiesPublic,
    Activity,
    ActivityDetail,
    ActivityFile,
    ActivityPublic,
    ActivityStreams,
    ActivityUpdate,
    Message,
    RecomputeResult,
    UploadResponse,
    WorkoutType,
)
from app.services import activities as service
from app.services.scope import TenantScope
from app.services.thresholds import resolve_thresholds

router = APIRouter(prefix="/activities", tags=["activities"])

SortField = Literal[
    "start_time",
    "-start_time",
    "distance_m",
    "-distance_m",
    "moving_time_s",
    "-moving_time_s",
    "avg_speed_mps",
    "-avg_speed_mps",
    "training_load",
    "-training_load",
]

MAX_UPLOAD_REQUEST_BYTES = 120 * 1024 * 1024


def _get_activity(session: SessionDep, scope: TenantScope, id: uuid.UUID) -> Activity:
    activity = scope.get(session, Activity, id)
    if activity is None:
        # 404 (not 403) so the existence of other tenants' data is not leaked
        raise HTTPException(status_code=404, detail="Activity not found")
    return activity


@router.get("/", response_model=ActivitiesPublic)
def read_activities(
    session: SessionDep,
    scope: ScopeDep,
    tz: TimezoneDep,
    skip: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=1000)] = 50,
    q: Annotated[str | None, Query(max_length=100)] = None,
    workout_type: WorkoutType | None = None,
    start: date | None = None,
    end: date | None = None,
    sort: SortField = "-start_time",
) -> Any:
    """List the current athlete's activities with filters and sorting."""
    stmt = scope.select(Activity)
    if q:
        stmt = stmt.where(col(Activity.name).ilike(f"%{q}%"))
    if workout_type:
        stmt = stmt.where(Activity.workout_type == workout_type)
    if start:
        stmt = stmt.where(Activity.start_time >= datetime.combine(start, time.min, tz))
    if end:
        stmt = stmt.where(
            Activity.start_time
            < datetime.combine(end + timedelta(days=1), time.min, tz)
        )
    count = session.exec(select(func.count()).select_from(stmt.subquery())).one()
    field = sort.lstrip("-")
    order_col = col(getattr(Activity, field))
    stmt = stmt.order_by(
        order_col.desc().nulls_last()
        if sort.startswith("-")
        else order_col.asc().nulls_last()
    )
    activities = session.exec(stmt.offset(skip).limit(limit)).all()
    return ActivitiesPublic(
        data=[ActivityPublic.model_validate(a) for a in activities], count=count
    )


@router.post(
    "/upload",
    response_model=UploadResponse,
    max_body_size=MAX_UPLOAD_REQUEST_BYTES,
)
def upload_activities(
    session: SessionDep,
    scope: ScopeDep,
    files: Annotated[
        list[UploadFile], File(description=".tcx, .fit (optionally .gz) or .zip files")
    ],
) -> Any:
    """Upload Garmin TCX or FIT files (also gzip or zip archives).

    Only running activities are imported: other sports and non-activity FIT
    files (monitoring, sleep, settings) are reported as `skipped`.

    Runs are analysed with the thresholds in effect before the upload. When the
    batch moves the estimated thresholds, `thresholds_changed` is set and the
    client should call `/activities/recompute` after its last upload.
    """
    before = resolve_thresholds(session, scope).thresholds
    results = []
    for upload in files:
        data = upload.file.read(service.MAX_UPLOAD_BYTES + 1)
        name = (upload.filename or "activity").split("/")[-1].split("\\")[-1]
        results.extend(service.ingest_upload(session, scope, name, data))
    changed = False
    if any(r.status == "created" for r in results):
        after = resolve_thresholds(session, scope).thresholds
        changed = thresholds_differ(before, after)
    return UploadResponse(results=results, thresholds_changed=changed)


@router.post("/recompute", response_model=RecomputeResult)
def recompute_activities(session: SessionDep, scope: ScopeDep) -> Any:
    """Recompute every activity's metrics with the current thresholds."""
    return RecomputeResult(updated=service.recompute_all(session, scope))


@router.get("/{id}", response_model=ActivityDetail)
def read_activity(session: SessionDep, scope: ScopeDep, id: uuid.UUID) -> Any:
    """Activity summary with laps, km splits, zones and coaching insights."""
    activity = _get_activity(session, scope, id)
    return service.activity_detail(session, scope, activity)


@router.get("/{id}/streams", response_model=ActivityStreams)
def read_activity_streams(session: SessionDep, scope: ScopeDep, id: uuid.UUID) -> Any:
    """Full-resolution telemetry channels (columnar)."""
    activity = _get_activity(session, scope, id)
    payload = service.activity_streams(session, scope, activity)
    if payload is None:
        raise HTTPException(status_code=404, detail="Streams not found")
    return payload


@router.get(
    "/{id}/file",
    response_class=Response,
    responses={
        200: {
            "content": {
                "application/vnd.garmin.tcx+xml": {},
                "application/vnd.ant.fit": {},
            }
        }
    },
)
def download_activity_file(
    session: SessionDep, scope: ScopeDep, id: uuid.UUID
) -> Response:
    """Download the original uploaded file (TCX or FIT)."""
    activity = _get_activity(session, scope, id)
    stored = session.get(ActivityFile, activity.id)
    if stored is None or stored.tenant_id != scope.tenant_id:
        raise HTTPException(status_code=404, detail="Original file not available")
    content = gzip.decompress(stored.content_gzip)
    is_fit = looks_like_fit(content)
    ext = ".fit" if is_fit else ".tcx"
    base = stored.filename.removesuffix(".gz")
    filename = base if base.lower().endswith(ext) else f"{base}{ext}"
    safe = (
        "".join(c for c in filename if c.isalnum() or c in "._- ") or f"activity{ext}"
    )
    return Response(
        content=content,
        media_type="application/vnd.ant.fit"
        if is_fit
        else "application/vnd.garmin.tcx+xml",
        headers={"Content-Disposition": f'attachment; filename="{safe}"'},
    )


@router.patch("/{id}", response_model=ActivityPublic)
def update_activity(
    session: SessionDep, scope: ScopeDep, id: uuid.UUID, activity_in: ActivityUpdate
) -> Any:
    """Rename, annotate or re-classify an activity."""
    activity = _get_activity(session, scope, id)
    activity.sqlmodel_update(activity_in.model_dump(exclude_unset=True))
    session.add(activity)
    session.commit()
    session.refresh(activity)
    return activity


@router.delete("/{id}")
def delete_activity(session: SessionDep, scope: ScopeDep, id: uuid.UUID) -> Message:
    activity = _get_activity(session, scope, id)
    session.delete(activity)
    session.commit()
    return Message(message="Activity deleted successfully")
