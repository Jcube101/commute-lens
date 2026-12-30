"""
demo_export.py — turns the SYNTHETIC trips into compact JSON for the demo site.

Input is what the real parser and clustering produced for the fictional
commuters (data/demo/work/<profile>/master_trips.csv) plus the synthetic GPX.
Speeds are measured from the GPX timestamps, not read from the speed model:
each route is cut into 250 m segments and every trip's time through every
segment is recovered from its track. Slow stretches are then found from those
measurements and only afterwards matched to the named junctions by location.

Per cell the export also lists every morning (minutes, route, heavy rain) so
the site can draw the spread, and for each route the time on the run-up to
each junction that was found to queue.

Output (committed): data/demo/web/index.json and data/demo/web/<profile>.json
"""

import csv
import math
from typing import Dict, List, Optional, Tuple

from cluster import load_trip_points, subsample_points, symmetric_track_distance
from demo_common import (
    GPX_DIR, SYNTHETIC_NOTICE, WEB_DIR, WORK_DIR, load_bottlenecks, load_profiles, write_json,
)
from demo_routes import Route, load_routes, point_at, subsample_route

SEGMENT_M = 250.0
WINDOWS = [("before8", "Before 8"), ("8to9", "8 to 9"), ("after9", "After 9")]
WEATHERS = [("clear", "Clear"), ("rain", "Rain")]
# A segment is "slow" when its median speed is under this share of the route's
# typical speed in the same conditions. A run of slow segments is a hotspot
# when it costs at least HOTSPOT_MIN_DELAY_MIN against that typical speed.
HOTSPOT_SPEED_RATIO = 0.65
HOTSPOT_MIN_DELAY_MIN = 1.0
HOTSPOT_NAME_RADIUS_M = 400.0
MAX_ROUTE_MATCH_M = 150.0
# The run-up to a junction: this far upstream of it to this far past it, clipped
# where the previous junction's run-up ends. Long enough to hold the queues the
# speed model grows on bad days, which spill past the usual hotspot.
APPROACH_UP_M = 3000.0
APPROACH_DOWN_M = 250.0


def percentile(values: List[float], q: float) -> float:
    v = sorted(values)
    pos = (len(v) - 1) * q
    lo = int(math.floor(pos))
    hi = min(lo + 1, len(v) - 1)
    return v[lo] + (v[hi] - v[lo]) * (pos - lo)


def window_of(departure_time: str) -> Optional[str]:
    hour = int(departure_time[11:13])
    if hour < 8:
        return "before8"
    if hour < 9:
        return "8to9"
    return "after9" if hour < 12 else None


def segment_times(route: Route, points) -> List[float]:
    """Seconds this trip spent in each SEGMENT_M stretch of the route."""
    kx_lat = route.coords[0][0]
    kx = 111_320.0 * math.cos(math.radians(kx_lat))
    ky = 110_540.0
    n = len(route.seg_len_m)
    idx = 0
    s_list, t_list = [], []
    t0 = points[0].time
    best_s = 0.0
    for p in points:
        best_d, best_i, cand_s = float("inf"), idx, best_s
        for i in range(max(0, idx - 3), min(n, idx + 80)):
            (la1, lo1), (la2, lo2) = route.coords[i], route.coords[i + 1]
            ax, ay = (lo1 - p.lon) * kx, (la1 - p.lat) * ky
            dx, dy = (lo2 - lo1) * kx, (la2 - la1) * ky
            den = dx * dx + dy * dy
            f = 0.0 if den == 0 else max(0.0, min(1.0, -(ax * dx + ay * dy) / den))
            d = (ax + f * dx) ** 2 + (ay + f * dy) ** 2
            if d < best_d:
                best_d, best_i, cand_s = d, i, route.cum_m[i] + f * route.seg_len_m[i]
        idx = best_i
        best_s = max(best_s, cand_s)          # keep distance-along-route monotone
        s_list.append(best_s)
        t_list.append((p.time - t0).total_seconds())

    n_seg = int(math.ceil(route.length_m / SEGMENT_M))
    bounds = [min(k * SEGMENT_M, route.length_m) for k in range(n_seg + 1)]
    cross, j = [], 0
    for b in bounds:
        while j < len(s_list) - 1 and s_list[j + 1] < b:
            j += 1
        if b <= s_list[0]:
            cross.append(t_list[0])
        elif j >= len(s_list) - 1 or s_list[j + 1] == s_list[j]:
            cross.append(t_list[min(j + 1, len(t_list) - 1)])
        else:
            f = (b - s_list[j]) / (s_list[j + 1] - s_list[j])
            cross.append(t_list[j] + f * (t_list[j + 1] - t_list[j]))
    return [max(0.5, cross[k + 1] - cross[k]) for k in range(n_seg)]


def segment_lengths(route: Route) -> List[float]:
    n_seg = int(math.ceil(route.length_m / SEGMENT_M))
    return [min((k + 1) * SEGMENT_M, route.length_m) - k * SEGMENT_M for k in range(n_seg)]


def segment_geometry(route: Route) -> List[List[List[float]]]:
    """One [lon, lat] polyline per segment (plain pairs, so the leak check can read them)."""
    out = []
    for k, seg_len in enumerate(segment_lengths(route)):
        s0, s1 = k * SEGMENT_M, k * SEGMENT_M + seg_len
        pts = [point_at(route, s0)[:2]]
        pts += [c for c, cum in zip(route.coords, route.cum_m) if s0 < cum < s1]
        pts.append(point_at(route, s1)[:2])
        out.append([[round(lon, 5), round(lat, 5)] for lat, lon in pts])
    return out


def reliability(durations: List[float]) -> Dict:
    p10, p50, p90 = (percentile(durations, q) for q in (0.1, 0.5, 0.9))
    buffer_index = (p90 - p50) / p50
    return {
        "n": len(durations), "p10": round(p10, 1), "p50": round(p50, 1), "p90": round(p90, 1),
        "buffer_min": round(p90 - p50, 1), "buffer_index": round(buffer_index, 3),
        # 100 = arrival time barely varies; 0 = the bad days take 50%+ longer than a typical day
        "score": int(round(100 * (1 - min(1.0, buffer_index / 0.5)))),
    }


def find_hotspots(route: Route, speeds: List[float], bottlenecks: List[dict]) -> List[Dict]:
    lens = segment_lengths(route)
    typical = percentile(speeds, 0.5)
    hot = [v <= HOTSPOT_SPEED_RATIO * typical for v in speeds]
    out, k = [], 0
    while k < len(hot):
        if not hot[k]:
            k += 1
            continue
        j = k
        while j + 1 < len(hot) and hot[j + 1]:
            j += 1
        length = sum(lens[k:j + 1])
        secs = sum(lens[i] / (speeds[i] / 3.6) for i in range(k, j + 1))
        delay_min = (secs - length / (typical / 3.6)) / 60.0
        if delay_min >= HOTSPOT_MIN_DELAY_MIN:
            s0, s1 = k * SEGMENT_M, k * SEGMENT_M + length
            name, named, best = None, False, HOTSPOT_NAME_RADIUS_M
            for h in route.hits:
                gap = 0.0 if s0 <= h.s_m <= s1 else min(abs(h.s_m - s0), abs(h.s_m - s1))
                if gap <= best:
                    best, name, named = gap, h.name, True
            lat, lon, _ = point_at(route, s1)      # head of the queue
            out.append({
                "name": name or f"Slow stretch at km {s0 / 1000:.1f}", "named": named,
                "lon": round(lon, 5), "lat": round(lat, 5),
                "delay_min": round(delay_min, 1), "length_m": int(round(length)),
                "speed_kmh": round(length / secs * 3.6, 1), "seg_from": k, "seg_to": j,
            })
        k = j + 1
    return sorted(out, key=lambda h: -h["delay_min"])


def queue_segments(hotspots: List[Dict]) -> set:
    """Segment numbers inside a queue at a named junction."""
    return {k for h in hotspots if h["named"] for k in range(h["seg_from"], h["seg_to"] + 1)}


def junction_approaches(route: Route, names: set) -> List[Dict]:
    """The run-up to each junction in names, in driving order, without overlaps."""
    lens = segment_lengths(route)
    out, free = [], 0
    for hit in sorted(route.hits, key=lambda h: h.s_m):
        if hit.name not in names:
            continue
        i = max(free, int(max(0.0, hit.s_m - APPROACH_UP_M) // SEGMENT_M))
        j = min(len(lens) - 1, int((hit.s_m + APPROACH_DOWN_M) // SEGMENT_M))
        if j < i:
            continue
        lat, lon, _ = point_at(route, hit.s_m)
        out.append({"name": hit.name, "lon": round(lon, 5), "lat": round(lat, 5),
                    "seg_from": i, "seg_to": j, "km": round(sum(lens[i:j + 1]) / 1000, 1)})
        free = j + 1
    return out


def queue_summary(route: Route, recs: List[dict], hotspots: List[Dict]) -> Optional[Dict]:
    """How much of the road the junction queues cover, and how much of a typical trip they take."""
    segs = queue_segments(hotspots)
    if not segs:
        return None
    lens = segment_lengths(route)
    shares = [sum(r["times"][k] for k in segs) / sum(r["times"]) for r in recs]
    metres = sum(lens[k] for k in segs)
    return {
        "junctions": len({h["name"] for h in hotspots if h["named"]}),
        "km": round(metres / 1000, 1), "road_share": round(metres / route.length_m, 3),
        "trip_share": round(percentile(shares, 0.5), 3), "n": len(recs),
    }


def rain_slower_share(recs: List[dict], n_seg: int) -> float:
    """Share of the route's segments whose median time is longer in rain than in clear weather."""
    clear = [r for r in recs if r["weather"] == "clear"]
    rain = [r for r in recs if r["weather"] == "rain"]
    slower = sum(1 for k in range(n_seg)
                 if percentile([r["times"][k] for r in rain], 0.5) > percentile([r["times"][k] for r in clear], 0.5))
    return round(slower / n_seg, 3)


def export_profile(profile: dict, routes: Dict[str, List[Route]], bottlenecks: List[dict]) -> Dict:
    pid = profile["id"]
    with open(WORK_DIR / pid / "master_trips.csv", newline="", encoding="utf-8") as f:
        trips = [r for r in csv.DictReader(f) if r["direction"] == "Home to Office"]
    with open(WORK_DIR / pid / "manifest.csv", newline="", encoding="utf-8") as f:
        weather_by_file = {r["filename"]: r["weather"] for r in csv.DictReader(f)}
    gpx_dir = str(GPX_DIR / pid)

    # Match each cluster the real clustering found to a road geometry, by shape.
    labels = sorted({t["route_cluster"] for t in trips})
    morning_routes = routes["outbound"]
    ref_tracks = {r.route_id: subsample_route(r) for r in morning_routes}
    cluster_route: Dict[str, Route] = {}
    for label in labels:
        first = next(t for t in trips if t["route_cluster"] == label)
        track = subsample_points(load_trip_points(gpx_dir, first["filename"]))
        dist = {rid: symmetric_track_distance(track, ref) for rid, ref in ref_tracks.items()}
        rid = min(dist, key=dist.get)
        if dist[rid] > MAX_ROUTE_MATCH_M:
            raise SystemExit(f"{pid}: cluster {label!r} matches no known road geometry ({dist})")
        cluster_route[label] = next(r for r in morning_routes if r.route_id == rid)
    if len({r.route_id for r in cluster_route.values()}) != len(labels):
        raise SystemExit(f"{pid}: two clusters matched the same road geometry")

    records = []
    for t in trips:
        window = window_of(t["departure_time"])
        if window is None:
            continue
        route = cluster_route[t["route_cluster"]]
        times = segment_times(route, load_trip_points(gpx_dir, t["filename"]))
        records.append({
            "route": route.route_id, "window": window,
            "weather": "clear" if weather_by_file[t["filename"]] == "Clear" else "rain",
            "heavy": weather_by_file[t["filename"]] == "Heavy Rain",
            "duration": float(t["adjusted_duration_mins"]), "times": times,
        })

    approaches: Dict[str, List[Dict]] = {}     # filled once the all-mornings hotspots are known

    def aggregate(recs: List[dict]) -> Optional[Dict]:
        if not recs:
            return None
        cell = reliability([r["duration"] for r in recs])
        # One row per morning: [minutes, route id, heavy rain 0/1]
        cell["mornings"] = sorted([round(r["duration"], 1), r["route"], int(r["heavy"])] for r in recs)
        cell["routes"] = {}
        for route in morning_routes:
            rr = [r for r in recs if r["route"] == route.route_id]
            if not rr:
                continue
            lens = segment_lengths(route)
            speeds = [round(lens[k] / percentile([r["times"][k] for r in rr], 0.5) * 3.6, 1)
                      for k in range(len(lens))]
            entry = reliability([r["duration"] for r in rr])
            entry["speed"] = speeds
            entry["hotspots"] = find_hotspots(route, speeds, bottlenecks)
            if route.route_id in approaches:
                entry["junctions"] = []
                for a in approaches[route.route_id]:
                    mins = [sum(r["times"][a["seg_from"]:a["seg_to"] + 1]) / 60.0 for r in rr]
                    entry["junctions"].append({"p50": round(percentile(mins, 0.5), 1),
                                               "p90": round(percentile(mins, 0.9), 1)})
            cell["routes"][route.route_id] = entry
        return cell

    cells = {"all|all": aggregate(records)}
    for route in morning_routes:
        entry = cells["all|all"]["routes"].get(route.route_id)
        if entry:
            names = {h["name"] for h in entry["hotspots"] if h["named"]}
            approaches[route.route_id] = junction_approaches(route, names)
    cells["all|all"] = aggregate(records)      # again, now with the junction figures
    for w, _ in WINDOWS:
        for x, _ in WEATHERS:
            cells[f"{w}|{x}"] = aggregate([r for r in records if r["window"] == w and r["weather"] == x])

    route_out = []
    for label, route in sorted(cluster_route.items(), key=lambda kv: kv[1].route_id):
        rr = [r for r in records if r["route"] == route.route_id]
        n = len(rr)
        route_out.append({
            "id": route.route_id, "label": label, "km": round(route.length_m / 1000, 1),
            "n": n, "share": round(n / len(records), 2), "segments": segment_geometry(route),
            "injected": [h.name for h in route.hits],
            "queue": queue_summary(route, rr, cells["all|all"]["routes"][route.route_id]["hotspots"]),
            "rain_slower_share": rain_slower_share(rr, len(segment_lengths(route))),
            "junctions": [{k: a[k] for k in ("name", "lon", "lat", "km")} for a in approaches[route.route_id]],
        })
    lons = [c[0] for r in route_out for seg in r["segments"] for c in seg]
    lats = [c[1] for r in route_out for seg in r["segments"] for c in seg]
    return {
        "synthetic": True, "notice": SYNTHETIC_NOTICE, "id": pid, "name": profile["name"],
        "from": profile["home"]["label"], "to": profile["office"]["label"],
        "home": [profile["home"]["lon"], profile["home"]["lat"]],
        "office": [profile["office"]["lon"], profile["office"]["lat"]],
        "bbox": [min(lons), min(lats), max(lons), max(lats)],
        "segment_m": SEGMENT_M, "trips": len(records), "routes": route_out, "cells": cells,
    }


def export_all() -> List[Dict]:
    cfg = load_profiles()
    routes = load_routes()
    bottlenecks = load_bottlenecks()
    out = []
    for profile in cfg["profiles"]:
        data = export_profile(profile, routes[profile["id"]], bottlenecks)
        write_json(WEB_DIR / f"{profile['id']}.json", data)
        out.append(data)
        cell = data["cells"]["all|all"]
        found = sorted({h["name"] for r in cell["routes"].values() for h in r["hotspots"]})
        print(f"  {profile['id']:22s} {data['trips']} morning trips  p50 {cell['p50']} p90 {cell['p90']} "
              f"score {cell['score']}  hotspots: {found}")
    write_json(WEB_DIR / "index.json", {
        "synthetic": True, "notice": SYNTHETIC_NOTICE,
        "seed": cfg["meta"]["seed"], "generator_version": cfg["meta"]["generator_version"],
        "working_days": cfg["simulation"]["working_days"],
        "windows": [{"id": i, "label": l} for i, l in WINDOWS],
        "weather": [{"id": i, "label": l} for i, l in WEATHERS],
        "profiles": [{"id": d["id"], "name": d["name"], "from": d["from"], "to": d["to"],
                      "trips": d["trips"], "routes": len(d["routes"])} for d in out],
        "attribution": "Road geometry (c) OpenStreetMap contributors (ODbL), routed with OSRM.",
    }, compact=False)
    return out
