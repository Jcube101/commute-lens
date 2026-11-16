"""
demo_gpx.py — writes the SYNTHETIC commuters' trips as OsmAnd-style GPX.

For every fictional commuter this builds a schedule of simulated working days
(departure time, weather, route choice), drives each leg with the speed model
and writes one GPX file per leg into data/demo/gpx/<profile>/ (gitignored).
A manifest with the generator's ground truth goes to data/demo/work/<profile>/.

The output is byte-reproducible from the seed in data/demo/profiles.yaml.
"""

import csv
import hashlib
import json
import math
import random
import shutil
from datetime import date, datetime, timedelta, timezone
from multiprocessing import Pool
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from demo_common import (
    GPX_DIR, SAMPLES_DIR, SYNTHETIC_NOTICE, WORK_DIR, load_bottlenecks, load_profiles,
)
from demo_routes import Route, load_routes, point_at
from demo_speed_model import MIN_SPEED_KMH, drive, plan_trip

IST = timezone(timedelta(hours=5, minutes=30))
WINDOWS = ("before8", "8to9", "after9")
# Departure minute-of-day range for each morning window, and for the evening leg.
WINDOW_MINUTES = {"before8": (7 * 60, 8 * 60 - 1), "8to9": (8 * 60, 9 * 60 - 1), "after9": (9 * 60, 10 * 60 + 15)}
EVENING_MINUTES = (17 * 60 + 15, 20 * 60 + 15)
LOG_INTERVALS_S = (4, 5, 5, 5, 6)       # OsmAnd logs every ~5 s while moving
GPS_SIGMA_M = 3.0
MANIFEST_FIELDS = ["filename", "date", "leg", "departure_ist", "window", "weather",
                   "route_id", "sim_duration_min", "queues_m"]


def working_days(start: str, n: int) -> List[date]:
    d, out = date.fromisoformat(start), []
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


def weather_group(weather: str) -> str:
    return "clear" if weather == "Clear" else "rain"


def build_schedule(profile: dict, sim: dict, seed: int, has_alt: Dict[str, bool]) -> List[dict]:
    """
    One entry per leg. The morning leg is stratified so every departure window
    x weather cell gets the same number of trips; the evening leg is random.
    """
    rng = random.Random(f"{seed}|schedule|{profile['id']}")
    days = working_days(sim["start_date"], sim["working_days"])
    share = profile.get("alt_route_share", sim["alt_route_share"])

    order = list(range(len(days)))
    rng.shuffle(order)
    n_rain = round(sim["morning_rain_share"] * len(days))
    morning: Dict[int, dict] = {}
    for group, idxs in (("rain", order[:n_rain]), ("clear", order[n_rain:])):
        n_heavy = round(sim["heavy_rain_share"] * len(idxs)) if group == "rain" else 0
        for k, day_idx in enumerate(idxs):
            window = WINDOWS[k % 3]
            weather = "Clear" if group == "clear" else ("Heavy Rain" if k < n_heavy else "Rain")
            morning[day_idx] = {"window": window, "weather": weather, "route_id": "A"}
        if has_alt["outbound"]:
            for window in WINDOWS:
                cell = [i for i in idxs if morning[i]["window"] == window]
                rng.shuffle(cell)
                for i in cell[:round(share * len(cell))]:
                    morning[i]["route_id"] = "B"

    legs = []
    for day_idx, d in enumerate(days):
        m = morning[day_idx]
        lo, hi = WINDOW_MINUTES[m["window"]]
        minute = rng.randint(lo, hi)
        depart = datetime(d.year, d.month, d.day, minute // 60, minute % 60, rng.randint(0, 59), tzinfo=IST)
        legs.append({"leg": "outbound", "depart": depart, **m})

        minute = rng.randint(*EVENING_MINUTES)
        depart = datetime(d.year, d.month, d.day, minute // 60, minute % 60, rng.randint(0, 59), tzinfo=IST)
        if rng.random() < sim["evening_rain_share"]:
            weather = "Heavy Rain" if rng.random() < sim["heavy_rain_share"] else "Rain"
        else:
            weather = "Clear"
        route_id = "B" if has_alt["return"] and rng.random() < share else "A"
        legs.append({"leg": "return", "depart": depart, "window": "evening",
                     "weather": weather, "route_id": route_id})
    return legs


def cell_counts(legs: List[dict]) -> Dict[Tuple[str, str], int]:
    out: Dict[Tuple[str, str], int] = {}
    for l in legs:
        if l["leg"] == "outbound":
            key = (l["window"], weather_group(l["weather"]))
            out[key] = out.get(key, 0) + 1
    return out


def render_gpx(route: Route, depart: datetime, weather: str, seed: int, key: str,
               bottlenecks: Dict[str, dict]) -> Tuple[str, float, Dict[str, float]]:
    """Simulate one leg. Returns (gpx text, duration in minutes, queue lengths)."""
    rng = random.Random(f"{seed}|trip|{key}")
    plan = plan_trip(route, depart, weather, seed, rng)
    states = drive(route, depart, weather, plan, bottlenecks)

    depart_utc = depart.astimezone(timezone.utc).replace(microsecond=0)
    lines = [
        "<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>",
        '<gpx version="1.1" creator="commute-lens generate_demo.py (SYNTHETIC)" '
        'xmlns="http://www.topografix.com/GPX/1/1" '
        'xmlns:osmand="https://osmand.net/docs/technical/osmand-file-formats/osmand-gpx">',
        "  <metadata>",
        f"    <name>{key}</name>",
        f"    <desc>{SYNTHETIC_NOTICE}</desc>",
        "  </metadata>",
        "  <trk>",
        "    <trkseg>",
    ]
    ex = ey = 0.0            # slowly wandering GPS error, metres
    seg_idx = 0
    i = 0
    last = len(states) - 1
    while True:
        st = states[i]
        lat, lon, seg_idx = point_at(route, st.s_m, seg_idx)
        ex = 0.7 * ex + 0.714 * rng.gauss(0.0, GPS_SIGMA_M)
        ey = 0.7 * ey + 0.714 * rng.gauss(0.0, GPS_SIGMA_M)
        lat += ey / 110_540.0
        lon += ex / (111_320.0 * math.cos(math.radians(lat)))
        when = depart_utc + timedelta(seconds=int(st.t_s))
        # Never report below walking speed: the demo contains no walks or stops.
        speed = max(MIN_SPEED_KMH / 3.6 + 0.02, st.v_ms + rng.gauss(0.0, 0.15))
        hdop = rng.choice((0.6, 0.7, 0.8, 0.9, 1.0, 1.2))
        lines.append(
            f'      <trkpt lat="{lat:.7f}" lon="{lon:.7f}">'
            f"<time>{when.strftime('%Y-%m-%dT%H:%M:%SZ')}</time><hdop>{hdop:.1f}</hdop>"
            f"<extensions><osmand:speed>{speed:.1f}</osmand:speed></extensions></trkpt>"
        )
        if i == last:
            break
        i = min(last, i + rng.choice(LOG_INTERVALS_S))
    lines += ["    </trkseg>", "  </trk>", "</gpx>", ""]
    queues = {k: round(v) for k, v in sorted(plan.queue_m.items())}
    return "\n".join(lines), states[-1].t_s / 60.0, queues


def gpx_filename(depart: datetime) -> str:
    return depart.strftime("%Y-%m-%d_%H-%M_%a.gpx")   # OsmAnd's naming


def generate_profile(profile_id: str, out_root: Optional[str] = None,
                     limit_days: Optional[int] = None) -> Dict:
    """Generate every GPX for one commuter. Returns a small summary."""
    cfg = load_profiles()
    sim = dict(cfg["simulation"])
    if limit_days:
        sim["working_days"] = limit_days
    seed = cfg["meta"]["seed"]
    profile = next(p for p in cfg["profiles"] if p["id"] == profile_id)
    routes = load_routes()[profile_id]
    by_id = {leg: {r.route_id: r for r in rs} for leg, rs in routes.items()}
    bottlenecks = {b["id"]: b for b in load_bottlenecks()}
    has_alt = {leg: "B" in by_id[leg] for leg in by_id}

    gpx_dir = Path(out_root) / profile_id if out_root else GPX_DIR / profile_id
    work_dir = (Path(out_root) / "work" / profile_id) if out_root else WORK_DIR / profile_id
    if gpx_dir.exists():
        shutil.rmtree(gpx_dir)
    gpx_dir.mkdir(parents=True)
    work_dir.mkdir(parents=True, exist_ok=True)

    legs = build_schedule(profile, sim, seed, has_alt)
    digest = hashlib.sha256()
    rows = []
    for l in legs:
        name = gpx_filename(l["depart"])
        key = f"{profile_id}|{name}"
        text, minutes, queues = render_gpx(by_id[l["leg"]][l["route_id"]], l["depart"],
                                           l["weather"], seed, key, bottlenecks)
        data = text.encode("utf-8")
        (gpx_dir / name).write_bytes(data)
        digest.update(name.encode())
        digest.update(data)
        rows.append({
            "filename": name, "date": l["depart"].date().isoformat(), "leg": l["leg"],
            "departure_ist": l["depart"].strftime("%Y-%m-%d %H:%M:%S"), "window": l["window"],
            "weather": l["weather"], "route_id": l["route_id"],
            "sim_duration_min": f"{minutes:.1f}", "queues_m": json.dumps(queues, sort_keys=True),
        })
    with open(work_dir / "manifest.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=MANIFEST_FIELDS, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)
    return {"profile": profile_id, "files": len(rows), "sha256": digest.hexdigest(),
            "cells": cell_counts(legs), "rows": rows}


def _percentile(values: List[float], q: float) -> float:
    v = sorted(values)
    if not v:
        return float("nan")
    pos = (len(v) - 1) * q
    lo = int(math.floor(pos))
    hi = min(lo + 1, len(v) - 1)
    return v[lo] + (v[hi] - v[lo]) * (pos - lo)


def duration_table(summaries: List[Dict]) -> str:
    lines = [f"{'commuter':22s} {'window':8s} {'weather':6s} {'n':>3s} {'p50':>6s} {'p90':>6s}"]
    for s in summaries:
        for window in WINDOWS:
            for group in ("clear", "rain"):
                d = [float(r["sim_duration_min"]) for r in s["rows"]
                     if r["leg"] == "outbound" and r["window"] == window
                     and weather_group(r["weather"]) == group]
                lines.append(f"{s['profile']:22s} {window:8s} {group:6s} {len(d):3d} "
                             f"{_percentile(d, 0.5):6.1f} {_percentile(d, 0.9):6.1f}")
    return "\n".join(lines)


def write_samples(summaries: List[Dict]) -> None:
    """Copy two example morning trips per commuter (one clear, one rain) for readers."""
    if SAMPLES_DIR.exists():
        shutil.rmtree(SAMPLES_DIR)
    for s in summaries:
        dest = SAMPLES_DIR / s["profile"]
        dest.mkdir(parents=True)
        for group in ("clear", "rain"):
            row = next(r for r in s["rows"] if r["leg"] == "outbound"
                       and r["window"] == "8to9" and weather_group(r["weather"]) == group)
            shutil.copyfile(GPX_DIR / s["profile"] / row["filename"], dest / row["filename"])


def generate_all(jobs: int = 4) -> List[Dict]:
    cfg = load_profiles()
    ids = [p["id"] for p in cfg["profiles"]]
    with Pool(min(jobs, len(ids))) as pool:
        summaries = pool.map(generate_profile, ids)
    floor = cfg["simulation"]["min_trips_per_cell"]
    for s in summaries:
        low = {k: n for k, n in s["cells"].items() if n < floor}
        if low or len(s["cells"]) != 6:
            raise SystemExit(f"{s['profile']}: cells below the {floor}-trip floor: {low}")
        print(f"  {s['profile']:22s} {s['files']} GPX  sha256 {s['sha256'][:16]}")
    write_samples(summaries)
    print(duration_table(summaries))
    return summaries
