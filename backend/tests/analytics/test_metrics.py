import dataclasses

import numpy as np
import pytest

from app.analytics.metrics import (
    Series,
    build_series,
    classify_workout,
    elevation_gain_loss,
    gap_factor,
    mean_max,
    splits,
    summarise,
)
from app.analytics.tcx import parse_tcx
from app.analytics.zones import Thresholds, thresholds_differ
from tests.utils.tcx import make_tcx

TH = Thresholds(
    max_hr=190, resting_hr=50, lthr=170, threshold_speed_mps=4.0, critical_power_w=350
)


def series_for(data: bytes) -> Series:
    a = parse_tcx(data)[0]
    t0 = a.time[0]
    return build_series(
        [(t - t0).total_seconds() for t in a.time],
        a.distance_m,
        a.latitude,
        a.longitude,
        a.altitude_m,
        a.heart_rate,
        a.speed_mps,
        a.cadence_spm,
        a.power_w,
    )


def test_steady_run_summary() -> None:
    s = series_for(make_tcx(laps=[(1800, 3.0)]))
    m = summarise(s, TH)
    assert m["distance_m"] == pytest.approx(5400, rel=0.001)
    assert m["moving_time_s"] == pytest.approx(1800, abs=2)
    assert m["avg_speed_mps"] == pytest.approx(3.0, rel=0.01)
    assert m["gap_speed_mps"] == pytest.approx(3.0, rel=0.01)
    assert m["avg_hr"] == pytest.approx(150, abs=1)
    assert m["avg_cadence_spm"] == pytest.approx(170)
    assert m["avg_stride_m"] == pytest.approx(3.0 / (170 / 60), rel=0.01)
    assert m["avg_power_w"] == pytest.approx(270, abs=1)
    assert m["normalized_power_w"] == pytest.approx(270, abs=1)
    assert m["best_efforts"]["1000"]["time_s"] == pytest.approx(1000 / 3.0, abs=1)
    assert m["best_efforts"]["5000"]["time_s"] == pytest.approx(5000 / 3.0, abs=1)
    assert "10000" not in m["best_efforts"]
    assert m["mean_max_speed"]["60"] == pytest.approx(3.0, abs=0.01)
    assert sum(m["hr_zones_s"]) == pytest.approx(m["moving_time_s"], abs=2)
    assert sum(m["pace_zones_s"]) == pytest.approx(m["moving_time_s"], abs=2)
    assert m["decoupling_pct"] == pytest.approx(0, abs=0.5)
    assert m["split_type"] == "even"
    assert m["has_gps"] and m["has_hr"] and m["has_power"] and m["has_cadence"]
    assert m["training_load"] and m["training_load"] > 0
    assert m["vo2max_estimate"] is not None and 30 < m["vo2max_estimate"] < 70
    assert m["route_preview"] and len(m["route_preview"]) <= 151


def test_cardiac_drift_increases_decoupling() -> None:
    s = series_for(make_tcx(laps=[(3600, 3.0)], hr_drift_per_min=0.4))
    m = summarise(s, TH)
    assert m["decoupling_pct"] > 5


def test_pause_is_excluded_from_moving_time() -> None:
    s = series_for(make_tcx(laps=[(1200, 3.0)], pause_after_s=600, pause_s=120))
    m = summarise(s, TH)
    assert m["elapsed_time_s"] == pytest.approx(1200 + 120, abs=2)
    assert m["moving_time_s"] == pytest.approx(1200, abs=2)


def test_gap_factor_shape() -> None:
    flat, up, down = gap_factor(np.array([0.0, 0.10, -0.09]))
    assert flat == pytest.approx(1.0)
    assert up > 1.4
    assert down < 0.9


def test_hilly_route_elevation_and_grade() -> None:
    s = series_for(make_tcx(laps=[(1800, 3.0)], hill_amplitude_m=20))
    m = summarise(s, TH)
    assert m["elevation_gain_m"] > 40
    assert m["altitude_max_m"] - m["altitude_min_m"] > 30
    assert np.nanmax(np.abs(s.grade)) > 0.01


def test_elevation_hysteresis_ignores_noise() -> None:
    noisy = 100 + np.random.default_rng(1).uniform(-0.3, 0.3, 500)
    gain, loss = elevation_gain_loss(noisy, threshold=1.0)
    assert gain == 0 and loss == 0


def test_splits_per_km() -> None:
    s = series_for(make_tcx(laps=[(1800, 3.0)]))
    rows = splits(s)
    assert len(rows) == 6  # 5 full km + 400 m
    # first sample already carries ~1 s of running (same convention as Garmin)
    assert rows[0]["duration_s"] == pytest.approx(1000 / 3.0, abs=1.5)
    assert rows[-1]["distance_m"] == pytest.approx(400, abs=1)


def test_mean_max_is_monotonic_envelope() -> None:
    values = np.array([5.0] * 60 + [0.0] * 120 + [5.0] * 60)
    mm = mean_max(values)
    durations = sorted(mm, key=int)
    assert all(mm[a] >= mm[b] for a, b in zip(durations, durations[1:], strict=False))


def test_classify_intervals_and_long() -> None:
    reps = [(120, 4.6), (120, 2.2)] * 6
    s = series_for(make_tcx(laps=reps))
    m = summarise(s, TH)
    lap_speeds = [sp for _, sp in reps]
    lap_dists = [d * sp for d, sp in reps]
    kind = classify_workout(
        s, TH, m["moving_time_s"], m["distance_m"], lap_speeds, lap_dists
    )
    assert kind == "intervals"

    s_long = series_for(make_tcx(laps=[(5400, 3.0)]))
    m_long = summarise(s_long, TH)
    assert (
        classify_workout(
            s_long, TH, m_long["moving_time_s"], m_long["distance_m"], [3.0], [16200]
        )
        == "long"
    )


def test_hilly_steady_runs_are_not_intervals() -> None:
    """Rolling terrain pushes the 30 s GAP across threshold several times.

    Both runs below trip the raw surge counter (>= 4 crossings); neither is an
    interval session.
    """
    hilly = series_for(make_tcx(laps=[(3000, 3.3)], hill_amplitude_m=25))
    m = summarise(hilly, TH)
    kind = classify_workout(
        hilly, TH, m["moving_time_s"], m["distance_m"], [3.3], [9900]
    )
    assert kind != "intervals"

    th = dataclasses.replace(TH, threshold_speed_mps=3.4)
    long_hilly = series_for(make_tcx(laps=[(5400, 3.1)], hill_amplitude_m=25))
    m = summarise(long_hilly, th)
    kind = classify_workout(
        long_hilly, th, m["moving_time_s"], m["distance_m"], [3.1], [16740]
    )
    assert kind == "long"


def test_thresholds_differ_ignores_noise() -> None:
    same = dataclasses.replace(TH, max_hr=190.4, threshold_speed_mps=4.02)
    assert not thresholds_differ(TH, same)
    assert thresholds_differ(TH, dataclasses.replace(TH, max_hr=186))
    assert thresholds_differ(TH, dataclasses.replace(TH, threshold_speed_mps=3.8))
    assert thresholds_differ(TH, dataclasses.replace(TH, critical_power_w=None))
    assert thresholds_differ(TH, dataclasses.replace(TH, hr_zone_method="lthr"))
