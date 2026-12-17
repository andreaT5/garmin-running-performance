from datetime import UTC, datetime, timedelta

import pytest

from app.analytics.fit import FitParseError, FitSkipped, looks_like_fit, parse_fit
from app.analytics.zones import Thresholds
from app.services.activities import compute_parsed, parse_activity_file
from tests.utils.fit import make_fit
from tests.utils.tcx import make_tcx


def test_parse_running_activity() -> None:
    start = datetime(2026, 3, 1, 8, 0, tzinfo=UTC)
    data = make_fit(start=start, laps=[(600, 3.0), (300, 4.0)], with_power=True)
    assert looks_like_fit(data)
    activities = parse_fit(data)
    assert len(activities) == 1
    a = activities[0]
    assert a.sport == "Running"
    assert a.start_time == start
    assert a.n_points == 900
    assert [(lap.first_point, lap.last_point) for lap in a.laps] == [
        (0, 600),
        (600, 900),
    ]
    assert a.laps[0].trigger_method == "Distance"
    assert a.laps[0].intensity == "Active"
    assert a.laps[1].distance_m == pytest.approx(1200)
    # FIT stores strides/min per leg plus a fractional part: steps/min doubled
    assert a.cadence_spm[0] == pytest.approx(170)
    assert a.speed_mps[-1] == pytest.approx(4.0)
    assert a.power_w[0] == pytest.approx(270)
    # semicircles -> degrees
    assert a.latitude[0] == pytest.approx(45.0, abs=1e-6)
    assert a.longitude[-1] is not None and a.longitude[-1] > 9.0


def test_fit_and_tcx_produce_the_same_metrics() -> None:
    start = datetime(2026, 3, 2, 8, 0, tzinfo=UTC)
    laps = [(900, 3.0), (300, 4.2)]
    th = Thresholds(max_hr=190, resting_hr=50, lthr=172, threshold_speed_mps=3.8)
    fit_summary = compute_parsed(parse_fit(make_fit(start=start, laps=laps))[0], th)[0]
    tcx_summary = compute_parsed(
        parse_activity_file(make_tcx(start=start, laps=laps, with_power=False))[0], th
    )[0]
    for key in ("distance_m", "moving_time_s", "avg_speed_mps", "avg_cadence_spm"):
        assert fit_summary[key] == pytest.approx(tcx_summary[key], rel=0.01), key
    assert fit_summary["workout_type_auto"] == tcx_summary["workout_type_auto"]


def test_without_gps_treadmill() -> None:
    a = parse_fit(make_fit(laps=[(300, 3.0)], sub_sport="treadmill", with_gps=False))[0]
    assert all(v is None for v in a.latitude)
    assert a.n_points == 300


def test_other_sports_and_files_are_skipped() -> None:
    with pytest.raises(FitSkipped, match="cycling"):
        parse_fit(make_fit(sport="cycling", laps=[(300, 8.0)]))
    with pytest.raises(FitSkipped, match="Not an activity file"):
        parse_fit(make_fit(file_type="monitoring_b"))


def test_missing_session_falls_back_to_records() -> None:
    start = datetime(2026, 3, 3, 6, 30, tzinfo=UTC)
    a = parse_fit(make_fit(start=start, laps=[(240, 3.2)], with_session=False))[0]
    assert a.start_time == start + timedelta(seconds=1)
    assert a.n_points == 240


def test_corrupt_files_are_errors_but_truncated_ones_are_salvaged() -> None:
    data = make_fit(laps=[(120, 3.0)])
    with pytest.raises(FitParseError):
        parse_fit(b"not a fit file at all")
    with pytest.raises(FitParseError):
        parse_fit(data[:14] + bytes(range(256)) * 4)
    # A watch that crashed mid-run leaves a truncated file: keep what is there
    salvaged = parse_fit(data[: len(data) // 2])[0]
    assert 10 < salvaged.n_points < 120
