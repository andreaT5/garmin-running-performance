"""Activity ingestion, (re)computation and detail assembly."""

import gzip
import hashlib
import io
import statistics
import zipfile
from datetime import datetime, timedelta
from typing import Any

import numpy as np
from sqlmodel import Session, col, select

from app.analytics.fit import FitParseError, FitSkipped, looks_like_fit, parse_fit
from app.analytics.insights import Baseline, PersonalRecord, activity_insights
from app.analytics.metrics import (
    BEST_EFFORT_DISTANCES,
    Series,
    build_series,
    classify_workout,
    range_metrics,
    splits,
    stream_payload,
    summarise,
)
from app.analytics.tcx import ParsedActivity, TcxParseError, parse_tcx
from app.analytics.zones import Thresholds
from app.models import (
    Activity,
    ActivityFile,
    ActivityStream,
    Lap,
    UploadResult,
)
from app.services.scope import TenantScope, deferred
from app.services.thresholds import resolve_thresholds, zone_bands

MAX_UPLOAD_BYTES = 50 * 1024 * 1024
MAX_DECOMPRESSED_BYTES = 200 * 1024 * 1024
MAX_ARCHIVE_ENTRIES = 2000

EFFORT_LABELS = {
    str(int(d) if float(d).is_integer() else d): label
    for d, label in BEST_EFFORT_DISTANCES
}

LAP_COMPUTED_FIELDS = (
    "moving_time_s",
    "avg_speed_mps",
    "max_speed_mps",
    "gap_speed_mps",
    "avg_hr",
    "max_hr",
    "avg_cadence_spm",
    "avg_power_w",
    "max_power_w",
    "avg_stride_m",
    "elevation_gain_m",
    "elevation_loss_m",
)


class UploadError(ValueError):
    pass


# ---------------------------------------------------------------------------
# File handling
# ---------------------------------------------------------------------------


def _read_limited(stream: io.BufferedIOBase | Any, limit: int) -> bytes:
    data = stream.read(limit + 1)
    if len(data) > limit:
        raise UploadError("Decompressed file is too large")
    return bytes(data)


ACTIVITY_SUFFIXES = (".tcx", ".tcx.gz", ".fit", ".fit.gz")


def extract_payloads(filename: str, data: bytes) -> list[tuple[str, bytes]]:
    """Return ``(name, bytes)`` pairs from a TCX/FIT file, its .gz, or a .zip."""
    if len(data) > MAX_UPLOAD_BYTES:
        raise UploadError("File exceeds the 50 MB upload limit")
    if data[:4] == b"PK\x03\x04":
        out: list[tuple[str, bytes]] = []
        total = 0
        try:
            with zipfile.ZipFile(io.BytesIO(data)) as zf:
                entries = [
                    i
                    for i in zf.infolist()
                    if not i.is_dir()
                    and i.filename.lower().endswith(ACTIVITY_SUFFIXES)
                    and not i.filename.split("/")[-1].startswith(".")
                ]
                if len(entries) > MAX_ARCHIVE_ENTRIES:
                    raise UploadError("Archive contains too many files")
                for info in entries:
                    total += info.file_size
                    if total > MAX_DECOMPRESSED_BYTES:
                        raise UploadError("Archive content is too large")
                    with zf.open(info) as fh:
                        raw = _read_limited(fh, MAX_DECOMPRESSED_BYTES)
                    name = info.filename.split("/")[-1]
                    if raw[:2] == b"\x1f\x8b":
                        raw = _read_limited(
                            gzip.GzipFile(fileobj=io.BytesIO(raw)),
                            MAX_DECOMPRESSED_BYTES,
                        )
                    out.append((name, raw))
                is_garmin_export = not out and any(
                    n.startswith("DI_CONNECT/") for n in zf.namelist()
                )
        except zipfile.BadZipFile as exc:
            raise UploadError("Invalid zip archive") from exc
        if is_garmin_export:
            raise UploadError(
                "This is a full Garmin account export: import it from the web app,"
                " which extracts the running activities in your browser"
            )
        if not out:
            raise UploadError("The archive does not contain any .tcx or .fit file")
        return out
    if data[:2] == b"\x1f\x8b":
        try:
            raw = _read_limited(
                gzip.GzipFile(fileobj=io.BytesIO(data)), MAX_DECOMPRESSED_BYTES
            )
        except (OSError, EOFError) as exc:
            raise UploadError("Invalid gzip file") from exc
        return [(filename.removesuffix(".gz"), raw)]
    return [(filename, data)]


# ---------------------------------------------------------------------------
# Computation
# ---------------------------------------------------------------------------


def _offsets(parsed: ParsedActivity) -> list[float]:
    t0 = parsed.time[0]
    return [(t - t0).total_seconds() for t in parsed.time]


def series_from_stream(stream: ActivityStream) -> Series:
    return build_series(
        stream.time_s,
        stream.distance_m,
        stream.latitude,
        stream.longitude,
        stream.altitude_m,
        stream.heart_rate,
        stream.speed_mps,
        stream.cadence_spm,
        stream.power_w,
    )


def _part_of_day(start: datetime, longitude: float | None) -> str:
    # Approximate local solar time from longitude (TCX timestamps are UTC)
    offset_h = round((longitude or 0.0) / 15.0)
    hour = (start + timedelta(hours=offset_h)).hour
    if 5 <= hour < 11:
        return "Morning"
    if 11 <= hour < 14:
        return "Lunch"
    if 14 <= hour < 18:
        return "Afternoon"
    if 18 <= hour < 22:
        return "Evening"
    return "Night"


def _auto_name(parsed: ParsedActivity, workout_type: str) -> str:
    lon = next((v for v in parsed.longitude if v is not None), None)
    sport = "Run" if parsed.sport.lower() == "running" else parsed.sport
    part = _part_of_day(parsed.start_time, lon)
    suffix = {
        "intervals": " · Intervals",
        "tempo": " · Tempo",
        "long": " · Long run",
        "recovery": " · Recovery",
    }.get(workout_type, "")
    return f"{part} {sport}{suffix}"


def _lap_mask(s: Series, start: float, end: float) -> np.ndarray[Any, Any]:
    return (s.t >= start - 1e-6) & (s.t <= end + 1e-6)


def _classify(
    s: Series, th: Thresholds, summary: dict[str, Any], laps: list[dict[str, Any]]
) -> str:
    return classify_workout(
        s,
        th,
        summary["moving_time_s"],
        summary["distance_m"],
        [float(lap["avg_speed_mps"] or 0) for lap in laps],
        [float(lap["distance_m"] or 0) for lap in laps],
    )


def compute_parsed(
    parsed: ParsedActivity, th: Thresholds
) -> tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]], Series]:
    offsets = _offsets(parsed)
    stream = {
        "time_s": offsets,
        "distance_m": parsed.distance_m,
        "latitude": parsed.latitude
        if any(v is not None for v in parsed.latitude)
        else None,
        "longitude": parsed.longitude
        if any(v is not None for v in parsed.longitude)
        else None,
        "altitude_m": parsed.altitude_m
        if any(v is not None for v in parsed.altitude_m)
        else None,
        "heart_rate": parsed.heart_rate
        if any(v is not None for v in parsed.heart_rate)
        else None,
        "speed_mps": parsed.speed_mps
        if any(v is not None for v in parsed.speed_mps)
        else None,
        "cadence_spm": parsed.cadence_spm
        if any(v is not None for v in parsed.cadence_spm)
        else None,
        "power_w": parsed.power_w
        if any(v is not None for v in parsed.power_w)
        else None,
    }
    s = build_series(
        offsets,
        parsed.distance_m,
        parsed.latitude,
        parsed.longitude,
        parsed.altitude_m,
        parsed.heart_rate,
        parsed.speed_mps,
        parsed.cadence_spm,
        parsed.power_w,
    )
    # Persist the cleaned (gap-filled, monotonic) distance
    stream["distance_m"] = [round(float(v), 2) for v in s.dist.tolist()]
    summary = summarise(s, th)

    laps: list[dict[str, Any]] = []
    for i, lap in enumerate(parsed.laps):
        if lap.last_point <= lap.first_point:
            continue
        start = offsets[lap.first_point]
        end = offsets[lap.last_point - 1]
        m = range_metrics(s, _lap_mask(s, start, end))
        if not m:
            continue
        distance = lap.distance_m if lap.distance_m > 0 else float(m["distance_m"] or 0)
        moving = float(m["moving_time_s"] or 0)
        laps.append(
            {
                "lap_index": i,
                "start_time": lap.start_time,
                "start_offset_s": start,
                "end_offset_s": end,
                "start_distance_m": float(m["start_distance_m"] or 0),
                "duration_s": lap.total_time_s or (end - start),
                "distance_m": distance,
                "calories": lap.calories,
                "intensity": lap.intensity,
                "trigger_method": lap.trigger_method,
                **{k: m.get(k) for k in LAP_COMPUTED_FIELDS},
                "avg_speed_mps": distance / moving if moving > 0 else None,
            }
        )

    summary["calories"] = sum(lap.calories or 0 for lap in parsed.laps) or None
    summary["workout_type_auto"] = _classify(s, th, summary, laps)
    return summary, stream, laps, s


# ---------------------------------------------------------------------------
# Ingestion
# ---------------------------------------------------------------------------


def ingest_upload(
    session: Session, scope: TenantScope, filename: str, data: bytes
) -> list[UploadResult]:
    try:
        payloads = extract_payloads(filename, data)
    except UploadError as exc:
        return [UploadResult(filename=filename, status="error", message=str(exc))]

    results: list[UploadResult] = []
    resolved = resolve_thresholds(session, scope)
    for name, payload in payloads:
        results.extend(_ingest_file(session, scope, name, payload, resolved.thresholds))
    return results


def parse_activity_file(payload: bytes) -> list[ParsedActivity]:
    """Dispatch on content (not extension): FIT has a binary signature."""
    if looks_like_fit(payload):
        return parse_fit(payload)
    return parse_tcx(payload)


def _ingest_file(
    session: Session, scope: TenantScope, name: str, payload: bytes, th: Thresholds
) -> list[UploadResult]:
    digest = hashlib.sha256(payload).hexdigest()
    existing = session.exec(
        scope.select(Activity).where(Activity.file_hash == digest)
    ).first()
    if existing:
        return [
            UploadResult(
                filename=name,
                status="duplicate",
                activity_id=existing.id,
                message="This file was already uploaded",
            )
        ]
    try:
        parsed_list = parse_activity_file(payload)
    except FitSkipped as exc:
        return [UploadResult(filename=name, status="skipped", message=str(exc))]
    except (TcxParseError, FitParseError) as exc:
        return [UploadResult(filename=name, status="error", message=str(exc))]

    results: list[UploadResult] = []
    for idx, parsed in enumerate(parsed_list):
        dup = session.exec(
            scope.select(Activity).where(
                Activity.start_time >= parsed.start_time - timedelta(seconds=2),
                Activity.start_time <= parsed.start_time + timedelta(seconds=2),
            )
        ).first()
        if dup:
            results.append(
                UploadResult(
                    filename=name,
                    status="duplicate",
                    activity_id=dup.id,
                    message="An activity with the same start time already exists",
                )
            )
            continue
        try:
            activity = _create_activity(
                session,
                scope,
                parsed,
                th,
                name,
                digest if idx == 0 else f"{digest[:60]}{idx:04d}",
                payload if idx == 0 else None,
            )
        except Exception as exc:  # defensive: never fail the whole batch
            session.rollback()
            results.append(
                UploadResult(
                    filename=name, status="error", message=f"Processing failed: {exc}"
                )
            )
            continue
        results.append(
            UploadResult(filename=name, status="created", activity_id=activity.id)
        )
    return results


def _create_activity(
    session: Session,
    scope: TenantScope,
    parsed: ParsedActivity,
    th: Thresholds,
    filename: str,
    digest: str,
    payload: bytes | None,
) -> Activity:
    summary, stream, laps, _ = compute_parsed(parsed, th)
    workout = summary["workout_type_auto"]
    activity = Activity(
        tenant_id=scope.tenant_id,
        user_id=scope.user_id,
        name=_auto_name(parsed, workout),
        workout_type=workout,
        sport=parsed.sport[:32],
        device=parsed.device[:255] if parsed.device else None,
        start_time=parsed.start_time,
        source_filename=filename[:255],
        file_hash=digest,
        **summary,
    )
    session.add(activity)
    session.flush()
    for lap in laps:
        session.add(Lap(tenant_id=scope.tenant_id, activity_id=activity.id, **lap))
    session.add(
        ActivityStream(activity_id=activity.id, tenant_id=scope.tenant_id, **stream)
    )
    if payload is not None:
        session.add(
            ActivityFile(
                activity_id=activity.id,
                tenant_id=scope.tenant_id,
                filename=filename[:255],
                size_bytes=len(payload),
                content_gzip=gzip.compress(payload, compresslevel=6),
            )
        )
    session.commit()
    session.refresh(activity)
    return activity


# ---------------------------------------------------------------------------
# Re-computation (after profile / threshold changes)
# ---------------------------------------------------------------------------


def recompute_all(session: Session, scope: TenantScope) -> int:
    th = resolve_thresholds(session, scope).thresholds
    activities = session.exec(
        scope.select(Activity).order_by(col(Activity.start_time))
    ).all()
    updated = 0
    for activity in activities:
        stream = session.get(ActivityStream, activity.id)
        if stream is None or stream.tenant_id != scope.tenant_id:
            continue
        s = series_from_stream(stream)
        summary = summarise(s, th)
        laps = session.exec(
            select(Lap)
            .where(Lap.activity_id == activity.id, Lap.tenant_id == scope.tenant_id)
            .order_by(col(Lap.lap_index))
        ).all()
        lap_dicts: list[dict[str, Any]] = []
        for lap in laps:
            m = range_metrics(s, _lap_mask(s, lap.start_offset_s, lap.end_offset_s))
            for k in LAP_COMPUTED_FIELDS:
                setattr(lap, k, m.get(k))
            moving = float(m.get("moving_time_s") or 0)
            lap.avg_speed_mps = lap.distance_m / moving if moving > 0 else None
            session.add(lap)
            lap_dicts.append(
                {"avg_speed_mps": lap.avg_speed_mps, "distance_m": lap.distance_m}
            )
        auto = _classify(s, th, summary, lap_dicts)
        user_overridden = activity.workout_type != activity.workout_type_auto
        for key, value in summary.items():
            setattr(activity, key, value)
        activity.workout_type_auto = auto
        if not user_overridden:
            activity.workout_type = auto
        session.add(activity)
        updated += 1
    session.commit()
    return updated


# ---------------------------------------------------------------------------
# Detail
# ---------------------------------------------------------------------------


def baseline_for(session: Session, scope: TenantScope, activity: Activity) -> Baseline:
    since = activity.start_time - timedelta(days=60)
    rows = session.exec(
        scope.select(Activity)
        .where(
            Activity.start_time >= since,
            Activity.start_time < activity.start_time,
        )
        .options(
            *deferred(
                Activity.route_preview,
                Activity.mean_max_power,
                Activity.mean_max_speed,
            )
        )
    ).all()
    efs = [
        r.efficiency_factor
        for r in rows
        if r.efficiency_factor and r.workout_type in {"easy", "long", "recovery"}
    ]
    cads = [r.avg_cadence_spm for r in rows if r.avg_cadence_spm]
    loads = [r.training_load for r in rows if r.training_load]
    vo2 = [r.vo2max_estimate for r in rows if r.vo2max_estimate]
    return Baseline(
        n=len(rows),
        median_ef=statistics.median(efs) if efs else None,
        median_cadence=statistics.median(cads) if cads else None,
        median_load=statistics.median(loads) if loads else None,
        median_vo2max=statistics.median(vo2) if vo2 else None,
    )


def personal_records_for(
    session: Session, scope: TenantScope, activity: Activity
) -> list[PersonalRecord]:
    efforts = activity.best_efforts or {}
    if not efforts:
        return []
    previous = session.exec(
        select(Activity.best_efforts).where(
            Activity.tenant_id == scope.tenant_id,
            Activity.user_id == scope.user_id,
            Activity.start_time < activity.start_time,
        )
    ).all()
    out: list[PersonalRecord] = []
    for key, effort in efforts.items():
        prev_times = [float(e[key]["time_s"]) for e in previous if e and key in e]
        if not prev_times:
            continue
        best_prev = min(prev_times)
        if float(effort["time_s"]) < best_prev:
            out.append(
                PersonalRecord(
                    label=EFFORT_LABELS.get(key, f"{key} m"),
                    time_s=float(effort["time_s"]),
                    previous_s=best_prev,
                )
            )
    return out


def activity_detail(
    session: Session, scope: TenantScope, activity: Activity
) -> dict[str, Any]:
    th = resolve_thresholds(session, scope).thresholds
    laps = session.exec(
        select(Lap)
        .where(Lap.activity_id == activity.id, Lap.tenant_id == scope.tenant_id)
        .order_by(col(Lap.lap_index))
    ).all()
    stream = session.get(ActivityStream, activity.id)
    split_rows: list[dict[str, Any]] = []
    if stream is not None and stream.tenant_id == scope.tenant_id:
        split_rows = splits(series_from_stream(stream))
    data = activity.model_dump()
    lap_dicts = [lap.model_dump() for lap in laps]
    insights = activity_insights(
        data,
        baseline_for(session, scope, activity),
        personal_records_for(session, scope, activity),
        laps=lap_dicts,
        threshold_speed_mps=th.threshold_speed_mps,
    )
    z = zone_bands(th)
    return {
        **data,
        "laps": lap_dicts,
        "splits": split_rows,
        "insights": insights,
        "hr_zone_bands": z["hr_zones"],
        "pace_zone_bands": z["pace_zones"],
        "power_zone_bands": z["power_zones"],
    }


def activity_streams(
    session: Session, scope: TenantScope, activity: Activity
) -> dict[str, Any] | None:
    stream = session.get(ActivityStream, activity.id)
    if stream is None or stream.tenant_id != scope.tenant_id:
        return None
    return stream_payload(series_from_stream(stream))
