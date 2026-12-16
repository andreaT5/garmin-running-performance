"""Training-load modelling (Banister impulse-response / Performance Manager).

* CTL "fitness": 42-day exponentially weighted average of daily load
* ATL "fatigue": 7-day exponentially weighted average of daily load
* TSB "form": CTL - ATL
* ACWR: acute (7 d) / chronic (28 d) workload ratio (rolling averages)
* Monotony (Foster): mean / standard deviation of the last 7 daily loads
"""

import math
from dataclasses import dataclass

CTL_DAYS = 42.0
ATL_DAYS = 7.0


@dataclass
class FitnessPoint:
    load: float
    ctl: float
    atl: float
    tsb: float
    acwr: float | None


def fitness_series(daily_loads: list[float]) -> list[FitnessPoint]:
    out: list[FitnessPoint] = []
    ctl = atl = 0.0
    for i, load in enumerate(daily_loads):
        ctl += (load - ctl) / CTL_DAYS
        atl += (load - atl) / ATL_DAYS
        acute = sum(daily_loads[max(0, i - 6) : i + 1]) / 7.0
        chronic_window = daily_loads[max(0, i - 27) : i + 1]
        chronic = sum(chronic_window) / 28.0
        acwr = acute / chronic if i >= 20 and chronic > 1.0 else None
        out.append(FitnessPoint(load=load, ctl=ctl, atl=atl, tsb=ctl - atl, acwr=acwr))
    return out


def monotony(last_7_loads: list[float]) -> float | None:
    if len(last_7_loads) < 7:
        return None
    mean = sum(last_7_loads) / 7.0
    var = sum((x - mean) ** 2 for x in last_7_loads) / 7.0
    if mean <= 0 or var <= 0:
        return None
    return mean / math.sqrt(var)
