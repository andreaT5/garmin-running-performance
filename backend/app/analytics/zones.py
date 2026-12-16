"""Training zones and athlete thresholds."""

from dataclasses import dataclass

HR_ZONE_NAMES = ("Recovery", "Endurance", "Tempo", "Threshold", "VO2max")
PACE_ZONE_NAMES = ("Easy", "Endurance", "Marathon/Tempo", "Threshold", "Interval")
POWER_ZONE_NAMES = ("Easy", "Moderate", "Threshold", "Interval", "Repetition")

# Fractions of threshold speed delimiting pace zones Z1..Z5
PACE_ZONE_CUTS = (0.78, 0.88, 0.95, 1.02)
# Fractions of critical power delimiting power zones Z1..Z5
POWER_ZONE_CUTS = (0.80, 0.90, 1.00, 1.15)


@dataclass(frozen=True)
class Thresholds:
    max_hr: float
    resting_hr: float
    lthr: float
    threshold_speed_mps: float
    critical_power_w: float | None = None
    hr_zone_method: str = "max_hr"
    sex: str | None = None

    @property
    def hr_reserve(self) -> float:
        return max(self.max_hr - self.resting_hr, 1.0)


def thresholds_differ(a: Thresholds, b: Thresholds) -> bool:
    """True when the change is large enough to alter zones or classification."""
    if (a.hr_zone_method, a.sex) != (b.hr_zone_method, b.sex):
        return True
    if any(
        abs(x - y) >= 1.0
        for x, y in (
            (a.max_hr, b.max_hr),
            (a.resting_hr, b.resting_hr),
            (a.lthr, b.lthr),
        )
    ):
        return True
    if (
        abs(a.threshold_speed_mps - b.threshold_speed_mps)
        > 0.01 * b.threshold_speed_mps
    ):
        return True
    if (a.critical_power_w is None) != (b.critical_power_w is None):
        return True
    return (
        a.critical_power_w is not None
        and b.critical_power_w is not None
        and abs(a.critical_power_w - b.critical_power_w) > 0.02 * b.critical_power_w
    )


def hr_zone_cuts(th: Thresholds) -> list[float]:
    """Upper bounds (bpm) of zones Z1..Z4; Z5 is open ended."""
    if th.hr_zone_method == "lthr":
        return [th.lthr * f for f in (0.85, 0.90, 0.95, 1.00)]
    if th.hr_zone_method == "hrr":
        return [th.resting_hr + th.hr_reserve * f for f in (0.60, 0.70, 0.80, 0.90)]
    return [th.max_hr * f for f in (0.60, 0.70, 0.80, 0.90)]


def pace_zone_cuts(th: Thresholds) -> list[float]:
    """Upper bounds (m/s) of pace zones Z1..Z4."""
    return [th.threshold_speed_mps * f for f in PACE_ZONE_CUTS]


def power_zone_cuts(th: Thresholds) -> list[float] | None:
    if not th.critical_power_w:
        return None
    return [th.critical_power_w * f for f in POWER_ZONE_CUTS]


def _round(value: float | None) -> float | None:
    return round(value, 3) if value is not None else None


def bands(cuts: list[float] | None, names: tuple[str, ...]) -> list[dict[str, object]]:
    if not cuts:
        return []
    out: list[dict[str, object]] = []
    lows: list[float | None] = [None, *cuts]
    highs: list[float | None] = [*cuts, None]
    for i, name in enumerate(names):
        out.append(
            {
                "zone": i + 1,
                "name": name,
                "low": _round(lows[i]),
                "high": _round(highs[i]),
            }
        )
    return out
