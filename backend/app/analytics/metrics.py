"""Per-activity metric computation.

The pipeline works on columnar sample arrays (one entry per trackpoint):

1. :func:`build_series` cleans the raw channels (gap filling, monotonic
   distance, pause detection), smooths altitude and derives grade,
   grade-adjusted speed (GAP) and stride length.
2. :func:`summarise` turns a series into summary metrics, zone times, best
   efforts, mean-maximal curves and load scores.
3. :func:`lap_metrics` / :func:`splits` compute per-lap and per-km tables.

Conventions: SI units everywhere (m, s, m/s, bpm, steps/min, W).
"""

import math
from dataclasses import dataclass
from typing import Any

import numpy as np
from numpy.typing import NDArray

from app.analytics.zones import (
    Thresholds,
    hr_zone_cuts,
    pace_zone_cuts,
    power_zone_cuts,
)

FArr = NDArray[np.float64]
BArr = NDArray[np.bool_]

PAUSE_GAP_S = 10.0
MOVING_SPEED_MPS = 0.6
MIN_RUN_CADENCE = 60.0
EARTH_RADIUS_M = 6_371_008.8

BEST_EFFORT_DISTANCES: tuple[tuple[float, str], ...] = (
    (400.0, "400 m"),
    (800.0, "800 m"),
    (1000.0, "1 km"),
    (1609.344, "1 mile"),
    (3000.0, "3 km"),
    (5000.0, "5 km"),
    (10000.0, "10 km"),
    (15000.0, "15 km"),
    (21097.5, "Half marathon"),
    (30000.0, "30 km"),
    (42195.0, "Marathon"),
)

MEAN_MAX_DURATIONS: tuple[int, ...] = (
    5,
    10,
    15,
    20,
    30,
    45,
    60,
    90,
    120,
    180,
    240,
    300,
    420,
    600,
    900,
    1200,
    1800,
    2400,
    3600,
    5400,
    7200,
    10800,
    14400,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def to_array(values: list[float | None] | None, n: int) -> FArr:
    if values is None:
        return np.full(n, np.nan)
    return np.array([np.nan if v is None else v for v in values], dtype=np.float64)


def coverage(arr: FArr) -> float:
    return float(np.count_nonzero(~np.isnan(arr))) / max(arr.size, 1)


def fill_gaps(x: FArr, y: FArr) -> FArr:
    """Linear interpolation of NaNs in ``y`` over ``x`` (edges are held)."""
    valid = ~np.isnan(y)
    if valid.all() or not valid.any():
        return y.copy()
    return np.interp(x, x[valid], y[valid])


def rolling_mean(y: FArr, window: int) -> FArr:
    """Centered NaN-aware rolling mean over ``window`` samples."""
    if window <= 1 or y.size == 0:
        return y.copy()
    valid = ~np.isnan(y)
    values = np.where(valid, y, 0.0)
    kernel = np.ones(window)
    sums = np.convolve(values, kernel, mode="same")
    counts = np.convolve(valid.astype(np.float64), kernel, mode="same")
    with np.errstate(invalid="ignore", divide="ignore"):
        out = sums / counts
    out[counts == 0] = np.nan
    return out


def weighted_mean(values: FArr, weights: FArr) -> float | None:
    mask = ~np.isnan(values) & (weights > 0)
    if not mask.any():
        return None
    total = float(weights[mask].sum())
    if total <= 0:
        return None
    return float((values[mask] * weights[mask]).sum() / total)


def nanmax(values: FArr) -> float | None:
    if values.size == 0 or np.isnan(values).all():
        return None
    return float(np.nanmax(values))


def haversine_cumulative(lat: FArr, lon: FArr) -> FArr:
    lat_f = fill_gaps(np.arange(lat.size, dtype=np.float64), lat)
    lon_f = fill_gaps(np.arange(lon.size, dtype=np.float64), lon)
    phi = np.radians(lat_f)
    lam = np.radians(lon_f)
    dphi = np.diff(phi)
    dlam = np.diff(lam)
    a = (
        np.sin(dphi / 2) ** 2
        + np.cos(phi[:-1]) * np.cos(phi[1:]) * np.sin(dlam / 2) ** 2
    )
    seg = 2 * EARTH_RADIUS_M * np.arcsin(np.sqrt(np.clip(a, 0, 1)))
    return np.concatenate([[0.0], np.cumsum(np.nan_to_num(seg))])


def gap_factor(grade: FArr) -> FArr:
    """Relative energy cost of running on a gradient vs flat ground.

    Quadratic approximation of the empirical metabolic-cost curve (Minetti
    et al. 2002), damped on descents to match real-world running data: minimum
    cost (~0.87) around -9 %, ~1.48 at +10 %.
    """
    g = np.clip(grade * 100.0, -35.0, 35.0)
    return 1.0 + 0.0303 * g + 0.00175 * g * g


def elevation_gain_loss(alt: FArr, threshold: float = 1.0) -> tuple[float, float]:
    """Hysteresis-filtered cumulative climb/descent of a smoothed profile."""
    values = alt[~np.isnan(alt)]
    if values.size < 2:
        return 0.0, 0.0
    gain = loss = 0.0
    ref = float(values[0])
    for v in values[1:]:
        diff = float(v) - ref
        if diff >= threshold:
            gain += diff
            ref = float(v)
        elif diff <= -threshold:
            loss -= diff
            ref = float(v)
    return gain, loss


# ---------------------------------------------------------------------------
# Series
# ---------------------------------------------------------------------------


@dataclass
class Series:
    t: FArr  # elapsed seconds from first sample
    dt: FArr  # time weight of each sample (pauses removed)
    active_t: FArr  # cumulative time with pauses compressed
    dist: FArr
    lat: FArr
    lon: FArr
    alt: FArr  # smoothed altitude
    hr: FArr
    speed: FArr
    cadence: FArr
    power: FArr
    grade: FArr  # fraction (0.05 = 5 %)
    gap_speed: FArr
    stride: FArr
    moving: BArr
    has_gps: bool
    has_hr: bool
    has_cadence: bool
    has_power: bool
    has_altitude: bool

    @property
    def n(self) -> int:
        return int(self.t.size)

    @property
    def moving_dt(self) -> FArr:
        return np.where(self.moving, self.dt, 0.0)


def _odd_window(seconds: float, median_dt: float) -> int:
    w = max(int(round(seconds / max(median_dt, 0.5))), 1)
    return w if w % 2 == 1 else w + 1


def build_series(
    time_s: list[float],
    distance_m: list[float | None] | None,
    latitude: list[float | None] | None = None,
    longitude: list[float | None] | None = None,
    altitude_m: list[float | None] | None = None,
    heart_rate: list[float | None] | None = None,
    speed_mps: list[float | None] | None = None,
    cadence_spm: list[float | None] | None = None,
    power_w: list[float | None] | None = None,
) -> Series:
    n = len(time_s)
    t = np.asarray(time_s, dtype=np.float64)
    t = t - t[0]

    dt_raw = np.diff(t, prepend=t[0])
    paused = dt_raw > PAUSE_GAP_S
    dt = np.where(paused, 1.0, dt_raw)
    active_t = np.cumsum(dt)
    median_dt = float(np.median(dt_raw[1:])) if n > 1 else 1.0

    lat = to_array(latitude, n)
    lon = to_array(longitude, n)
    has_gps = coverage(lat) > 0.2 and coverage(lon) > 0.2

    dist = to_array(distance_m, n)
    if coverage(dist) < 0.2 and has_gps:
        dist = haversine_cumulative(lat, lon)
    elif coverage(dist) == 0:
        dist = np.zeros(n)
    dist = fill_gaps(t, dist)
    if np.isnan(dist[0]):
        dist[0] = 0.0
    dist = np.maximum.accumulate(np.nan_to_num(dist))

    speed = to_array(speed_mps, n)
    if coverage(speed) < 0.5:
        deriv = np.gradient(dist, active_t) if n > 2 else np.zeros(n)
        speed = rolling_mean(deriv, _odd_window(5, median_dt))
    speed = np.clip(np.nan_to_num(fill_gaps(t, speed)), 0.0, 12.0)
    speed = np.where(paused, 0.0, speed)
    moving = (speed >= MOVING_SPEED_MPS) & ~paused

    raw_alt = to_array(altitude_m, n)
    has_altitude = coverage(raw_alt) > 0.5
    if has_altitude:
        alt = rolling_mean(fill_gaps(t, raw_alt), _odd_window(9, median_dt))
    else:
        alt = np.full(n, np.nan)

    grade = np.zeros(n)
    if has_altitude and n > 2:
        half = 10.0
        lo = np.searchsorted(dist, dist - half, side="left")
        hi = np.searchsorted(dist, dist + half, side="right") - 1
        hi = np.clip(hi, 0, n - 1)
        dd = dist[hi] - dist[lo]
        da = alt[hi] - alt[lo]
        with np.errstate(invalid="ignore", divide="ignore"):
            raw_grade = np.where(dd > 4.0, da / dd, 0.0)
        grade = np.clip(
            rolling_mean(np.nan_to_num(raw_grade), _odd_window(5, median_dt)),
            -0.35,
            0.35,
        )
        grade = np.nan_to_num(grade)

    gap_speed = speed * gap_factor(grade)

    hr = to_array(heart_rate, n)
    hr = np.where((hr < 25) | (hr > 250), np.nan, hr)
    has_hr = coverage(hr) > 0.3

    cadence = to_array(cadence_spm, n)
    has_cadence = coverage(cadence) > 0.3 and bool(np.nanmax(cadence) > 0)

    power = to_array(power_w, n)
    has_power = coverage(power) > 0.3 and bool(np.nanmax(power) > 0)

    with np.errstate(invalid="ignore", divide="ignore"):
        stride = np.where(
            (cadence >= MIN_RUN_CADENCE) & moving, speed / (cadence / 60.0), np.nan
        )
    stride = np.where((stride > 0.2) & (stride < 3.5), stride, np.nan)

    return Series(
        t=t,
        dt=dt,
        active_t=active_t,
        dist=dist,
        lat=lat,
        lon=lon,
        alt=alt,
        hr=hr,
        speed=speed,
        cadence=cadence,
        power=power,
        grade=grade,
        gap_speed=gap_speed,
        stride=stride,
        moving=moving,
        has_gps=has_gps,
        has_hr=has_hr,
        has_cadence=has_cadence,
        has_power=has_power,
        has_altitude=has_altitude,
    )


# ---------------------------------------------------------------------------
# Efforts & curves
# ---------------------------------------------------------------------------


def best_efforts(s: Series) -> dict[str, dict[str, float]]:
    """Fastest time to cover each standard distance (interpolated)."""
    out: dict[str, dict[str, float]] = {}
    if s.n < 2:
        return out
    # strictly increasing for interpolation
    d = s.dist + np.arange(s.n) * 1e-6
    total = float(d[-1])
    for target, _ in BEST_EFFORT_DISTANCES:
        if target > total:
            break
        starts = np.nonzero(d + target <= total)[0]
        if starts.size == 0:
            continue
        end_t = np.interp(d[starts] + target, d, s.active_t)
        durations = end_t - s.active_t[starts]
        best = int(np.argmin(durations))
        i = int(starts[best])
        out[str(int(target) if float(target).is_integer() else target)] = {
            "time_s": round(float(durations[best]), 2),
            "start_s": round(float(s.t[i]), 2),
            "start_m": round(float(s.dist[i]), 2),
        }
    return out


def resample_1hz(s: Series, values: FArr) -> FArr:
    """Resample a channel on a uniform 1 Hz grid of active (non-paused) time."""
    if s.n < 2:
        return values.copy()
    grid = np.arange(0.0, float(s.active_t[-1]) + 1e-9, 1.0)
    filled = np.nan_to_num(fill_gaps(s.active_t, values))
    return np.asarray(np.interp(grid, s.active_t, filled), dtype=np.float64)


def mean_max(values_1hz: FArr) -> dict[str, float]:
    out: dict[str, float] = {}
    if values_1hz.size == 0:
        return out
    cs = np.concatenate([[0.0], np.cumsum(values_1hz)])
    durations: list[int] = []
    bests: list[float] = []
    for w in MEAN_MAX_DURATIONS:
        if w > values_1hz.size:
            break
        durations.append(w)
        bests.append(float(np.max(cs[w:] - cs[:-w]) / w))
    # Envelope: a shorter duration is never worse than a longer one
    for i in range(len(bests) - 2, -1, -1):
        bests[i] = max(bests[i], bests[i + 1])
    for w, best in zip(durations, bests, strict=True):
        out[str(w)] = round(best, 3)
    return out


def normalized_power(power_1hz: FArr) -> float | None:
    if power_1hz.size < 30:
        return None
    rolled = np.convolve(power_1hz, np.ones(30) / 30, mode="valid")
    return float(np.mean(rolled**4) ** 0.25)


# ---------------------------------------------------------------------------
# Summary
# ---------------------------------------------------------------------------


def zone_times(
    values: FArr, weights: FArr, cuts: list[float] | None
) -> list[float] | None:
    if not cuts:
        return None
    mask = ~np.isnan(values) & (weights > 0)
    if not mask.any():
        return None
    idx = np.digitize(values[mask], cuts)
    out = np.zeros(len(cuts) + 1)
    np.add.at(out, idx, weights[mask])
    return [round(float(x), 1) for x in out]


def _banister(hrr: FArr, sex: str | None) -> FArr:
    k1, k2 = (0.86, 1.67) if sex == "female" else (0.64, 1.92)
    return np.asarray(hrr * k1 * np.exp(k2 * hrr), dtype=np.float64)


def trimp(s: Series, th: Thresholds) -> float | None:
    if not s.has_hr:
        return None
    w = s.moving_dt
    mask = ~np.isnan(s.hr) & (w > 0)
    if not mask.any():
        return None
    hrr = np.clip((s.hr[mask] - th.resting_hr) / th.hr_reserve, 0.0, 1.0)
    return float(np.sum(w[mask] / 60.0 * _banister(hrr, th.sex)))


def hr_tss(trimp_value: float, th: Thresholds) -> float:
    """TRIMP normalised so that 1 hour at LTHR scores 100."""
    hrr_lt = np.clip((th.lthr - th.resting_hr) / th.hr_reserve, 0.05, 1.0)
    one_hour = float(60.0 * _banister(np.array([hrr_lt]), th.sex)[0])
    return 100.0 * trimp_value / one_hour if one_hour > 0 else 0.0


def decoupling(s: Series, skip_s: float = 300.0) -> float | None:
    """Aerobic decoupling (Pa:HR): drift of GAP-speed/HR between halves."""
    w = s.moving_dt
    moving_total = float(w.sum())
    if not s.has_hr or moving_total < 20 * 60:
        return None
    cum = np.cumsum(w)
    start = skip_s if moving_total > 40 * 60 else 0.0
    usable = (cum > start) & (w > 0) & ~np.isnan(s.hr)
    if usable.sum() < 60:
        return None
    mid = start + (moving_total - start) / 2
    halves = [usable & (cum <= mid), usable & (cum > mid)]
    efs: list[float] = []
    for mask in halves:
        sp = weighted_mean(np.where(mask, s.gap_speed, np.nan), w)
        hr = weighted_mean(np.where(mask, s.hr, np.nan), w)
        if not sp or not hr:
            return None
        efs.append(sp / hr)
    return float((efs[0] - efs[1]) / efs[0] * 100.0)


def vo2max_estimate(s: Series, th: Thresholds) -> float | None:
    """VO2max from the linear HR-reserve / VO2-reserve relationship.

    For every steady moving sample (after HR has stabilised) the oxygen cost
    of the grade-adjusted speed (Daniels' equation) is divided by the
    fraction of heart-rate reserve in use. The median is robust to drift
    and transients.
    """
    if not s.has_hr:
        return None
    hrr = (s.hr - th.resting_hr) / th.hr_reserve
    mask = (
        s.moving
        & (s.active_t > 300)
        & ~np.isnan(s.hr)
        & (hrr >= 0.5)
        & (hrr <= 0.95)
        & (s.gap_speed > 1.6)
        & (np.abs(s.grade) < 0.06)
    )
    if mask.sum() < 240:
        return None
    vo2 = (
        -4.60
        + 0.182258 * (s.gap_speed[mask] * 60)
        + 0.000104 * (s.gap_speed[mask] * 60) ** 2
    )
    est = 3.5 + (vo2 - 3.5) / hrr[mask]
    value = float(np.median(est))
    if not 20 <= value <= 90:
        return None
    return value


def split_type(s: Series) -> str | None:
    total = float(s.dist[-1]) if s.n else 0.0
    if total < 3000:
        return None
    d = s.dist + np.arange(s.n) * 1e-6
    t_half = float(np.interp(total / 2, d, s.active_t))
    first = t_half - float(s.active_t[0])
    second = float(s.active_t[-1]) - t_half
    if first <= 0:
        return None
    delta = (second - first) / first * 100
    if delta < -2:
        return "negative"
    if delta > 2:
        return "positive"
    return "even"


def classify_workout(
    s: Series,
    th: Thresholds,
    moving_time_s: float,
    distance_m: float,
    lap_speeds: list[float],
    lap_distances: list[float],
) -> str:
    thr = th.threshold_speed_mps
    speed_30 = rolling_mean(np.where(s.moving, s.gap_speed, np.nan), 31)
    # interval detection: repeated surges above threshold with recoveries
    above = speed_30 >= thr * 0.98
    surges = int(np.count_nonzero(np.diff(above.astype(np.int8)) == 1))
    frac_above = float(np.count_nonzero(above & s.moving)) / max(
        int(np.count_nonzero(s.moving)), 1
    )
    if len(lap_speeds) >= 4:
        lap_arr = np.array(lap_speeds)
        short_laps = sum(1 for d in lap_distances if d < 2100)
        if (
            short_laps >= 4
            and lap_arr.mean() > 0
            and lap_arr.std() / lap_arr.mean() > 0.12
        ):
            if lap_arr.max() >= thr * 0.95:
                return "intervals"
    gap = weighted_mean(s.gap_speed, s.moving_dt) or 0.0
    intensity = gap / thr if thr else 0.0
    # Duration wins over surges: a hilly long run makes GAP oscillate around
    # threshold, and a long run with a few pick-ups is still a long run.
    if moving_time_s >= 75 * 60 or distance_m >= 16000:
        return "long"
    if surges >= 4 and 0.08 <= frac_above <= 0.6:
        # Reps must be clearly faster than the recoveries (not just rolling
        # terrain nudging the effort across the threshold line)
        moving_above = above & s.moving
        moving_below = ~above & s.moving & ~np.isnan(speed_30)
        if moving_above.any() and moving_below.any():
            contrast = float(np.nanmean(speed_30[moving_above])) / max(
                float(np.nanmean(speed_30[moving_below])), 0.1
            )
            if contrast >= 1.25:
                return "intervals"
    if intensity >= 0.86 and moving_time_s >= 15 * 60:
        return "tempo"
    if intensity < 0.70 and moving_time_s < 50 * 60:
        return "recovery"
    return "easy"


def route_preview(s: Series, max_points: int = 150) -> list[list[float]] | None:
    if not s.has_gps:
        return None
    valid = np.nonzero(~np.isnan(s.lat) & ~np.isnan(s.lon))[0]
    if valid.size < 2:
        return None
    step = max(int(math.ceil(valid.size / max_points)), 1)
    idx = valid[::step]
    if idx[-1] != valid[-1]:
        idx = np.append(idx, valid[-1])
    return [[round(float(s.lat[i]), 5), round(float(s.lon[i]), 5)] for i in idx]


def summarise(s: Series, th: Thresholds) -> dict[str, Any]:
    """Compute the persisted summary of an activity (no lap info)."""
    w = s.moving_dt
    moving_time = float(w.sum())
    distance = float(s.dist[-1]) if s.n else 0.0
    elapsed = float(s.t[-1]) if s.n else 0.0

    avg_speed = distance / moving_time if moving_time > 0 else None
    gap_speed = weighted_mean(s.gap_speed, w)
    smoothed_speed = rolling_mean(s.speed, 3)
    max_speed = nanmax(np.where(s.moving, smoothed_speed, np.nan))

    speed_30 = rolling_mean(np.where(s.moving, s.speed, np.nan), 31)
    sp_mean = weighted_mean(speed_30, w)
    pace_cv = None
    if sp_mean:
        mask = ~np.isnan(speed_30) & (w > 0)
        var = float(np.sum(w[mask] * (speed_30[mask] - sp_mean) ** 2) / np.sum(w[mask]))
        pace_cv = math.sqrt(var) / sp_mean * 100

    avg_hr = weighted_mean(s.hr, w) if s.has_hr else None
    max_hr = nanmax(s.hr) if s.has_hr else None

    run_cad = np.where(s.cadence >= MIN_RUN_CADENCE, s.cadence, np.nan)
    avg_cad = weighted_mean(run_cad, w) if s.has_cadence else None
    max_cad = nanmax(run_cad) if s.has_cadence else None
    avg_stride = weighted_mean(s.stride, w) if s.has_cadence else None

    avg_power = weighted_mean(s.power, w) if s.has_power else None
    max_power = nanmax(s.power) if s.has_power else None
    np_value = None
    mm_power: dict[str, float] | None = None
    if s.has_power:
        p1 = resample_1hz(s, np.where(s.moving, s.power, 0.0))
        np_value = normalized_power(p1)
        mm_power = mean_max(p1)
    mm_speed = mean_max(resample_1hz(s, np.where(s.moving, s.speed, 0.0)))

    gain = loss = None
    alt_min = alt_max = None
    if s.has_altitude:
        gain, loss = elevation_gain_loss(s.alt)
        alt_min = float(np.nanmin(s.alt))
        alt_max = float(np.nanmax(s.alt))

    ef = None
    if gap_speed and avg_hr:
        ef = gap_speed * 60.0 / avg_hr

    trimp_value = trimp(s, th)
    intensity = gap_speed / th.threshold_speed_mps if gap_speed else None
    if trimp_value is not None:
        load = hr_tss(trimp_value, th)
    elif intensity is not None:
        load = moving_time / 3600.0 * intensity**2 * 100.0
    else:
        load = None

    return {
        "elapsed_time_s": round(elapsed, 1),
        "moving_time_s": round(moving_time, 1),
        "distance_m": round(distance, 1),
        "avg_speed_mps": avg_speed,
        "max_speed_mps": max_speed,
        "gap_speed_mps": gap_speed,
        "pace_variability_pct": pace_cv,
        "split_type": split_type(s),
        "avg_hr": avg_hr,
        "max_hr": max_hr,
        "avg_cadence_spm": avg_cad,
        "max_cadence_spm": max_cad,
        "avg_stride_m": avg_stride,
        "avg_power_w": avg_power,
        "max_power_w": max_power,
        "normalized_power_w": np_value,
        "elevation_gain_m": gain,
        "elevation_loss_m": loss,
        "altitude_min_m": alt_min,
        "altitude_max_m": alt_max,
        "efficiency_factor": ef,
        "decoupling_pct": decoupling(s),
        "trimp": trimp_value,
        "training_load": load,
        "intensity_factor": intensity,
        "vo2max_estimate": vo2max_estimate(s, th),
        "hr_zones_s": zone_times(s.hr, w, hr_zone_cuts(th)) if s.has_hr else None,
        "pace_zones_s": zone_times(s.gap_speed, w, pace_zone_cuts(th)),
        "power_zones_s": zone_times(s.power, w, power_zone_cuts(th))
        if s.has_power
        else None,
        "best_efforts": best_efforts(s),
        "mean_max_power": mm_power,
        "mean_max_speed": mm_speed,
        "route_preview": route_preview(s),
        "has_gps": s.has_gps,
        "has_hr": s.has_hr,
        "has_power": s.has_power,
        "has_cadence": s.has_cadence,
        "has_altitude": s.has_altitude,
    }


# ---------------------------------------------------------------------------
# Laps & splits
# ---------------------------------------------------------------------------


def range_metrics(s: Series, mask: BArr) -> dict[str, float | None]:
    w = np.where(mask, s.moving_dt, 0.0)
    moving_time = float(w.sum())
    idx = np.nonzero(mask)[0]
    if idx.size == 0:
        return {}
    first, last = int(idx[0]), int(idx[-1])
    prev = first - 1 if first > 0 else first
    distance = float(s.dist[last] - s.dist[prev])
    gain = loss = None
    if s.has_altitude:
        gain, loss = elevation_gain_loss(s.alt[first : last + 1])
    run_cad = np.where(s.cadence >= MIN_RUN_CADENCE, s.cadence, np.nan)
    return {
        "moving_time_s": moving_time,
        "distance_m": distance,
        "avg_speed_mps": distance / moving_time if moving_time > 0 else None,
        "gap_speed_mps": weighted_mean(s.gap_speed, w),
        "avg_hr": weighted_mean(s.hr, w) if s.has_hr else None,
        "max_hr": nanmax(np.where(mask, s.hr, np.nan)) if s.has_hr else None,
        "avg_cadence_spm": weighted_mean(run_cad, w) if s.has_cadence else None,
        "avg_stride_m": weighted_mean(s.stride, w) if s.has_cadence else None,
        "avg_power_w": weighted_mean(s.power, w) if s.has_power else None,
        "max_power_w": nanmax(np.where(mask, s.power, np.nan)) if s.has_power else None,
        "elevation_gain_m": gain,
        "elevation_loss_m": loss,
        "max_speed_mps": nanmax(
            np.where(mask & s.moving, rolling_mean(s.speed, 3), np.nan)
        ),
        "start_offset_s": float(s.t[first]),
        "end_offset_s": float(s.t[last]),
        "start_distance_m": float(s.dist[prev]) if first > 0 else 0.0,
    }


def splits(s: Series, split_m: float = 1000.0) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    total = float(s.dist[-1]) if s.n else 0.0
    if total < split_m * 0.1:
        return out
    d = s.dist + np.arange(s.n) * 1e-6
    boundaries = list(np.arange(0.0, total, split_m)) + [total]
    for k in range(len(boundaries) - 1):
        a, b = float(boundaries[k]), float(boundaries[k + 1])
        if b - a < 100 and k > 0:
            break
        mask = (s.dist > a) & (s.dist <= b)
        if not mask.any():
            continue
        ta = float(np.interp(a, d, s.active_t))
        tb = float(np.interp(b, d, s.active_t))
        m = range_metrics(s, mask)
        alt_delta = None
        if s.has_altitude:
            alt_delta = float(np.interp(b, d, s.alt) - np.interp(a, d, s.alt))
        duration = tb - ta
        out.append(
            {
                "index": k + 1,
                "distance_m": round(b - a, 1),
                "duration_s": round(duration, 1),
                "start_s": round(float(np.interp(a, d, s.t)), 1),
                "start_m": round(a, 1),
                "avg_speed_mps": (b - a) / duration if duration > 0 else None,
                "gap_speed_mps": m.get("gap_speed_mps"),
                "avg_hr": m.get("avg_hr"),
                "avg_cadence_spm": m.get("avg_cadence_spm"),
                "avg_power_w": m.get("avg_power_w"),
                "elevation_delta_m": alt_delta,
            }
        )
    return out


# ---------------------------------------------------------------------------
# Streams (for the telemetry API)
# ---------------------------------------------------------------------------


def _round_list(values: FArr, digits: int) -> list[float | None]:
    return [None if math.isnan(v) else round(float(v), digits) for v in values.tolist()]


def stream_payload(s: Series) -> dict[str, Any]:
    return {
        "time_s": [round(float(v), 2) for v in s.t.tolist()],
        "distance_m": [round(float(v), 2) for v in s.dist.tolist()],
        "latitude": _round_list(s.lat, 6) if s.has_gps else None,
        "longitude": _round_list(s.lon, 6) if s.has_gps else None,
        "altitude_m": _round_list(s.alt, 2) if s.has_altitude else None,
        "heart_rate": _round_list(s.hr, 0) if s.has_hr else None,
        "speed_mps": _round_list(s.speed, 3),
        "cadence_spm": _round_list(s.cadence, 0) if s.has_cadence else None,
        "power_w": _round_list(s.power, 0) if s.has_power else None,
        "grade_pct": _round_list(s.grade * 100.0, 1) if s.has_altitude else None,
        "gap_speed_mps": _round_list(s.gap_speed, 3),
        "stride_m": _round_list(s.stride, 3) if s.has_cadence else None,
        "moving": [bool(v) for v in s.moving.tolist()],
    }
