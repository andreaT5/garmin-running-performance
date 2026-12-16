"""Athlete-level analytics: overview, trends, fitness (PMC), records."""

import statistics
from collections import defaultdict
from collections.abc import Sequence
from datetime import date, datetime, timedelta, tzinfo
from typing import Any

from sqlmodel import Session, col

from app.analytics.insights import GlobalContext, global_insights
from app.analytics.load import FitnessPoint, fitness_series, monotony
from app.analytics.metrics import BEST_EFFORT_DISTANCES, MEAN_MAX_DURATIONS
from app.analytics.performance import (
    RACE_DISTANCES,
    riegel,
    time_for_vdot,
    training_paces,
)
from app.models import WORKOUT_TYPES, Activity
from app.services.scope import TenantScope, deferred
from app.services.thresholds import best_vdot, resolve_thresholds

EASY_TYPES = {"easy", "long", "recovery"}


# ---------------------------------------------------------------------------
# Loading helpers
# ---------------------------------------------------------------------------


def load_activities(
    session: Session, scope: TenantScope, heavy: bool = False
) -> Sequence[Activity]:
    stmt = scope.select(Activity).order_by(col(Activity.start_time))
    if not heavy:
        stmt = stmt.options(
            *deferred(
                Activity.route_preview,
                Activity.mean_max_power,
                Activity.mean_max_speed,
            )
        )
    return session.exec(stmt).all()


def local_date(a: Activity, tz: tzinfo) -> date:
    return a.start_time.astimezone(tz).date()


def week_start(d: date) -> date:
    return d - timedelta(days=d.weekday())


def month_start(d: date) -> date:
    return d.replace(day=1)


def _median(values: list[float]) -> float | None:
    return statistics.median(values) if values else None


def _weighted(pairs: list[tuple[float | None, float]]) -> float | None:
    num = den = 0.0
    for value, weight in pairs:
        if value is None or weight <= 0:
            continue
        num += value * weight
        den += weight
    return num / den if den > 0 else None


# ---------------------------------------------------------------------------
# Daily series / fitness
# ---------------------------------------------------------------------------


def daily_series(
    activities: Sequence[Activity], tz: tzinfo, end: date
) -> list[tuple[date, dict[str, float], FitnessPoint]]:
    if not activities:
        return []
    start = min(local_date(a, tz) for a in activities)
    start = min(start, end)
    by_day: dict[date, dict[str, float]] = defaultdict(
        lambda: {"load": 0.0, "distance_m": 0.0, "moving_time_s": 0.0, "count": 0}
    )
    for a in activities:
        d = local_date(a, tz)
        row = by_day[d]
        row["load"] += a.training_load or 0.0
        row["distance_m"] += a.distance_m
        row["moving_time_s"] += a.moving_time_s
        row["count"] += 1
    days = [start + timedelta(days=i) for i in range((end - start).days + 1)]
    rows = [
        by_day.get(
            d, {"load": 0.0, "distance_m": 0.0, "moving_time_s": 0.0, "count": 0}
        )
        for d in days
    ]
    points = fitness_series([r["load"] for r in rows])
    return list(zip(days, rows, points, strict=True))


def fitness(
    session: Session, scope: TenantScope, tz: tzinfo, days: int
) -> list[dict[str, Any]]:
    today = datetime.now(tz).date()
    acts = load_activities(session, scope)
    series = daily_series(acts, tz, today)
    cutoff = today - timedelta(days=days - 1)
    return [
        {
            "date": d,
            "load": round(row["load"], 1),
            "distance_m": round(row["distance_m"], 1),
            "moving_time_s": round(row["moving_time_s"], 1),
            "count": int(row["count"]),
            "ctl": round(p.ctl, 2),
            "atl": round(p.atl, 2),
            "tsb": round(p.tsb, 2),
            "acwr": round(p.acwr, 3) if p.acwr is not None else None,
        }
        for d, row, p in series
        if d >= cutoff
    ]


# ---------------------------------------------------------------------------
# Overview
# ---------------------------------------------------------------------------


def _totals(acts: list[Activity]) -> dict[str, float]:
    return {
        "distance_m": sum(a.distance_m for a in acts),
        "moving_time_s": sum(a.moving_time_s for a in acts),
        "count": len(acts),
        "elevation_gain_m": sum(a.elevation_gain_m or 0 for a in acts),
        "training_load": sum(a.training_load or 0 for a in acts),
    }


def ef_trend_pct(acts: Sequence[Activity], tz: tzinfo, today: date) -> float | None:
    since = today - timedelta(days=56)
    pts = [
        ((local_date(a, tz) - since).days, a.efficiency_factor)
        for a in acts
        if a.efficiency_factor
        and a.workout_type in EASY_TYPES
        and local_date(a, tz) >= since
    ]
    if len(pts) < 4:
        return None
    xs = [float(p[0]) for p in pts]
    ys = [float(p[1]) for p in pts if p[1] is not None]
    if max(xs) - min(xs) < 21:
        return None
    mx, my = statistics.fmean(xs), statistics.fmean(ys)
    sxx = sum((x - mx) ** 2 for x in xs)
    if sxx == 0 or my == 0:
        return None
    slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys, strict=True)) / sxx
    return slope * 56 / my * 100


def vo2max_now_and_delta(
    acts: Sequence[Activity], tz: tzinfo, today: date
) -> tuple[float | None, float | None]:
    recent = [
        a.vo2max_estimate
        for a in acts
        if a.vo2max_estimate and (today - local_date(a, tz)).days < 30
    ]
    previous = [
        a.vo2max_estimate
        for a in acts
        if a.vo2max_estimate and 30 <= (today - local_date(a, tz)).days < 60
    ]
    if not recent:
        # fall back to the latest five estimates
        latest = [a.vo2max_estimate for a in acts if a.vo2max_estimate][-5:]
        return (_median([float(x) for x in latest if x]), None)
    now = _median([float(x) for x in recent if x])
    prev = _median([float(x) for x in previous if x])
    delta = now - prev if now is not None and prev is not None else None
    return now, delta


def overview(session: Session, scope: TenantScope, tz: tzinfo) -> dict[str, Any]:
    acts = load_activities(session, scope)
    resolved = resolve_thresholds(session, scope)
    today = datetime.now(tz).date()
    ws = week_start(today)
    lws = ws - timedelta(days=7)
    ms = month_start(today)
    ys = today.replace(month=1, day=1)

    def between(a: Activity, start: date, end: date | None = None) -> bool:
        d = local_date(a, tz)
        return d >= start and (end is None or d < end)

    series = daily_series(acts, tz, today)
    if series:
        last = series[-1][2]
        week_ago = series[-8][2] if len(series) >= 8 else series[0][2]
        fit = {
            "ctl": round(last.ctl, 2),
            "atl": round(last.atl, 2),
            "tsb": round(last.tsb, 2),
            "acwr": round(last.acwr, 3) if last.acwr is not None else None,
            "ramp_rate": round(last.ctl - week_ago.ctl, 2),
            "monotony": monotony([row["load"] for _, row, _ in series[-7:]]),
        }
    else:
        fit = {
            "ctl": 0.0,
            "atl": 0.0,
            "tsb": 0.0,
            "acwr": None,
            "ramp_rate": None,
            "monotony": None,
        }

    vo2, vo2_delta = vo2max_now_and_delta(acts, tz, today)

    # weekly distances for the last 5 weeks (oldest -> current)
    weekly = []
    for k in range(4, -1, -1):
        start = ws - timedelta(days=7 * k)
        weekly.append(
            sum(
                a.distance_m
                for a in acts
                if between(a, start, start + timedelta(days=7))
            )
        )

    last28 = [a for a in acts if (today - local_date(a, tz)).days < 28]
    zone_tot = [0.0] * 5
    for a in last28:
        for i, v in enumerate((a.hr_zones_s or [])[:5]):
            zone_tot[i] += v
    zsum = sum(zone_tot)
    cad30 = [
        a.avg_cadence_spm
        for a in acts
        if a.avg_cadence_spm and (today - local_date(a, tz)).days < 30
    ]
    week_acts = [a for a in acts if between(a, ws)]

    ctx = GlobalContext(
        n_activities=len(acts),
        ctl=float(fit["ctl"] or 0.0),
        atl=float(fit["atl"] or 0.0),
        tsb=float(fit["tsb"] or 0.0),
        acwr=fit["acwr"],
        monotony=fit["monotony"],
        weekly_distance_m=weekly,
        zone_share_low=(zone_tot[0] + zone_tot[1]) / zsum if zsum else None,
        zone_share_high=(zone_tot[3] + zone_tot[4]) / zsum if zsum else None,
        days_since_last=(today - local_date(acts[-1], tz)).days if acts else None,
        ef_trend_pct=ef_trend_pct(acts, tz, today),
        vo2max_delta=vo2_delta,
        avg_cadence_30d=_median([float(c) for c in cad30 if c]),
        longest_run_7d_m=max(
            (a.distance_m for a in acts if (today - local_date(a, tz)).days < 7),
            default=None,
        ),
        runs_last_28d=len(last28),
    )

    return {
        "this_week": _totals(week_acts),
        "last_week": _totals([a for a in acts if between(a, lws, ws)]),
        "this_month": _totals([a for a in acts if between(a, ms)]),
        "this_year": _totals([a for a in acts if between(a, ys)]),
        "all_time": _totals(list(acts)),
        "fitness": fit,
        "vo2max": vo2,
        "vo2max_delta_30d": vo2_delta,
        "vdot": resolved.vdot,
        "thresholds": resolved.effective,
        "insights": global_insights(ctx),
        "first_activity_date": local_date(acts[0], tz) if acts else None,
        "last_activity_id": acts[-1].id if acts else None,
    }


# ---------------------------------------------------------------------------
# Trends
# ---------------------------------------------------------------------------


def trends(
    session: Session,
    scope: TenantScope,
    tz: tzinfo,
    bucket: str,
    start: date | None,
    end: date | None,
) -> list[dict[str, Any]]:
    acts = load_activities(session, scope)
    today = datetime.now(tz).date()
    end = end or today
    key = week_start if bucket == "week" else month_start
    if start is None:
        start = end - (timedelta(weeks=26) if bucket == "week" else timedelta(days=730))
    start = key(start)

    buckets: list[date] = []
    cur = start
    while cur <= end:
        buckets.append(cur)
        if bucket == "week":
            cur = cur + timedelta(days=7)
        else:
            cur = (cur.replace(day=28) + timedelta(days=4)).replace(day=1)

    grouped: dict[date, list[Activity]] = defaultdict(list)
    for a in acts:
        d = local_date(a, tz)
        if start <= d <= end:
            grouped[key(d)].append(a)

    out: list[dict[str, Any]] = []
    for b in buckets:
        items = grouped.get(b, [])
        zones = [0.0] * 5
        by_type = dict.fromkeys(WORKOUT_TYPES, 0.0)
        for a in items:
            for i, v in enumerate((a.hr_zones_s or [])[:5]):
                zones[i] += v
            by_type[a.workout_type if a.workout_type in by_type else "easy"] += (
                a.distance_m
            )
        dist = sum(a.distance_m for a in items)
        mt = sum(a.moving_time_s for a in items)
        easy = [a for a in items if a.workout_type in EASY_TYPES]
        out.append(
            {
                "start": b,
                "distance_m": round(dist, 1),
                "moving_time_s": round(mt, 1),
                "count": len(items),
                "elevation_gain_m": round(
                    sum(a.elevation_gain_m or 0 for a in items), 1
                ),
                "training_load": round(sum(a.training_load or 0 for a in items), 1),
                "avg_speed_mps": dist / mt if mt > 0 else None,
                "gap_speed_mps": _weighted(
                    [(a.gap_speed_mps, a.moving_time_s) for a in items]
                ),
                "avg_hr": _weighted([(a.avg_hr, a.moving_time_s) for a in items]),
                "avg_cadence_spm": _weighted(
                    [(a.avg_cadence_spm, a.moving_time_s) for a in items]
                ),
                "avg_stride_m": _weighted(
                    [(a.avg_stride_m, a.moving_time_s) for a in items]
                ),
                "avg_power_w": _weighted(
                    [(a.avg_power_w, a.moving_time_s) for a in items]
                ),
                "efficiency_factor": _weighted(
                    [(a.efficiency_factor, a.moving_time_s) for a in (easy or items)]
                ),
                "decoupling_pct": _median(
                    [
                        float(a.decoupling_pct)
                        for a in items
                        if a.decoupling_pct is not None
                    ]
                ),
                "vo2max": _median(
                    [float(a.vo2max_estimate) for a in items if a.vo2max_estimate]
                ),
                "longest_m": max((a.distance_m for a in items), default=0.0),
                "hr_zones_s": [round(z, 1) for z in zones],
                "distance_by_type": {k: round(v, 1) for k, v in by_type.items()},
            }
        )
    return out


# ---------------------------------------------------------------------------
# Records
# ---------------------------------------------------------------------------


def _key(distance: float) -> str:
    return str(int(distance) if float(distance).is_integer() else distance)


def _fastest(items: list[dict[str, Any]]) -> dict[str, Any] | None:
    return min(items, key=lambda item: item["value"]) if items else None


def records(session: Session, scope: TenantScope, tz: tzinfo) -> dict[str, Any]:
    acts = load_activities(session, scope, heavy=True)
    resolved = resolve_thresholds(session, scope)
    today = datetime.now(tz).date()

    best_efforts: list[dict[str, Any]] = []
    for distance, label in BEST_EFFORT_DISTANCES:
        k = _key(distance)
        entries: list[dict[str, Any]] = [
            {
                "value": float(a.best_efforts[k]["time_s"]),
                "activity_id": a.id,
                "date": local_date(a, tz),
                "start_s": a.best_efforts[k].get("start_s"),
            }
            for a in acts
            if a.best_efforts and k in a.best_efforts
        ]

        monthly: dict[date, dict[str, Any]] = {}
        for e in entries:
            m = month_start(e["date"])
            if m not in monthly or e["value"] < monthly[m]["value"]:
                monthly[m] = e
        best_efforts.append(
            {
                "distance_m": distance,
                "label": label,
                "all_time": _fastest(entries),
                "last_365": _fastest(
                    [e for e in entries if (today - e["date"]).days < 365]
                ),
                "last_90": _fastest(
                    [e for e in entries if (today - e["date"]).days < 90]
                ),
                "history": [monthly[m] for m in sorted(monthly)],
            }
        )

    def curves(attr: str) -> dict[str, list[dict[str, Any]]]:
        windows = {"all_time": 10**6, "last_365": 365, "last_90": 90}
        out: dict[str, list[dict[str, Any]]] = {}
        for name, days in windows.items():
            pts: list[dict[str, Any]] = []
            for duration in MEAN_MAX_DURATIONS:
                k = str(duration)
                top: dict[str, Any] | None = None
                for a in acts:
                    mm = getattr(a, attr) or {}
                    if k not in mm or (today - local_date(a, tz)).days >= days:
                        continue
                    v = float(mm[k])
                    if top is None or v > top["value"]:
                        top = {
                            "duration_s": duration,
                            "value": v,
                            "activity_id": a.id,
                            "date": local_date(a, tz),
                        }
                if top:
                    pts.append(top)
            out[name] = pts
        return out

    vdot = resolved.vdot
    source = resolved.vdot_source
    if vdot is None:
        # fall back to all-time efforts
        vdot, source = best_vdot([(a.id, a.start_time, a.best_efforts) for a in acts])

    vo2_now, _ = vo2max_now_and_delta(acts, tz, today)
    predictions = []
    for distance, label in RACE_DISTANCES:
        predictions.append(
            {
                "distance_m": distance,
                "label": label,
                "vdot_time_s": round(time_for_vdot(vdot, distance), 1)
                if vdot
                else None,
                "riegel_time_s": round(
                    riegel(source["time_s"], source["distance_m"], distance), 1
                )
                if source
                else None,
                "vo2max_time_s": round(time_for_vdot(vo2_now, distance), 1)
                if vo2_now
                else None,
            }
        )

    pace_ref = vdot or vo2_now
    return {
        "best_efforts": best_efforts,
        "power_curve": curves("mean_max_power"),
        "speed_curve": curves("mean_max_speed"),
        "vdot": vdot,
        "vdot_source": (
            {
                "value": source["value"],
                "activity_id": source["activity_id"],
                "date": source["date"],
                "start_s": source.get("start_s"),
            }
            if source
            else None
        ),
        "vdot_effort_distance_m": source["distance_m"] if source else None,
        "vdot_effort_time_s": source["time_s"] if source else None,
        "vo2max_estimate": vo2_now,
        "predictions": predictions,
        "training_paces": training_paces(pace_ref) if pace_ref else [],
    }


# ---------------------------------------------------------------------------
# Scatter points
# ---------------------------------------------------------------------------


def activity_points(
    session: Session, scope: TenantScope, start: date | None, tz: tzinfo
) -> list[Activity]:
    acts = load_activities(session, scope)
    if start is None:
        return list(acts)
    return [a for a in acts if local_date(a, tz) >= start]
