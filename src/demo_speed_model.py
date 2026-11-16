"""
demo_speed_model.py — hand-set traffic model for the SYNTHETIC demo.

Turns a route (OSRM geometry + free-flow speeds) plus a departure time and a
weather label into a second-by-second drive. Every number in this file was
chosen by hand from public knowledge of Bengaluru traffic. Nothing here is
fitted to, or derived from, anybody's recorded trips.

Ingredients, in the order they are applied to each stretch of road:
  1. free-flow speed from OSRM
  2. time-of-day congestion, evaluated at the clock time the car reaches the
     stretch (so an early start can still drive into the peak)
  3. weather, day-of-week and a per-day "good day / bad day" factor
  4. smooth random variation along the road
  5. signal slowdowns at fixed positions on non-arterial roads
  6. queues upstream of the named bottlenecks, longer at peak and in rain

The model never brings the car to a standstill and never drops below
MIN_SPEED_KMH: the synthetic data contains no stops, dwells or walks at all.
"""

import math
import random
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple

from demo_routes import Route

MIN_SPEED_KMH = 7.5           # stays above the parser's 7 km/h walking threshold
MAX_ACCEL_MS2 = 1.2
NOISE_CELL_M = 100.0
QUEUE_RECOVERY_M = 200.0

# Share of free-flow speed achieved on arterial roads, by hour of day (IST).
ARTERIAL_CURVE = [
    (0, 0.95), (5, 0.95), (6, 0.85), (7, 0.70), (8, 0.50), (9, 0.37), (10, 0.37),
    (11, 0.46), (13, 0.55), (16, 0.50), (17.5, 0.38), (19, 0.33), (20.5, 0.42),
    (22, 0.70), (24, 0.95),
]
WEATHER_FACTOR = {"Clear": 1.0, "Rain": 0.82, "Heavy Rain": 0.70}
WEATHER_NOISE = {"Clear": 1.0, "Rain": 1.5, "Heavy Rain": 1.8}
# Monday..Friday, morning and evening legs.
DOW_FACTOR = {"am": [0.97, 1.0, 1.0, 0.99, 1.04], "pm": [1.0, 1.0, 1.0, 0.98, 0.93]}
DAY_SIGMA = 0.07
ROAD_SIGMA = 0.10
BOTTLENECK_DAY_SIGMA = 0.30
WATERLOG_PROBABILITY = 0.5    # heavy rain only: one bottleneck on the route floods
WATERLOG_QUEUE_MULT = 2.2
SIGNAL_MEAN_SPACING_M = 1500.0
SIGNAL_PROBABILITY = 0.55


def interp(curve: List[Tuple[float, float]], x: float) -> float:
    if x <= curve[0][0]:
        return curve[0][1]
    for (x0, y0), (x1, y1) in zip(curve, curve[1:]):
        if x <= x1:
            return y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return curve[-1][1]


def congestion_factor(hour: float, free_kmh: float) -> float:
    """Share of free-flow speed achieved. Arterials lose more than back streets."""
    arterial = interp(ARTERIAL_CURVE, hour)
    weight = min(1.0, max(0.0, (free_kmh - 25.0) / 30.0))
    return 1.0 - (1.0 - arterial) * (0.55 + 0.45 * weight)


def signal_positions(route: Route, seed: int) -> List[float]:
    """Fixed signal locations for a route (the same on every trip)."""
    rng = random.Random(f"{seed}|signals|{route.source}")
    out, s = [], 400.0
    while True:
        s += rng.expovariate(1.0 / SIGNAL_MEAN_SPACING_M) + 250.0
        if s > route.length_m - 400.0:
            return out
        i = 0
        while route.cum_m[i + 1] < s:
            i += 1
        if route.seg_free_kmh[i] < 55.0:
            out.append(s)


@dataclass
class DriveState:
    t_s: float       # seconds since departure
    s_m: float       # metres along the route
    v_ms: float


@dataclass
class TripPlan:
    """Everything random about one trip, drawn up front."""
    base_factor: float
    road_noise: List[float]
    signal_zones: List[Tuple[float, float, float]]          # (start_m, end_m, cap_kmh)
    bottleneck_day: Dict[str, float]                        # id -> queue length multiplier
    crawl_mult: Dict[str, float]
    queue_m: Dict[str, float]                               # filled in as the car arrives
    phase: float


def plan_trip(route: Route, depart: datetime, weather: str, seed: int,
              rng: random.Random) -> TripPlan:
    leg_key = "am" if depart.hour < 14 else "pm"
    day = math.exp(rng.gauss(0.0, DAY_SIGMA * WEATHER_NOISE[weather]))
    base = WEATHER_FACTOR[weather] * DOW_FACTOR[leg_key][depart.weekday()] * day

    sigma = ROAD_SIGMA * WEATHER_NOISE[weather]
    n_cells = int(route.length_m / NOISE_CELL_M) + 2
    noise, x = [], rng.gauss(0.0, sigma)
    for _ in range(n_cells):
        noise.append(x)
        x = 0.8 * x + 0.6 * rng.gauss(0.0, sigma)

    zones = []
    for s in signal_positions(route, seed):
        if rng.random() < SIGNAL_PROBABILITY:
            zones.append((s - rng.uniform(60.0, 180.0), s, rng.uniform(9.0, 14.0)))

    rain_key = {"Rain": "rain", "Heavy Rain": "heavy"}.get(weather)
    bn_day, crawl = {}, {}
    for h in route.hits:
        bn_day[h.id] = math.exp(rng.gauss(0.0, BOTTLENECK_DAY_SIGMA))
        crawl[h.id] = 1.0
    if weather == "Heavy Rain" and route.hits and rng.random() < WATERLOG_PROBABILITY:
        flooded = rng.choice(route.hits).id
        bn_day[flooded] *= WATERLOG_QUEUE_MULT
        crawl[flooded] = 0.85
    plan = TripPlan(base, noise, zones, bn_day, crawl, {}, rng.uniform(0.0, 6.283))
    plan.rain_key = rain_key   # type: ignore[attr-defined]
    return plan


def drive(route: Route, depart: datetime, weather: str, plan: TripPlan,
          bottlenecks: Dict[str, dict]) -> List[DriveState]:
    """Simulate the trip at 1-second resolution. Returns one state per second."""
    states: List[DriveState] = []
    depart_hour = depart.hour + depart.minute / 60.0 + depart.second / 3600.0
    seg = 0
    s, t = 0.0, 0.0
    v = 10.0 / 3.6
    length = route.length_m
    hits = route.hits
    n_seg = len(route.seg_len_m)

    while s < length:
        states.append(DriveState(t, s, v))
        hour = depart_hour + t / 3600.0
        while seg < n_seg - 1 and route.cum_m[seg + 1] <= s:
            seg += 1
        free = route.seg_free_kmh[seg]
        target = free * congestion_factor(hour, free) * plan.base_factor
        target *= math.exp(plan.road_noise[int(s / NOISE_CELL_M)])

        for z0, z1, cap in plan.signal_zones:
            if z0 <= s <= z1:
                target = min(target, cap)

        for h in hits:
            b = bottlenecks[h.id]
            q = plan.queue_m.get(h.id)
            if q is None:
                # Queue length is fixed when the car reaches the back of it.
                cand = b["queue_m"] * interp(b["severity"], hour) * plan.bottleneck_day[h.id]
                if plan.rain_key:   # type: ignore[attr-defined]
                    cand *= b["rain_mult"][plan.rain_key]   # type: ignore[attr-defined]
                cand = min(cand, h.s_m - 50.0)
                if s >= h.s_m - cand:
                    plan.queue_m[h.id] = q = cand
            if q is None:
                continue
            crawl = b["crawl_kmh"] * plan.crawl_mult[h.id]
            crawl *= 1.0 + 0.3 * math.sin(s / 11.0 + plan.phase)   # stop-go ripple
            if h.s_m - q <= s <= h.s_m:
                target = min(target, crawl)
            elif h.s_m < s < h.s_m + QUEUE_RECOVERY_M:
                f = (s - h.s_m) / QUEUE_RECOVERY_M
                target = min(target, crawl + f * (target - crawl))

        target_ms = max(MIN_SPEED_KMH, target) / 3.6
        dv = target_ms - v
        v += max(-2.0 * MAX_ACCEL_MS2, min(MAX_ACCEL_MS2, dv))
        v = max(MIN_SPEED_KMH / 3.6, v)
        s += v
        t += 1.0

    states.append(DriveState(t, length, v))
    return states
