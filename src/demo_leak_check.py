"""
demo_leak_check.py — LOCAL-ONLY check that no personal data reached the demo.

This is the one demo-related script that reads config.yaml. It never writes
anything and prints only PASS/FAIL, counts and file names — never a
coordinate, an anchor name or a matched string.

Hard failures:
  1. a demo commuter endpoint or via-point closer than 2 km to a real anchor
     or waypoint
  2. a synthetic stop, dwell or walk-speed point closer than 1 km to one
     (any GPX point below walking speed, or any logging gap of 20 s or more)
  3. the real mall name, sheet URL / sheet id, Bluelink username or password
     anywhere in the scanned files, including the text inside .xlsx / .docx /
     .pptx files (they are zip archives, so a plain grep cannot see into them)
  4. with --all-tracked: a coordinate inside a real anchor radius in any
     tracked file outside the demo folders (docs, code, reference data)

Reported but allowed: demo route geometry that merely passes through a real
anchor radius on a public road.

Exit codes: 0 = PASS, 1 = FAIL, 2 = SKIPPED (no config.yaml, nothing to compare).

Usage:
    python src/demo_leak_check.py [--include-generated] [--all-tracked] [extra paths...]
"""

import argparse
import html
import io
import re
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import Iterator, List, Tuple

import yaml

from parser import haversine, parse_gpx

REPO_ROOT = Path(__file__).resolve().parent.parent
SCAN_ROOTS = ["data/demo", "demo-site"]
GENERATED = ["data/demo/gpx", "data/demo/work"]
ENDPOINT_MIN_DISTANCE_M = 2000.0
STOP_MIN_DISTANCE_M = 1000.0
STOP_GAP_SECONDS = 20.0        # OsmAnd logs every 3-6 s while moving
WALK_SPEED_KMH = 7.0           # same threshold the real parser uses for walking
MIN_ANCHOR_RADIUS_M = 150.0
NUMBER_RE = re.compile(r"-?\d{1,3}\.\d{3,}")
# Bengaluru bounding box: only number pairs that look like local coordinates are tested.
LAT_RANGE, LON_RANGE = (12.5, 13.5), (77.0, 78.2)
OFFICE_ZIP_SUFFIXES = (".xlsx", ".xlsm", ".docx", ".pptx")
GENERIC_PLACE_WORDS = {"mall", "malls", "centre", "center", "plaza", "market", "complex", "square",
                       "shopping", "arcade", "galleria", "phase", "block", "layout", "nagar", "road",
                       "street", "cross", "main", "city", "town", "tower", "towers", "park"}
TAG_RE = re.compile(r"<[^>]+>")


def _real_points(cfg: dict) -> List[Tuple[float, float, float]]:
    pts = []
    for a in (cfg.get("anchors") or {}).values():
        pts.append((float(a["lat"]), float(a["lon"]), max(float(a.get("radius_m", 0)), MIN_ANCHOR_RADIUS_M)))
    for w in (cfg.get("waypoints") or {}).values():
        pts.append((float(w["lat"]), float(w["lon"]), max(float(w.get("radius_m", 200)), MIN_ANCHOR_RADIUS_M)))
    return pts


def _sensitive_strings(cfg: dict) -> List[str]:
    out = []
    mall = ((cfg.get("anchors") or {}).get("mall") or {}).get("name")
    if mall and len(str(mall)) >= 4:
        out.append(str(mall))
        # Also each distinctive word on its own: a doc that shortens the name
        # (brand only, or brand + "Mall") must still be caught.
        out.extend(w for w in re.findall(r"[A-Za-z]+", str(mall))
                   if len(w) >= 5 and w.lower() not in GENERIC_PLACE_WORDS)
    url = str(cfg.get("sheet_csv_url") or "")
    if url.startswith("http"):
        out.append(url)
        m = re.search(r"/d/(?:e/)?([A-Za-z0-9_-]{20,})", url)
        if m:
            out.append(m.group(1))
    bl = cfg.get("bluelink") or {}
    for key in ("username", "password"):
        if bl.get(key) and len(str(bl[key])) >= 6:
            out.append(str(bl[key]))
    return [s.lower() for s in out]


def _files_to_scan(include_generated: bool, extra: List[str], all_tracked: bool = False) -> List[Path]:
    roots = [] if all_tracked else SCAN_ROOTS + extra
    res = subprocess.run(
        ["git", "ls-files", "-co", "--exclude-standard", "--"] + roots,
        cwd=REPO_ROOT, capture_output=True, text=True, check=True,
    )
    files = {REPO_ROOT / line for line in res.stdout.splitlines() if line}
    if include_generated:
        for root in GENERATED:
            files.update(p for p in (REPO_ROOT / root).rglob("*") if p.is_file())
    return sorted(files)


def office_zip_texts(raw: bytes) -> List[str]:
    """Text of every XML part inside an Office Open XML file (.xlsx/.docx/.pptx).

    Each part is returned twice: as XML with entities decoded, and with the
    tags stripped out and the text joined, so a name that Word or Excel split
    across several formatting runs still matches.
    """
    out = []
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        for name in z.namelist():
            if not name.endswith((".xml", ".rels")):
                continue
            xml = z.read(name).decode("utf-8", errors="replace")
            out.append(html.unescape(xml))
            out.append(html.unescape(TAG_RE.sub("", xml)))
    return out


def demo_points(demo: dict) -> Iterator[Tuple[str, float, float]]:
    """Every deliberately chosen demo coordinate: endpoints and via-points."""
    for prof in demo.get("profiles", []):
        for key in ("home", "office"):
            yield f"{prof['id']} {key}", float(prof[key]["lat"]), float(prof[key]["lon"])
        via = prof.get("via") or {}
        items = via.items() if isinstance(via, dict) else enumerate(via)
        for leg, v in items:
            for i, p in enumerate(v if isinstance(v, list) else [v]):
                yield f"{prof['id']} via {leg}" + (f" {i}" if i else ""), float(p["lat"]), float(p["lon"])


def _coords_in(text: str) -> List[Tuple[float, float]]:
    nums = [float(m) for m in NUMBER_RE.findall(text)]
    out = []
    for a, b in zip(nums, nums[1:]):
        if LAT_RANGE[0] <= a <= LAT_RANGE[1] and LON_RANGE[0] <= b <= LON_RANGE[1]:
            out.append((a, b))
        elif LAT_RANGE[0] <= b <= LAT_RANGE[1] and LON_RANGE[0] <= a <= LON_RANGE[1]:
            out.append((b, a))
    return out


def _near_any(lat: float, lon: float, real: List[Tuple[float, float, float]], radius=None) -> bool:
    for rlat, rlon, rrad in real:
        r = radius if radius is not None else rrad
        # cheap reject before haversine (0.02 deg is > 2 km)
        if abs(lat - rlat) > 0.02 or abs(lon - rlon) > 0.02:
            continue
        if haversine(lat, lon, rlat, rlon) <= r:
            return True
    return False


def _stop_like_points(path: Path) -> List[Tuple[float, float]]:
    """Locations in a GPX file where the track is stopped or at walking speed."""
    pts = parse_gpx(str(path))
    out = []
    for i, p in enumerate(pts):
        gap = (p.time - pts[i - 1].time).total_seconds() if i else 0.0
        slow = p.speed_kmh is not None and p.speed_kmh < WALK_SPEED_KMH
        if slow or gap >= STOP_GAP_SECONDS:
            out.append((p.lat, p.lon))
            if gap >= STOP_GAP_SECONDS:
                out.append((pts[i - 1].lat, pts[i - 1].lon))
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Local-only leak check for the synthetic demo.")
    ap.add_argument("--include-generated", action="store_true",
                    help="also scan gitignored data/demo/gpx and data/demo/work")
    ap.add_argument("--all-tracked", action="store_true",
                    help="scan every git-tracked file in the repo, not just the demo folders")
    ap.add_argument("--name-endpoints", action="store_true",
                    help="also name which DEMO endpoints/via-points fail the distance rule (never which real anchor)")
    ap.add_argument("extra", nargs="*", help="extra repo-relative paths to scan")
    args = ap.parse_args(argv)

    config_path = REPO_ROOT / "config.yaml"
    if not config_path.exists():
        print("LEAK CHECK: SKIPPED - no config.yaml on this machine, nothing to compare against.")
        return 2
    with open(config_path, encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    real = _real_points(cfg)
    strings = _sensitive_strings(cfg)
    if not real:
        print("LEAK CHECK: SKIPPED - config.yaml has no anchors.")
        return 2

    files = _files_to_scan(args.include_generated, args.extra, args.all_tracked)
    demo_roots = tuple(REPO_ROOT / r for r in SCAN_ROOTS)
    passby, string_hits, stop_hits, outside_hits = {}, {}, {}, {}
    coords_checked = binary = office_docs = gpx_files = stop_points = 0
    for path in files:
        raw = path.read_bytes()
        if path.suffix.lower() in OFFICE_ZIP_SUFFIXES:
            office_docs += 1
            try:
                texts = office_zip_texts(raw)
            except zipfile.BadZipFile:
                texts = [raw.decode("latin-1")]
        else:
            try:
                texts = [raw.decode("utf-8")]
            except UnicodeDecodeError:
                binary += 1
                if any(s in raw.decode("latin-1").lower() for s in strings):
                    string_hits[path] = 1
                continue
        n = sum(1 for t in texts for s in strings if s in t.lower())
        if n:
            string_hits[path] = n
        coords = [c for t in texts for c in _coords_in(t)]
        coords_checked += len(coords)
        n = sum(1 for lat, lon in coords if _near_any(lat, lon, real))
        if n:
            if any(path.is_relative_to(r) for r in demo_roots):
                passby[path] = n
            else:
                outside_hits[path] = n
        if path.suffix == ".gpx":
            gpx_files += 1
            stops = _stop_like_points(path)
            stop_points += len(stops)
            n = sum(1 for lat, lon in stops if _near_any(lat, lon, real, STOP_MIN_DISTANCE_M))
            if n:
                stop_hits[path] = n

    endpoint_hits = 0
    endpoint_names = []
    profiles_path = REPO_ROOT / "data" / "demo" / "profiles.yaml"
    if profiles_path.exists():
        with open(profiles_path, encoding="utf-8") as f:
            demo = yaml.safe_load(f)
        points = list(demo_points(demo))
        for name, lat, lon in points:
            if _near_any(lat, lon, real, ENDPOINT_MIN_DISTANCE_M):
                endpoint_hits += 1
                endpoint_names.append(name)
    else:
        points = []

    print(f"  files scanned: {len(files)} ({office_docs} Office docs unzipped; {binary} other binary, "
          f"strings only; {gpx_files} GPX){' - all tracked files' if args.all_tracked else ''}")
    print(f"  coordinates checked: {coords_checked}")
    print(f"  stop / walk-speed points checked: {stop_points}")
    print(f"  sensitive strings searched: {len(strings)}")
    print(f"  [hard] demo endpoints / via-points ({len(points)}) within {ENDPOINT_MIN_DISTANCE_M:.0f} m "
          f"of a real anchor/waypoint: {endpoint_hits}")
    print(f"  [hard] stop / walk-speed points within {STOP_MIN_DISTANCE_M:.0f} m of one: {sum(stop_hits.values())}")
    print(f"  [hard] sensitive string matches: {sum(string_hits.values())}")
    if args.all_tracked:
        print(f"  [hard] coordinates inside a real anchor radius outside the demo folders: "
              f"{sum(outside_hits.values())}")
    print(f"  [info] demo route coordinates passing through a real anchor radius (allowed): "
          f"{sum(passby.values())} in {len(passby)} file(s)")
    if args.name_endpoints:
        for name in endpoint_names:
            print(f"    failing demo point: {name}")
    for path in sorted({**stop_hits, **string_hits, **outside_hits}):
        print(f"    failing file: {path.relative_to(REPO_ROOT)}")
    failed = bool(stop_hits or string_hits or endpoint_hits or outside_hits)
    print("LEAK CHECK: " + ("FAIL" if failed else "PASS"))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
