"""
Tests for the synthetic demo generator (Phase 4).

Run from the repo root:
    python -m unittest discover -s tests -v

They need no network and never touch config.yaml, data/gpx/ or outputs/.
"""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "src"))

from demo_common import PrivacyGuardError, install_privacy_guard, is_forbidden, load_profiles  # noqa: E402

install_privacy_guard()

from demo_gpx import build_schedule, cell_counts, generate_profile  # noqa: E402
from demo_routes import load_routes  # noqa: E402
from parser import parse_gpx  # noqa: E402

# Modules of the real pipeline. Phase 4 must not change a line of them.
REAL_PIPELINE_FILES = [
    "src/parser.py", "src/main.py", "src/cluster.py", "src/analysis.py",
    "src/weather.py", "src/bluelink.py", "src/detectors.py",
]
REAL_PIPELINE_BASE = "6dfff12"   # last commit before Phase 4 started


class PrivacyGuard(unittest.TestCase):
    def test_forbidden_paths(self):
        self.assertTrue(is_forbidden(REPO / "config.yaml"))
        self.assertTrue(is_forbidden(REPO / "data" / "gpx" / "x.gpx"))
        self.assertTrue(is_forbidden(str(REPO / "outputs" / "master_trips.csv")))
        self.assertFalse(is_forbidden(REPO / "config.example.yaml"))
        self.assertFalse(is_forbidden(REPO / "data" / "demo" / "gpx" / "x.gpx"))

    def test_open_is_blocked(self):
        for target in ("config.yaml", "outputs/master_trips.csv"):
            with self.assertRaises(PrivacyGuardError):
                open(REPO / target)
        with self.assertRaises(PrivacyGuardError):
            list((REPO / "data" / "gpx").glob("*.gpx"))

    def test_demo_code_never_names_personal_files(self):
        for path in sorted((REPO / "src").glob("demo_*.py")) + [REPO / "src" / "generate_demo.py"]:
            if path.name in ("demo_leak_check.py", "demo_common.py"):
                continue   # the leak check reads config.yaml on purpose; common defines the guard
            text = path.read_text(encoding="utf-8")
            code = "\n".join(l for l in text.splitlines() if not l.strip().startswith("#"))
            for needle in ('"config.yaml"', "load_config(", "import main", "from main"):
                self.assertNotIn(needle, code, f"{path.name} mentions {needle}")


class RealPipelineUntouched(unittest.TestCase):
    def test_no_diff_in_real_pipeline_modules(self):
        res = subprocess.run(
            ["git", "diff", "--stat", REAL_PIPELINE_BASE, "--"] + REAL_PIPELINE_FILES,
            cwd=REPO, capture_output=True, text=True, check=True,
        )
        self.assertEqual(res.stdout.strip(), "", "a real-pipeline module was modified")


class Schedule(unittest.TestCase):
    def test_every_cell_meets_the_floor(self):
        cfg = load_profiles()
        routes = load_routes()
        for prof in cfg["profiles"]:
            has_alt = {leg: len(rs) > 1 for leg, rs in routes[prof["id"]].items()}
            legs = build_schedule(prof, cfg["simulation"], cfg["meta"]["seed"], has_alt)
            cells = cell_counts(legs)
            self.assertEqual(len(cells), 6, prof["id"])
            self.assertGreaterEqual(min(cells.values()), cfg["simulation"]["min_trips_per_cell"], prof["id"])
            self.assertEqual(len(legs), 2 * cfg["simulation"]["working_days"])

    def test_named_bottlenecks_are_on_a_morning_route(self):
        routes = load_routes()
        on_morning = {h.id for legs in routes.values() for r in legs["outbound"] for h in r.hits}
        self.assertEqual(on_morning, {"silk-board", "iblur", "marathahalli-bridge", "hebbal-flyover"})


class Generation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.a = generate_profile("hebbal-rajajinagar", out_root=cls.tmp.name + "/a", limit_days=6)
        cls.b = generate_profile("hebbal-rajajinagar", out_root=cls.tmp.name + "/b", limit_days=6)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_same_seed_gives_identical_bytes(self):
        self.assertEqual(self.a["sha256"], self.b["sha256"])
        for row in self.a["rows"]:
            fa = Path(self.tmp.name, "a", "hebbal-rajajinagar", row["filename"]).read_bytes()
            fb = Path(self.tmp.name, "b", "hebbal-rajajinagar", row["filename"]).read_bytes()
            self.assertEqual(fa, fb, row["filename"])

    def test_no_stops_no_walking_speed(self):
        for row in self.a["rows"]:
            pts = parse_gpx(str(Path(self.tmp.name, "a", "hebbal-rajajinagar", row["filename"])))
            self.assertGreater(len(pts), 50)
            gaps = [(q.time - p.time).total_seconds() for p, q in zip(pts, pts[1:])]
            self.assertLess(max(gaps), 20.0, row["filename"])
            self.assertGreater(min(p.speed_kmh for p in pts), 7.0, row["filename"])

    def test_every_file_is_labelled_synthetic(self):
        row = self.a["rows"][0]
        text = Path(self.tmp.name, "a", "hebbal-rajajinagar", row["filename"]).read_text(encoding="utf-8")
        self.assertIn("SYNTHETIC", text)


if __name__ == "__main__":
    unittest.main()
