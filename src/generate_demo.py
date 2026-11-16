"""
generate_demo.py — SYNTHETIC demo generator for the portfolio site (Phase 4).

Builds four fictional Bengaluru commuters from public road geometry (OSRM),
drives them with a hand-set speed model, runs the resulting GPX through the
real parser and clustering code, and exports compact JSON for the site.

Nothing here reads config.yaml, data/gpx/ or outputs/ — a privacy guard makes
that impossible. The real pipeline (python src/main.py) is not involved.

Usage:
    python src/generate_demo.py routes [--refresh-routes]   # OSRM geometry (cached)
    python src/generate_demo.py gpx                         # synthetic GPX -> data/demo/gpx/
    python src/generate_demo.py pipeline                    # real parser + clustering
    python src/generate_demo.py export                      # web JSON -> data/demo/web/
    python src/generate_demo.py all
"""

import argparse
import sys

from demo_common import FetchError, install_privacy_guard


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Synthetic demo generator (no personal data).")
    ap.add_argument("step", choices=["routes", "gpx", "pipeline", "export", "all"])
    ap.add_argument("--refresh-routes", action="store_true",
                    help="allow network access to fetch missing OSRM routes (1 request/second)")
    ap.add_argument("--jobs", type=int, default=4, help="parallel workers for gpx/pipeline")
    args = ap.parse_args(argv)

    install_privacy_guard()
    steps = ["routes", "gpx", "pipeline", "export"] if args.step == "all" else [args.step]

    try:
        if "routes" in steps:
            from demo_routes import load_routes, routes_report
            print(routes_report(load_routes(allow_network=args.refresh_routes)))
        if "gpx" in steps:
            from demo_gpx import generate_all
            generate_all(jobs=args.jobs)
        if "pipeline" in steps:
            from demo_pipeline import run_all
            run_all(jobs=args.jobs)
        if "export" in steps:
            from demo_export import export_all
            export_all()
    except FetchError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
