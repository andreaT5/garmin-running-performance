"""Performance modelling: Jack Daniels' VDOT, race predictions and training
paces, plus the Riegel endurance model."""

import math

RACE_DISTANCES: tuple[tuple[float, str], ...] = (
    (1609.344, "1 mile"),
    (5000.0, "5 km"),
    (10000.0, "10 km"),
    (21097.5, "Half marathon"),
    (42195.0, "Marathon"),
)

# Daniels training intensities as fraction of VDOT (VO2max)
TRAINING_PACES: tuple[tuple[str, str, float, float], ...] = (
    ("Easy", "Aerobic base, long runs, recovery", 0.59, 0.74),
    ("Marathon", "Marathon-specific steady running", 0.75, 0.84),
    ("Threshold", "Comfortably hard, 20-60 min sustained", 0.83, 0.88),
    ("Interval", "3-5 min repeats at VO2max", 0.95, 1.00),
    ("Repetition", "Short fast reps, economy and speed", 1.05, 1.20),
)


def daniels_vo2(speed_m_min: float) -> float:
    """Oxygen cost (ml/kg/min) of running at a given speed (m/min)."""
    v = speed_m_min
    return -4.60 + 0.182258 * v + 0.000104 * v * v


def daniels_fraction(duration_min: float) -> float:
    """Fraction of VO2max sustainable for ``duration_min`` minutes."""
    t = duration_min
    return (
        0.8 + 0.1894393 * math.exp(-0.012778 * t) + 0.2989558 * math.exp(-0.1932605 * t)
    )


def vdot_from_performance(distance_m: float, time_s: float) -> float | None:
    if distance_m <= 0 or time_s <= 0:
        return None
    t_min = time_s / 60.0
    v = distance_m / t_min
    vdot = daniels_vo2(v) / daniels_fraction(t_min)
    if not 15 <= vdot <= 95:
        return None
    return vdot


def time_for_vdot(vdot: float, distance_m: float) -> float:
    """Predicted race time (s) for ``distance_m`` at the given VDOT (bisection)."""
    lo, hi = distance_m / 12.0, distance_m / 0.5  # between 12 m/s and 0.5 m/s
    for _ in range(80):
        mid = (lo + hi) / 2
        value = vdot_from_performance_unbounded(distance_m, mid)
        if value > vdot:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def vdot_from_performance_unbounded(distance_m: float, time_s: float) -> float:
    t_min = time_s / 60.0
    return daniels_vo2(distance_m / t_min) / daniels_fraction(t_min)


def speed_for_vo2(vo2: float) -> float:
    """Inverse of :func:`daniels_vo2`: speed (m/s) eliciting ``vo2``."""
    a, b, c = 0.000104, 0.182258, -4.60 - vo2
    disc = b * b - 4 * a * c
    if disc < 0:
        return 0.0
    v_m_min = (-b + math.sqrt(disc)) / (2 * a)
    return max(v_m_min / 60.0, 0.0)


def threshold_speed_from_vdot(vdot: float) -> float:
    return speed_for_vo2(0.88 * vdot)


def riegel(time_s: float, distance_m: float, target_m: float, k: float = 1.06) -> float:
    return time_s * math.pow(target_m / distance_m, k)


def training_paces(vdot: float) -> list[dict[str, float | str]]:
    out: list[dict[str, float | str]] = []
    for name, description, lo, hi in TRAINING_PACES:
        out.append(
            {
                "name": name,
                "description": description,
                "min_speed_mps": round(speed_for_vo2(lo * vdot), 4),
                "max_speed_mps": round(speed_for_vo2(hi * vdot), 4),
            }
        )
    return out


def tanaka_max_hr(age: float) -> float:
    return 208.0 - 0.7 * age
