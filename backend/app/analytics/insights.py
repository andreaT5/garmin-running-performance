"""Rule-based coaching insights.

Each rule is deterministic and explainable: it states the observed metric,
why it matters and a concrete recommendation. Rules are grounded in common
endurance-coaching practice (Friel, Daniels, Seiler's polarised model,
Gabbett's ACWR, Foster's monotony).
"""

import statistics
from dataclasses import dataclass, field
from typing import Any

SEVERITY_ORDER = {"critical": 0, "warning": 1, "positive": 2, "info": 3}


def fmt_pace(speed_mps: float | None) -> str:
    if not speed_mps or speed_mps <= 0:
        return "--:--"
    sec = 1000.0 / speed_mps
    m, s = divmod(int(round(sec)), 60)
    return f"{m}:{s:02d}/km"


def fmt_duration(seconds: float) -> str:
    seconds = int(round(seconds))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def _insight(
    code: str,
    severity: str,
    category: str,
    title: str,
    message: str,
    recommendation: str | None = None,
    metric: float | None = None,
) -> dict[str, Any]:
    return {
        "code": code,
        "severity": severity,
        "category": category,
        "title": title,
        "message": message,
        "recommendation": recommendation,
        "metric": round(metric, 3) if metric is not None else None,
    }


def _sorted(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(items, key=lambda i: SEVERITY_ORDER.get(i["severity"], 9))


# ---------------------------------------------------------------------------
# Activity level
# ---------------------------------------------------------------------------


@dataclass
class Baseline:
    """Recent (60-day) reference values for the same athlete."""

    n: int = 0
    median_ef: float | None = None
    median_cadence: float | None = None
    median_load: float | None = None
    median_vo2max: float | None = None


@dataclass
class PersonalRecord:
    label: str
    time_s: float
    previous_s: float | None = None


def _lap_speed(lap: dict[str, Any]) -> float:
    return float(lap.get("avg_speed_mps") or 0.0)


def interval_insights(
    laps: list[dict[str, Any]], threshold_speed_mps: float | None
) -> list[dict[str, Any]]:
    """Rep-by-rep analysis of a lap-structured interval session."""
    timed = [
        lap
        for lap in laps
        if _lap_speed(lap) > 0 and float(lap.get("moving_time_s") or 0) >= 20
    ]
    if len(timed) < 4:
        return []
    median = statistics.median(_lap_speed(lap) for lap in timed)
    reps = [
        lap
        for lap in timed
        if _lap_speed(lap) >= median * 1.12 and float(lap.get("distance_m") or 0) >= 80
    ]
    if len(reps) < 3:
        return []
    speeds = [_lap_speed(r) for r in reps]
    mean = statistics.fmean(speeds)
    cv = statistics.pstdev(speeds) / mean * 100
    k = 2 if len(reps) >= 5 else 1
    first = statistics.fmean(speeds[:k])
    last = statistics.fmean(speeds[-k:])
    fade = (first - last) / first * 100  # > 0 = slowed down
    durations = [float(r.get("moving_time_s") or 0) for r in reps]
    rel = (
        f" ({mean / threshold_speed_mps * 100:.0f}% of threshold speed)"
        if threshold_speed_mps
        else ""
    )

    out = [
        _insight(
            "intervals_summary",
            "info",
            "intervals",
            f"{len(reps)} reps detected",
            f"Average rep {fmt_duration(statistics.fmean(durations))} at "
            f"{fmt_pace(mean)}{rel}, rep-to-rep variation ±{cv:.1f}%.",
            None,
            float(len(reps)),
        )
    ]
    if fade > 4:
        out.append(
            _insight(
                "intervals_fade",
                "warning",
                "intervals",
                "Reps faded",
                f"The last rep{'s were' if k > 1 else ' was'} {fade:.1f}% slower than the "
                f"first: {fmt_pace(first)} → {fmt_pace(last)}.",
                "Start the first reps a few seconds per km slower, lengthen the recoveries "
                "or cut one rep: quality over quantity.",
                fade,
            )
        )
    elif fade < -4:
        out.append(
            _insight(
                "intervals_progression",
                "positive",
                "intervals",
                "Strong finish",
                f"You finished {abs(fade):.1f}% faster than you started "
                f"({fmt_pace(first)} → {fmt_pace(last)}): well-judged effort.",
                None,
                fade,
            )
        )
    elif cv < 3:
        out.append(
            _insight(
                "intervals_consistent",
                "positive",
                "intervals",
                "Consistent reps",
                f"Rep pace varied by only ±{cv:.1f}%: excellent pacing discipline.",
                None,
                cv,
            )
        )
    elif cv > 6:
        out.append(
            _insight(
                "intervals_uneven",
                "warning",
                "intervals",
                "Uneven reps",
                f"Rep pace varied by ±{cv:.1f}% without a clear progression.",
                "Pick a target pace (or power) for the reps and hold it within ±2%.",
                cv,
            )
        )
    hr_first = reps[0].get("avg_hr")
    hr_last = reps[-1].get("avg_hr")
    if (
        hr_first
        and hr_last
        and hr_last - hr_first >= 8
        and speeds[-1] <= speeds[0] * 1.01
    ):
        out.append(
            _insight(
                "intervals_hr_drift",
                "info",
                "intervals",
                "Rising cardiac cost",
                f"Rep heart rate climbed from {hr_first:.0f} to {hr_last:.0f} bpm at the "
                "same or lower pace.",
                "Normal late in a hard session; if it happens early, you may be carrying "
                "fatigue or the recoveries are too short.",
                hr_last - hr_first,
            )
        )
    return out


def activity_insights(
    a: dict[str, Any],
    baseline: Baseline,
    records: list[PersonalRecord] | None = None,
    laps: list[dict[str, Any]] | None = None,
    threshold_speed_mps: float | None = None,
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    workout = a.get("workout_type") or "easy"
    if workout == "intervals" and laps:
        out.extend(interval_insights(laps, threshold_speed_mps))
    moving = float(a.get("moving_time_s") or 0)
    speed = a.get("avg_speed_mps")

    for pr in records or []:
        delta = ""
        if pr.previous_s:
            delta = f" ({fmt_duration(pr.previous_s - pr.time_s)} faster than your previous best)"
        out.append(
            _insight(
                f"pr_{pr.label}",
                "positive",
                "records",
                f"New personal best: {pr.label}",
                f"You covered {pr.label} in {fmt_duration(pr.time_s)}{delta}.",
                None,
                pr.time_s,
            )
        )

    # Cadence ---------------------------------------------------------------
    cadence = a.get("avg_cadence_spm")
    if cadence and speed and speed > 2.0 and workout != "intervals":
        if cadence < 155:
            out.append(
                _insight(
                    "cadence_low",
                    "warning",
                    "technique",
                    "Low running cadence",
                    f"Average cadence was {cadence:.0f} spm. Low cadence usually means "
                    "over-striding: longer ground contact and higher braking/impact loads.",
                    f"Try +5% ({cadence * 1.05:.0f} spm) on easy runs with a metronome or "
                    "the watch cadence alert, keeping the same effort. Add 4-6 x 20 s strides "
                    "twice a week.",
                    cadence,
                )
            )
        elif cadence < 165:
            out.append(
                _insight(
                    "cadence_moderate",
                    "info",
                    "technique",
                    "Cadence has room to improve",
                    f"Average cadence {cadence:.0f} spm. Most efficient recreational runners "
                    "sit around 165-180 spm at their usual paces.",
                    "Small, gradual increases (+3-5%) are well tolerated and reduce loading "
                    "on knees and hips.",
                    cadence,
                )
            )
        elif cadence >= 172:
            out.append(
                _insight(
                    "cadence_good",
                    "positive",
                    "technique",
                    "Efficient cadence",
                    f"Average cadence of {cadence:.0f} spm: quick turnover with short ground "
                    "contact.",
                    None,
                    cadence,
                )
            )

    # Aerobic decoupling ------------------------------------------------------
    dec = a.get("decoupling_pct")
    if dec is not None and workout in {"easy", "long", "recovery", "tempo"}:
        if dec < 5:
            out.append(
                _insight(
                    "decoupling_good",
                    "positive",
                    "aerobic",
                    "Solid aerobic durability",
                    f"Pace:HR decoupling was {dec:.1f}% (< 5%): heart rate stayed coupled to "
                    "pace for the whole run.",
                    "Your aerobic base supports this duration. You can progressively extend "
                    "long runs by ~10%.",
                    dec,
                )
            )
        elif dec < 10:
            out.append(
                _insight(
                    "decoupling_moderate",
                    "warning",
                    "aerobic",
                    "Cardiac drift in the second half",
                    f"Pace:HR decoupling was {dec:.1f}%: heart rate rose relative to pace in "
                    "the second half.",
                    "Build more low-intensity (Z2) volume, start more conservatively and "
                    "watch hydration/heat. Aim for < 5% on long runs.",
                    dec,
                )
            )
        else:
            out.append(
                _insight(
                    "decoupling_high",
                    "critical",
                    "aerobic",
                    "Strong decoupling",
                    f"Pace:HR decoupling was {dec:.1f}%: the effort was beyond your current "
                    "aerobic endurance for this duration (or heat/dehydration/fatigue).",
                    "Shorten the duration or reduce pace for similar sessions; prioritise "
                    "consistent Z2 running for 4-6 weeks.",
                    dec,
                )
            )

    # Intensity discipline ----------------------------------------------------
    zones = a.get("hr_zones_s")
    if zones and moving > 0 and workout in {"easy", "recovery", "long"}:
        high = sum(zones[2:]) / max(sum(zones), 1)
        if high > 0.25:
            out.append(
                _insight(
                    "easy_too_hard",
                    "warning",
                    "intensity",
                    "Easy run drifted too hard",
                    f"{high * 100:.0f}% of this {workout} run was spent in Z3 or above.",
                    "Keep easy days in Z1-Z2 (polarised 80/20 model): you'll recover faster "
                    "and get more out of the hard sessions. Slow down or walk the climbs.",
                    high * 100,
                )
            )
        elif high < 0.1 and moving > 20 * 60:
            out.append(
                _insight(
                    "easy_disciplined",
                    "positive",
                    "intensity",
                    "Well controlled easy effort",
                    f"Only {high * 100:.0f}% of the run above Z2 - textbook aerobic work.",
                    None,
                    high * 100,
                )
            )

    # Pacing ------------------------------------------------------------------
    split = a.get("split_type")
    if split == "negative" and workout != "intervals":
        out.append(
            _insight(
                "negative_split",
                "positive",
                "pacing",
                "Negative split",
                "You ran the second half faster than the first: excellent pacing control.",
            )
        )
    elif split == "positive" and workout in {"long", "tempo", "race"}:
        out.append(
            _insight(
                "positive_split",
                "warning",
                "pacing",
                "Faded in the second half",
                "The second half was more than 2% slower than the first.",
                "Start 5-10 s/km slower than target and build into the run; fuel "
                "(30-60 g carbs/h) on efforts over 75 min.",
            )
        )
    cv = a.get("pace_variability_pct")
    if cv and cv > 15 and workout in {"easy", "long", "tempo"}:
        out.append(
            _insight(
                "pace_variability",
                "info",
                "pacing",
                "Uneven pacing",
                f"Pace variability (30 s CV) was {cv:.0f}%. Terrain, traffic or surges can "
                "cause it.",
                "For steady sessions, aim for an even effort: check GAP (grade-adjusted "
                "pace) rather than raw pace on hills.",
                cv,
            )
        )

    # Efficiency vs baseline ----------------------------------------------------
    ef = a.get("efficiency_factor")
    if (
        ef
        and baseline.median_ef
        and baseline.n >= 4
        and workout in {"easy", "long", "recovery"}
    ):
        delta = (ef - baseline.median_ef) / baseline.median_ef * 100
        if delta >= 3:
            out.append(
                _insight(
                    "ef_up",
                    "positive",
                    "aerobic",
                    "Higher aerobic efficiency",
                    f"Efficiency factor {ef:.2f} is {delta:.1f}% above your 60-day median: "
                    "more speed for the same heart rate.",
                    None,
                    delta,
                )
            )
        elif delta <= -5:
            out.append(
                _insight(
                    "ef_down",
                    "info",
                    "recovery",
                    "Lower efficiency than usual",
                    f"Efficiency factor {ef:.2f} is {abs(delta):.1f}% below your 60-day median.",
                    "Heat, hills, poor sleep, accumulated fatigue or illness can cause it. If "
                    "it persists across several runs, add a recovery day.",
                    delta,
                )
            )

    # Load ----------------------------------------------------------------------
    load = a.get("training_load")
    if (
        load
        and baseline.median_load
        and baseline.n >= 4
        and load > 1.8 * baseline.median_load
    ):
        out.append(
            _insight(
                "big_session",
                "info",
                "load",
                "Big training stimulus",
                f"Training load {load:.0f} is {load / baseline.median_load:.1f}x your typical "
                "session.",
                "Plan 24-48 h of easy running or rest before the next hard session.",
                load,
            )
        )

    # Terrain -------------------------------------------------------------------
    gain = a.get("elevation_gain_m")
    distance = float(a.get("distance_m") or 0)
    if gain and distance > 2000 and gain / (distance / 1000) > 25:
        out.append(
            _insight(
                "hilly",
                "info",
                "terrain",
                "Hilly route",
                f"{gain:.0f} m of climbing ({gain / (distance / 1000):.0f} m/km). Your "
                f"grade-adjusted pace was {fmt_pace(a.get('gap_speed_mps'))} vs "
                f"{fmt_pace(speed)} actual.",
                "Judge hilly runs by effort (HR/power) and GAP, not raw pace.",
                gain,
            )
        )

    # Power ---------------------------------------------------------------------
    np_w, avg_w = a.get("normalized_power_w"), a.get("avg_power_w")
    if (
        np_w
        and avg_w
        and avg_w > 0
        and np_w / avg_w > 1.08
        and workout not in {"intervals"}
    ):
        out.append(
            _insight(
                "variable_power",
                "info",
                "pacing",
                "Variable power output",
                f"Normalised power is {np_w / avg_w:.2f}x average power: the effort was "
                "stop-and-go or surging.",
                "Smoother effort costs less energy for the same average speed.",
                np_w / avg_w,
            )
        )

    return _sorted(out)


# ---------------------------------------------------------------------------
# Athlete level
# ---------------------------------------------------------------------------


@dataclass
class GlobalContext:
    n_activities: int
    ctl: float
    atl: float
    tsb: float
    acwr: float | None
    monotony: float | None
    weekly_distance_m: list[float] = field(default_factory=list)  # oldest -> current
    zone_share_low: float | None = None  # Z1+Z2 share over last 28 days
    zone_share_high: float | None = None  # Z4+Z5 share
    days_since_last: int | None = None
    ef_trend_pct: float | None = None  # % change of EF over the last 8 weeks
    vo2max_delta: float | None = None
    avg_cadence_30d: float | None = None
    longest_run_7d_m: float | None = None
    runs_last_28d: int = 0


def global_insights(ctx: GlobalContext) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if ctx.n_activities == 0:
        return out

    # Form (TSB) ---------------------------------------------------------------
    if ctx.ctl >= 10:
        if ctx.tsb < -30:
            out.append(
                _insight(
                    "tsb_overreaching",
                    "critical",
                    "recovery",
                    "Deep fatigue",
                    f"Form (TSB) is {ctx.tsb:.0f}: fatigue far exceeds fitness.",
                    "Insert 2-3 easy days or a recovery week (-30-40% volume) to avoid "
                    "non-functional overreaching.",
                    ctx.tsb,
                )
            )
        elif ctx.tsb < -10:
            out.append(
                _insight(
                    "tsb_productive",
                    "info",
                    "load",
                    "Productive training block",
                    f"Form (TSB) is {ctx.tsb:.0f}: you're absorbing training load and "
                    "building fitness.",
                    "Keep easy days truly easy and monitor sleep and resting HR.",
                    ctx.tsb,
                )
            )
        elif ctx.tsb > 25:
            out.append(
                _insight(
                    "tsb_detraining",
                    "warning",
                    "load",
                    "Fitness is fading",
                    f"Form (TSB) is +{ctx.tsb:.0f}: you're very fresh but fitness (CTL "
                    f"{ctx.ctl:.0f}) is decaying.",
                    "Resume structured training unless you're tapering for a race.",
                    ctx.tsb,
                )
            )
        elif ctx.tsb > 5:
            out.append(
                _insight(
                    "tsb_fresh",
                    "positive",
                    "load",
                    "Fresh and ready",
                    f"Form (TSB) is +{ctx.tsb:.0f}: a good window for a race, time trial or "
                    "key workout.",
                    None,
                    ctx.tsb,
                )
            )

    # ACWR ------------------------------------------------------------------------
    if ctx.acwr is not None:
        if ctx.acwr > 1.5:
            out.append(
                _insight(
                    "acwr_spike",
                    "critical",
                    "injury",
                    "Training load spike",
                    f"Acute:chronic workload ratio is {ctx.acwr:.2f} (> 1.5), associated "
                    "with a markedly higher injury risk.",
                    "Reduce the next 7 days' load to bring ACWR back into 0.8-1.3.",
                    ctx.acwr,
                )
            )
        elif ctx.acwr > 1.3:
            out.append(
                _insight(
                    "acwr_high",
                    "warning",
                    "injury",
                    "Load ramping quickly",
                    f"ACWR {ctx.acwr:.2f}: this week is noticeably harder than your recent "
                    "average.",
                    "Fine for a short block; avoid stacking another big week on top.",
                    ctx.acwr,
                )
            )
        elif ctx.acwr >= 0.8:
            out.append(
                _insight(
                    "acwr_ok",
                    "positive",
                    "injury",
                    "Load in the sweet spot",
                    f"ACWR {ctx.acwr:.2f} is within 0.8-1.3: progressive and sustainable.",
                    None,
                    ctx.acwr,
                )
            )
        elif ctx.ctl >= 10:
            out.append(
                _insight(
                    "acwr_low",
                    "info",
                    "load",
                    "Lighter than usual",
                    f"ACWR {ctx.acwr:.2f}: this week's load is below your recent average.",
                    "Great as a recovery week; otherwise rebuild gradually.",
                    ctx.acwr,
                )
            )

    # Weekly volume progression -------------------------------------------------
    weeks = ctx.weekly_distance_m
    if len(weeks) >= 5:
        prev = [w for w in weeks[-5:-1] if w > 0]
        current = weeks[-1]
        if prev and current > 0:
            avg_prev = sum(prev) / len(prev)
            change = (current - avg_prev) / avg_prev * 100 if avg_prev else 0
            if change > 30:
                out.append(
                    _insight(
                        "volume_jump",
                        "warning",
                        "injury",
                        "Weekly volume jump",
                        f"This week's distance is {change:.0f}% above your 4-week average "
                        f"({current / 1000:.1f} vs {avg_prev / 1000:.1f} km).",
                        "Increase volume by ~10% per week and add a lighter week every 3-4 "
                        "weeks.",
                        change,
                    )
                )

    # Intensity distribution ----------------------------------------------------
    if ctx.zone_share_low is not None and ctx.runs_last_28d >= 4:
        low = ctx.zone_share_low * 100
        if low < 70:
            out.append(
                _insight(
                    "polarisation_low",
                    "warning",
                    "intensity",
                    "Too much moderate intensity",
                    f"Only {low:.0f}% of the last 4 weeks was in Z1-Z2. Training mostly in "
                    "the 'grey zone' builds fatigue without the full aerobic benefit.",
                    "Target ~80% of time in Z1-Z2 and keep 1-2 quality sessions per week "
                    "(polarised 80/20).",
                    low,
                )
            )
        elif low >= 78:
            out.append(
                _insight(
                    "polarisation_good",
                    "positive",
                    "intensity",
                    "Well polarised training",
                    f"{low:.0f}% of the last 4 weeks in Z1-Z2: a solid aerobic foundation.",
                    None,
                    low,
                )
            )

    # Efficiency trend -----------------------------------------------------------
    if ctx.ef_trend_pct is not None:
        if ctx.ef_trend_pct >= 2:
            out.append(
                _insight(
                    "ef_trend_up",
                    "positive",
                    "aerobic",
                    "Aerobic fitness improving",
                    f"Efficiency factor on easy runs is up {ctx.ef_trend_pct:.1f}% over the "
                    "last 8 weeks: you're faster at the same heart rate.",
                    None,
                    ctx.ef_trend_pct,
                )
            )
        elif ctx.ef_trend_pct <= -3:
            out.append(
                _insight(
                    "ef_trend_down",
                    "warning",
                    "aerobic",
                    "Aerobic efficiency declining",
                    f"Efficiency factor on easy runs is down {abs(ctx.ef_trend_pct):.1f}% "
                    "over the last 8 weeks.",
                    "Check for accumulated fatigue, heat or reduced volume. More consistent "
                    "Z2 running is the most reliable fix.",
                    ctx.ef_trend_pct,
                )
            )

    if ctx.vo2max_delta is not None and abs(ctx.vo2max_delta) >= 1:
        up = ctx.vo2max_delta > 0
        out.append(
            _insight(
                "vo2max_trend",
                "positive" if up else "info",
                "aerobic",
                "VO2max estimate rising" if up else "VO2max estimate dipping",
                f"Your estimated VO2max changed by {ctx.vo2max_delta:+.1f} ml/kg/min over "
                "the last 30 days.",
                None
                if up
                else "Short-term dips are normal with fatigue or heat; look at "
                "the 8-week trend.",
                ctx.vo2max_delta,
            )
        )

    # Monotony ------------------------------------------------------------------
    if ctx.monotony is not None and ctx.monotony > 2.0:
        out.append(
            _insight(
                "monotony_high",
                "warning",
                "load",
                "Monotonous training week",
                f"Training monotony is {ctx.monotony:.1f} (> 2.0): days are too similar "
                "in load.",
                "Alternate hard and easy days and keep at least one rest/very easy day.",
                ctx.monotony,
            )
        )

    # Long run share --------------------------------------------------------------
    if weeks and ctx.longest_run_7d_m and weeks[-1] > 15000:
        share = ctx.longest_run_7d_m / weeks[-1]
        if share > 0.45:
            out.append(
                _insight(
                    "long_run_share",
                    "info",
                    "load",
                    "Long run dominates the week",
                    f"Your longest run is {share * 100:.0f}% of this week's distance.",
                    "Keep the long run around 25-35% of weekly volume by adding easy "
                    "mileage on other days.",
                    share * 100,
                )
            )

    # Cadence ---------------------------------------------------------------------
    if ctx.avg_cadence_30d and ctx.avg_cadence_30d < 160:
        out.append(
            _insight(
                "cadence_trend_low",
                "info",
                "technique",
                "Cadence focus",
                f"30-day average cadence is {ctx.avg_cadence_30d:.0f} spm.",
                "Add strides and short hill sprints; aim for +5% over the next 6-8 weeks.",
                ctx.avg_cadence_30d,
            )
        )

    # Consistency -------------------------------------------------------------------
    if ctx.days_since_last is not None and ctx.days_since_last >= 7:
        out.append(
            _insight(
                "inactive",
                "info",
                "consistency",
                "Time to get back out there",
                f"Your last run was {ctx.days_since_last} days ago.",
                "Restart with 2-3 easy runs at reduced volume before resuming workouts.",
                float(ctx.days_since_last),
            )
        )
    elif ctx.runs_last_28d >= 12:
        out.append(
            _insight(
                "consistency_good",
                "positive",
                "consistency",
                "Great consistency",
                f"{ctx.runs_last_28d} runs in the last 4 weeks. Consistency is the #1 driver "
                "of endurance gains.",
                None,
                float(ctx.runs_last_28d),
            )
        )

    return _sorted(out)
