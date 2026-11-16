"""
demo_routes.py — road geometry for the SYNTHETIC demo commuters.

Fetches driving routes from the public OSRM demo server once, caches the raw
responses in data/demo/osrm_cache/ (committed), and turns them into Route
objects the speed model can drive along. After the first fetch the generator
is fully offline.

OSRM demo server policy: max 1 request/second, non-commercial, identify the
client. See demo_common.polite_get_json.
"""

import json
import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from demo_common import (
    OSRM_CACHE_DIR, FetchError, load_bottlenecks, load_profiles,
    polite_get_json, write_json,
)
from parser import haversine

OSRM_BASE = "http://router.project-osrm.org/route/v1/driving/"
OSRM_PARAMS = (
    "?alternatives=3&overview=full&geometries=geojson"
    "&annotations=speed,distance,duration&steps=false"
)
LEGS = ("outbound", "return")
# Two alternatives must differ by at least this much (cluster.py's symmetric
# track distance) or the real clustering would merge them into one route.
MIN_ALT_SEPARATION_M = 700.0


@dataclass
class BottleneckHit:
    id: str
    name: str
    s_m: float          # distance along the route to the junction
    offset_m: float     # how close the route passes


@dataclass
class Route:
    profile_id: str
    leg: str            # "outbound" | "return"
    route_id: str       # "A" (main) | "B" (alternative)
    source: str         # cache file + index, for traceability
    coords: List[Tuple[float, float]]      # (lat, lon)
    seg_len_m: List[float]
    seg_free_kmh: List[float]
    cum_m: List[float] = field(default_factory=list)
    hits: List[BottleneckHit] = field(default_factory=list)

    @property
    def length_m(self) -> float:
        return self.cum_m[-1]

    @property
    def free_minutes(self) -> float:
        return sum(l / (v / 3.6) for l, v in zip(self.seg_len_m, self.seg_free_kmh)) / 60.0


# ---------------------------------------------------------------------------
# Fetch + cache
# ---------------------------------------------------------------------------

def _endpoints(profile: dict, leg: str) -> Tuple[dict, dict]:
    return (profile["home"], profile["office"]) if leg == "outbound" else (profile["office"], profile["home"])


def _cache_path(profile_id: str, leg: str, variant: str):
    return OSRM_CACHE_DIR / f"{profile_id}__{leg}__{variant}.json"


def _request_url(points: List[dict]) -> str:
    coords = ";".join(f"{p['lon']:.5f},{p['lat']:.5f}" for p in points)
    return OSRM_BASE + coords + OSRM_PARAMS


def fetch_cached(profile_id: str, leg: str, variant: str, points: List[dict],
                 user_agent: str, allow_network: bool) -> dict:
    """Return the cached OSRM response for this request, fetching it once if allowed."""
    path = _cache_path(profile_id, leg, variant)
    url = _request_url(points)
    if path.exists():
        with open(path, encoding="utf-8") as f:
            cached = json.load(f)
        if cached["request"] == url:
            return cached["response"]
        if not allow_network:
            raise FetchError(f"{path.name} is for a different request; rerun with --refresh-routes")
    elif not allow_network:
        raise FetchError(f"{path.name} missing; run: python src/generate_demo.py routes --refresh-routes")
    print(f"  OSRM fetch: {profile_id} {leg} {variant}")
    response = polite_get_json(url, user_agent)
    if response.get("code") != "Ok":
        raise FetchError(f"OSRM returned {response.get('code')}: {response.get('message')}")
    for wp in response.get("waypoints", []):
        wp.pop("hint", None)   # opaque server-side blob, useless offline
    write_json(path, {"request": url, "response": response})
    return response


# ---------------------------------------------------------------------------
# Response -> Route
# ---------------------------------------------------------------------------

def _route_from_osrm(profile_id: str, leg: str, route_id: str, source: str, osrm_route: dict) -> Route:
    coords = [(lat, lon) for lon, lat in osrm_route["geometry"]["coordinates"]]
    dist: List[float] = []
    speed: List[float] = []
    for osrm_leg in osrm_route["legs"]:
        ann = osrm_leg["annotation"]
        dist.extend(ann["distance"])
        speed.extend(ann["speed"])
    if len(dist) != len(coords) - 1:
        raise ValueError(f"{source}: {len(coords)} coords but {len(dist)} annotation segments")
    # Drop zero-length segments (duplicate nodes) so every segment can be driven.
    out_coords, seg_len, seg_free = [coords[0]], [], []
    for i, (d, v) in enumerate(zip(dist, speed)):
        if d < 0.05:
            continue
        out_coords.append(coords[i + 1])
        seg_len.append(float(d))
        seg_free.append(max(8.0, float(v) * 3.6))
    cum = [0.0]
    for d in seg_len:
        cum.append(cum[-1] + d)
    return Route(profile_id, leg, route_id, source, out_coords, seg_len, seg_free, cum)


def point_at(route: Route, s_m: float, start_idx: int = 0) -> Tuple[float, float, int]:
    """(lat, lon, segment index) at distance s_m along the route."""
    s_m = min(max(s_m, 0.0), route.length_m)
    i = start_idx
    while i < len(route.seg_len_m) - 1 and route.cum_m[i + 1] < s_m:
        i += 1
    f = (s_m - route.cum_m[i]) / route.seg_len_m[i]
    (la1, lo1), (la2, lo2) = route.coords[i], route.coords[i + 1]
    return la1 + f * (la2 - la1), lo1 + f * (lo2 - lo1), i


def project_point(route: Route, lat: float, lon: float) -> Tuple[float, float]:
    """Nearest position on the route to (lat, lon): returns (s_m, offset_m)."""
    kx = 111_320.0 * math.cos(math.radians(lat))
    ky = 110_540.0
    best_s, best_d = 0.0, float("inf")
    for i in range(len(route.seg_len_m)):
        (la1, lo1), (la2, lo2) = route.coords[i], route.coords[i + 1]
        ax, ay = (lo1 - lon) * kx, (la1 - lat) * ky
        bx, by = (lo2 - lon) * kx, (la2 - lat) * ky
        dx, dy = bx - ax, by - ay
        den = dx * dx + dy * dy
        t = 0.0 if den == 0 else max(0.0, min(1.0, -(ax * dx + ay * dy) / den))
        d = math.hypot(ax + t * dx, ay + t * dy)
        if d < best_d:
            best_d, best_s = d, route.cum_m[i] + t * route.seg_len_m[i]
    return best_s, best_d


def subsample_route(route: Route, target: int = 100) -> List[Tuple[float, float]]:
    """~target points evenly spaced by distance, for cluster.py's track metric."""
    step = route.length_m / target
    return [point_at(route, i * step)[:2] for i in range(target)]


def route_separation_m(a: Route, b: Route) -> float:
    from cluster import symmetric_track_distance
    return symmetric_track_distance(subsample_route(a), subsample_route(b))


def _attach_hits(route: Route, bottlenecks: List[Dict]) -> None:
    hits = []
    for b in bottlenecks:
        s, off = project_point(route, b["lat"], b["lon"])
        # A junction right at the origin has no upstream road to queue on.
        if off <= b["hit_radius_m"] and s > 300.0:
            hits.append(BottleneckHit(b["id"], b["name"], s, off))
    route.hits = sorted(hits, key=lambda h: h.s_m)


def load_routes(allow_network: bool = False) -> Dict[str, Dict[str, List[Route]]]:
    """
    All routes for all profiles: {profile_id: {leg: [Route A, Route B?]}}.

    Route A is OSRM's primary route. Route B is OSRM's first alternative that
    is distinct enough to cluster separately; if there is none, an optional
    hand-picked public via-point from profiles.yaml (`via:`) builds one.
    """
    cfg = load_profiles()
    ua = cfg["meta"]["user_agent"]
    bottlenecks = load_bottlenecks()
    out: Dict[str, Dict[str, List[Route]]] = {}
    for prof in cfg["profiles"]:
        pid = prof["id"]
        out[pid] = {}
        for leg in LEGS:
            a_pt, b_pt = _endpoints(prof, leg)
            resp = fetch_cached(pid, leg, "direct", [a_pt, b_pt], ua, allow_network)
            routes = [_route_from_osrm(pid, leg, "A", f"{pid}__{leg}__direct#0", resp["routes"][0])]
            for idx, alt in enumerate(resp["routes"][1:], start=1):
                cand = _route_from_osrm(pid, leg, "B", f"{pid}__{leg}__direct#{idx}", alt)
                if route_separation_m(routes[0], cand) >= MIN_ALT_SEPARATION_M:
                    routes.append(cand)
                    break
            via = (prof.get("via") or {}).get(leg)
            if len(routes) < 2 and via:
                vresp = fetch_cached(pid, leg, "via", [a_pt, via, b_pt], ua, allow_network)
                cand = _route_from_osrm(pid, leg, "B", f"{pid}__{leg}__via#0", vresp["routes"][0])
                if route_separation_m(routes[0], cand) >= MIN_ALT_SEPARATION_M:
                    routes.append(cand)
            for r in routes:
                _attach_hits(r, bottlenecks)
            out[pid][leg] = routes
    return out


def routes_report(routes: Dict[str, Dict[str, List[Route]]]) -> str:
    """Human-readable table: distance, free-flow time, bottlenecks passed, alt separation."""
    lines = []
    for pid, legs in routes.items():
        for leg, rs in legs.items():
            for r in rs:
                hits = ", ".join(f"{h.name} @{h.s_m / 1000:.1f}km ({h.offset_m:.0f}m off)" for h in r.hits) or "none"
                sep = f"  sep A-B {route_separation_m(rs[0], r):.0f}m" if r.route_id == "B" else ""
                lines.append(
                    f"{pid:22s} {leg:8s} {r.route_id}  {r.length_m / 1000:5.1f} km  "
                    f"free {r.free_minutes:4.1f} min  [{hits}]{sep}"
                )
            if len(rs) < 2:
                lines.append(f"{pid:22s} {leg:8s} -- no distinct alternative")
    return "\n".join(lines)
