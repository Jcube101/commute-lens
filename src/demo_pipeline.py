"""
demo_pipeline.py — runs the SYNTHETIC GPX through the real parser and clustering.

This is the point of the demo: the same parser.py and cluster.py that process
real commutes classify and cluster the fictional ones. Each commuter is run
separately with its own public anchors. main.py is never imported, so nothing
here touches the sheet, Bluelink, the weather API or any personal file.

Outputs (gitignored, regenerated): data/demo/work/<profile>/master_trips.csv
"""

import csv
import fcntl
import json
import time
from multiprocessing import Pool
from typing import Dict, List

import cluster
from demo_common import (
    GEOCODE_CACHE_PATH, GPX_DIR, WORK_DIR, install_privacy_guard,
    load_profiles, write_json,
)
from parser import Anchor, parse_trips, write_csv

MIN_TRIP_POINTS = 10
MERGE_GAP_MINUTES = 30
STOP_MIN_MINUTES = 20.0
_GEOCODE_LOCK = WORK_DIR / ".geocode.lock"   # gitignored
_real_reverse_geocode = cluster.reverse_geocode


def _cached_reverse_geocode(lat: float, lon: float) -> str:
    """
    cluster.reverse_geocode with a committed cache in front of it.

    Route labels then come from the cache on every later run (offline and
    reproducible). On a miss the real function is called under a file lock, so
    parallel workers still make at most one Nominatim request per second.
    """
    key = f"{lat:.4f},{lon:.4f}"
    with open(_GEOCODE_LOCK, "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        cache: Dict[str, str] = {}
        if GEOCODE_CACHE_PATH.exists():
            with open(GEOCODE_CACHE_PATH, encoding="utf-8") as f:
                cache = json.load(f)
        if key in cache:
            return cache[key]
        name = _real_reverse_geocode(lat, lon)
        time.sleep(1.2)
        if name:
            cache[key] = name
            write_json(GEOCODE_CACHE_PATH, cache, compact=False)
        return name


def anchors_for(profile: dict, cfg: dict):
    radii, dummy = cfg["anchor_radii"], cfg["dummy_mall"]
    home = Anchor("HOME", profile["home"]["lat"], profile["home"]["lon"], radii["home_m"])
    office = Anchor("OFFICE", profile["office"]["lat"], profile["office"]["lon"], radii["office_m"])
    mall = Anchor(dummy["name"], dummy["lat"], dummy["lon"], dummy["radius_m"])
    return home, office, mall


def run_profile(profile_id: str) -> Dict:
    install_privacy_guard()
    cluster.reverse_geocode = _cached_reverse_geocode
    cfg = load_profiles()
    profile = next(p for p in cfg["profiles"] if p["id"] == profile_id)
    home, office, mall = anchors_for(profile, cfg)
    gpx_dir = str(GPX_DIR / profile_id)
    csv_path = str(WORK_DIR / profile_id / "master_trips.csv")

    trips, discarded = parse_trips(
        gpx_dir, home, office, mall, MIN_TRIP_POINTS, MERGE_GAP_MINUTES,
        STOP_MIN_MINUTES, waypoints=[],
    )
    write_csv(trips, csv_path)
    summary = cluster.run_clustering(csv_path, gpx_dir)

    with open(csv_path, newline="", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    flagged = [r for r in rows if r["partial"] == "True" or r["stop_detected"] == "True"
               or r["walk_detected"] == "True" or r["dwell_stops"] or r["near_office"] == "True"]
    return {
        "profile": profile_id, "trips": len(rows), "discarded": len(discarded),
        "flagged": len(flagged), "cluster_summary": summary,
        "directions": {d: sum(1 for r in rows if r["direction"] == d)
                       for d in ("Home to Office", "Office to Home")},
        "clusters": {d: sorted({r["route_cluster"] for r in rows if r["direction"] == d})
                     for d in ("Home to Office", "Office to Home")},
    }


def run_all(jobs: int = 4) -> List[Dict]:
    ids = [p["id"] for p in load_profiles()["profiles"]]
    with Pool(min(jobs, len(ids))) as pool:
        results = pool.map(run_profile, ids)
    for r in results:
        print(f"  {r['profile']:22s} {r['trips']} trips classified, {r['discarded']} discarded, "
              f"{r['flagged']} flagged (partial/stop/walk/dwell)")
        for d, labels in r["clusters"].items():
            print(f"      {d}: {r['directions'][d]} trips, routes: {labels}")
    write_json(WORK_DIR / "pipeline_summary.json",
               [{k: v for k, v in r.items() if k != "cluster_summary"} for r in results], compact=False)
    return results
