import pytest

from app.analytics.insights import (
    Baseline,
    GlobalContext,
    activity_insights,
    global_insights,
    interval_insights,
)
from app.analytics.load import fitness_series, monotony
from app.analytics.performance import (
    daniels_vo2,
    riegel,
    speed_for_vo2,
    time_for_vdot,
    training_paces,
    vdot_from_performance,
)
from app.analytics.zones import Thresholds, hr_zone_cuts, pace_zone_cuts

TH = Thresholds(max_hr=190, resting_hr=50, lthr=170, threshold_speed_mps=4.0)


def test_vdot_matches_daniels_tables() -> None:
    # Daniels' tables: 5K in ~19:57 => VDOT 50
    vdot = vdot_from_performance(5000, 20 * 60)
    assert vdot == pytest.approx(49.8, abs=0.3)
    assert time_for_vdot(50, 5000) == pytest.approx(1197, abs=6)
    # Marathon prediction for VDOT 50 is ~3:10:49
    assert time_for_vdot(50, 42195) == pytest.approx(11449, abs=120)


def test_speed_for_vo2_is_inverse() -> None:
    for v_mps in (2.5, 3.5, 5.0):
        assert speed_for_vo2(daniels_vo2(v_mps * 60)) == pytest.approx(v_mps, rel=1e-6)


def test_training_paces_are_ordered() -> None:
    paces = training_paces(50)
    speeds = [p["min_speed_mps"] for p in paces]
    assert speeds == sorted(speeds)
    assert [p["name"] for p in paces][0] == "Easy"


def test_riegel() -> None:
    assert riegel(1200, 5000, 10000) == pytest.approx(1200 * 2**1.06)


def test_fitness_series_converges() -> None:
    pts = fitness_series([50.0] * 300)
    assert pts[-1].ctl == pytest.approx(50, abs=0.5)
    assert pts[-1].atl == pytest.approx(50, abs=0.01)
    assert pts[-1].tsb == pytest.approx(0, abs=0.5)
    assert pts[-1].acwr == pytest.approx(1.0, abs=0.01)
    assert pts[5].acwr is None  # not enough history


def test_monotony() -> None:
    assert monotony([50.0] * 7) is None  # zero variance
    assert monotony([100, 0, 100, 0, 100, 0, 100]) == pytest.approx(1.15, abs=0.01)


def test_zone_cuts_methods() -> None:
    assert hr_zone_cuts(TH)[0] == pytest.approx(114)
    lthr = Thresholds(**{**TH.__dict__, "hr_zone_method": "lthr"})
    assert hr_zone_cuts(lthr)[-1] == pytest.approx(170)
    hrr = Thresholds(**{**TH.__dict__, "hr_zone_method": "hrr"})
    assert hr_zone_cuts(hrr)[0] == pytest.approx(50 + 140 * 0.6)
    assert pace_zone_cuts(TH)[-1] == pytest.approx(4.08)


def test_activity_insights_rules() -> None:
    insights = activity_insights(
        {
            "workout_type": "easy",
            "moving_time_s": 3600,
            "avg_speed_mps": 3.0,
            "avg_cadence_spm": 150,
            "decoupling_pct": 7.5,
            "hr_zones_s": [100, 1000, 1500, 1000, 0],
            "split_type": "even",
        },
        Baseline(),
    )
    codes = {i["code"] for i in insights}
    assert {"cadence_low", "decoupling_moderate", "easy_too_hard"} <= codes
    severities = [i["severity"] for i in insights]
    assert severities == sorted(
        severities, key=lambda s: ["critical", "warning", "positive", "info"].index(s)
    )


def test_global_insights_rules() -> None:
    ctx = GlobalContext(
        n_activities=40,
        ctl=40,
        atl=80,
        tsb=-40,
        acwr=1.7,
        monotony=2.5,
        weekly_distance_m=[30000, 30000, 30000, 30000, 50000],
        zone_share_low=0.5,
        runs_last_28d=12,
    )
    codes = {i["code"] for i in global_insights(ctx)}
    assert {
        "tsb_overreaching",
        "acwr_spike",
        "monotony_high",
        "volume_jump",
        "polarisation_low",
    } <= codes
    assert (
        global_insights(
            GlobalContext(n_activities=0, ctl=0, atl=0, tsb=0, acwr=None, monotony=None)
        )
        == []
    )


def _lap(
    seconds: float, pace_s_per_km: float, hr: float | None = None
) -> dict[str, float | None]:
    speed = 1000 / pace_s_per_km
    return {
        "moving_time_s": seconds,
        "distance_m": speed * seconds,
        "avg_speed_mps": speed,
        "avg_hr": hr,
    }


def _session(
    rep_paces: list[float], rep_hr: list[float] | None = None
) -> list[dict[str, float | None]]:
    laps = [_lap(900, 360, 140)]
    for i, pace in enumerate(rep_paces):
        laps.append(_lap(180, pace, rep_hr[i] if rep_hr else None))
        laps.append(_lap(90, 420, 145))
    laps.append(_lap(600, 370, 140))
    return laps


def test_interval_insights_detects_reps_and_consistency() -> None:
    out = interval_insights(_session([240, 241, 239, 240, 241, 240]), 1000 / 255)
    codes = {i["code"] for i in out}
    assert "intervals_summary" in codes
    assert "intervals_consistent" in codes
    summary = next(i for i in out if i["code"] == "intervals_summary")
    assert summary["metric"] == 6
    assert "% of threshold speed" in summary["message"]


def test_interval_insights_fade_and_progression() -> None:
    fade = {
        i["code"] for i in interval_insights(_session([235, 238, 245, 252, 258]), None)
    }
    assert "intervals_fade" in fade
    prog = {
        i["code"] for i in interval_insights(_session([258, 252, 245, 238, 232]), None)
    }
    assert "intervals_progression" in prog
    assert "intervals_fade" not in prog


def test_interval_insights_hr_drift() -> None:
    out = interval_insights(
        _session([240, 240, 241, 241], rep_hr=[160, 163, 167, 171]), None
    )
    assert "intervals_hr_drift" in {i["code"] for i in out}


def test_interval_insights_ignores_steady_runs() -> None:
    steady = [_lap(600, 330 + i, 150) for i in range(8)]
    assert interval_insights(steady, None) == []
    assert interval_insights(_session([240, 241]), None) == []


def test_activity_insights_uses_laps_only_for_intervals() -> None:
    laps = _session([240, 241, 239, 240])
    base = Baseline()
    a = {"workout_type": "intervals", "moving_time_s": 3000, "avg_speed_mps": 3.2}
    assert any(
        i["category"] == "intervals" for i in activity_insights(a, base, laps=laps)
    )
    a["workout_type"] = "easy"
    assert not any(
        i["category"] == "intervals" for i in activity_insights(a, base, laps=laps)
    )
