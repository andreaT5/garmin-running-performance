"""Resolve the athlete's effective physiological thresholds.

Explicit profile values win; otherwise values are estimated from the
athlete's own recent data, with conservative population defaults last.
"""

import statistics
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlmodel import Session, col, select

from app.analytics.performance import (
    tanaka_max_hr,
    threshold_speed_from_vdot,
    vdot_from_performance,
)
from app.analytics.zones import (
    HR_ZONE_NAMES,
    PACE_ZONE_NAMES,
    POWER_ZONE_NAMES,
    Thresholds,
    bands,
    hr_zone_cuts,
    pace_zone_cuts,
    power_zone_cuts,
)
from app.models import Activity, AthleteProfile
from app.services.scope import TenantScope, deferred

RECENT_DAYS = 180
VDOT_MIN_DISTANCE_M = 1500.0
VDOT_MIN_TIME_S = 180.0


@dataclass
class ResolvedThresholds:
    thresholds: Thresholds
    effective: dict[str, Any]
    vdot: float | None
    vdot_source: dict[str, Any] | None


def get_profile(session: Session, scope: TenantScope) -> AthleteProfile | None:
    return session.exec(scope.select(AthleteProfile)).first()


def best_vdot(
    rows: list[tuple[Any, datetime, dict[str, Any] | None]],
) -> tuple[float | None, dict[str, Any] | None]:
    """Highest VDOT across best efforts. ``rows`` = (activity_id, start, efforts)."""
    best: float | None = None
    source: dict[str, Any] | None = None
    for activity_id, start, efforts in rows:
        for dist_key, effort in (efforts or {}).items():
            distance = float(dist_key)
            time_s = float(effort["time_s"])
            if distance < VDOT_MIN_DISTANCE_M or time_s < VDOT_MIN_TIME_S:
                continue
            vdot = vdot_from_performance(distance, time_s)
            if vdot is not None and (best is None or vdot > best):
                best = vdot
                source = {
                    "value": vdot,
                    "activity_id": activity_id,
                    "date": start.date(),
                    "distance_m": distance,
                    "time_s": time_s,
                    "start_s": effort.get("start_s"),
                }
    return best, source


def resolve_thresholds(
    session: Session, scope: TenantScope, at: datetime | None = None
) -> ResolvedThresholds:
    profile = get_profile(session, scope)

    latest = session.exec(
        scope.select(Activity).order_by(col(Activity.start_time).desc()).limit(1)
    ).first()
    reference = at or (latest.start_time if latest else datetime.now(UTC))
    window_start = reference - timedelta(days=RECENT_DAYS)

    recent = session.exec(
        scope.select(Activity)
        .where(
            Activity.start_time >= window_start,
            Activity.start_time <= reference + timedelta(seconds=1),
        )
        .options(
            *deferred(
                Activity.route_preview,
                Activity.mean_max_speed,
            )
        )
    ).all()

    effective: dict[str, Any] = {}

    # Max HR -------------------------------------------------------------------
    if profile and profile.max_hr:
        max_hr, src = float(profile.max_hr), "profile"
    else:
        all_max = sorted(
            (
                float(v)
                for v in session.exec(
                    select(Activity.max_hr).where(
                        Activity.tenant_id == scope.tenant_id,
                        Activity.user_id == scope.user_id,
                        col(Activity.max_hr).is_not(None),
                    )
                ).all()
                if v is not None
            ),
            reverse=True,
        )
        if all_max and all_max[0] >= 150:
            # Discard a single outlier spike (strap artefacts)
            top = (
                all_max[1]
                if len(all_max) > 1 and all_max[0] - all_max[1] > 10
                else all_max[0]
            )
            max_hr, src = top, "estimated"
        elif profile and profile.birth_year:
            max_hr = tanaka_max_hr(reference.year - profile.birth_year)
            src = "estimated"
        else:
            max_hr, src = 190.0, "default"
    effective["max_hr"] = {"value": round(max_hr, 1), "source": src}

    # Resting HR ---------------------------------------------------------------
    if profile and profile.resting_hr:
        resting, src = float(profile.resting_hr), "profile"
    else:
        resting, src = 60.0, "default"
    effective["resting_hr"] = {"value": resting, "source": src}

    # LTHR ---------------------------------------------------------------------
    if profile and profile.lthr:
        lthr, src = float(profile.lthr), "profile"
    else:
        lthr = 0.9 * max_hr
        src = "estimated" if effective["max_hr"]["source"] != "default" else "default"
    effective["lthr"] = {"value": round(lthr, 1), "source": src}

    # VDOT & threshold speed ---------------------------------------------------
    vdot, vdot_source = best_vdot(
        [(r.id, r.start_time, r.best_efforts) for r in recent]
    )
    if profile and profile.threshold_speed_mps:
        thr_speed, src = float(profile.threshold_speed_mps), "profile"
    elif vdot:
        thr_speed, src = threshold_speed_from_vdot(vdot), "estimated"
    else:
        speeds = [float(r.avg_speed_mps) for r in recent if r.avg_speed_mps]
        if speeds:
            thr_speed, src = statistics.median(speeds) * 1.2, "estimated"
        else:
            thr_speed, src = 1000.0 / 300.0, "default"  # 5:00/km
    effective["threshold_speed_mps"] = {"value": round(thr_speed, 4), "source": src}

    # Critical power -----------------------------------------------------------
    cp: float | None = None
    if profile and profile.critical_power_w:
        cp = float(profile.critical_power_w)
        effective["critical_power_w"] = {"value": cp, "source": "profile"}
    else:
        candidates: list[float] = []
        for r in recent:
            mm = r.mean_max_power or {}
            if "3600" in mm:
                candidates.append(float(mm["3600"]))
            if "1200" in mm:
                candidates.append(0.95 * float(mm["1200"]))
        if candidates:
            cp = max(candidates)
            effective["critical_power_w"] = {
                "value": round(cp, 1),
                "source": "estimated",
            }
        else:
            effective["critical_power_w"] = None

    effective["vdot"] = round(vdot, 2) if vdot else None

    thresholds = Thresholds(
        max_hr=max_hr,
        resting_hr=min(resting, max_hr - 20),
        lthr=lthr,
        threshold_speed_mps=thr_speed,
        critical_power_w=cp,
        hr_zone_method=(profile.hr_zone_method if profile else "max_hr") or "max_hr",
        sex=profile.sex if profile else None,
    )
    return ResolvedThresholds(
        thresholds=thresholds, effective=effective, vdot=vdot, vdot_source=vdot_source
    )


def zone_bands(th: Thresholds) -> dict[str, list[dict[str, object]]]:
    return {
        "hr_zones": bands(hr_zone_cuts(th), HR_ZONE_NAMES),
        "pace_zones": bands(pace_zone_cuts(th), PACE_ZONE_NAMES),
        "power_zones": bands(power_zone_cuts(th), POWER_ZONE_NAMES),
    }
