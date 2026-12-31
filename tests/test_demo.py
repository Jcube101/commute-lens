"""
Tests for the synthetic demo generator (Phase 4).

Run from the repo root:
    python -m unittest discover -s tests -v

They need no network and never touch config.yaml, data/gpx/ or outputs/.
"""

import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "src"))

from demo_common import PrivacyGuardError, install_privacy_guard, is_forbidden, load_profiles  # noqa: E402

install_privacy_guard()

from demo_export import percentile  # noqa: E402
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


class LeakCheckHelpers(unittest.TestCase):
    def test_office_files_are_unzipped_and_split_runs_joined(self):
        import io
        import zipfile
        from demo_leak_check import office_zip_texts
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:   # a name split across two Word runs, with an entity
            z.writestr("word/document.xml",
                       "<w:p><w:r><w:t>Park at Example</w:t></w:r><w:r><w:t xml:space='preserve'> Plaza &amp; Co</w:t></w:r></w:p>")
            z.writestr("media/image1.png", b"\x89PNG")
        texts = [t.lower() for t in office_zip_texts(buf.getvalue())]
        self.assertTrue(any("example plaza & co" in t for t in texts))

    def test_via_points_are_checked_like_endpoints(self):
        from demo_leak_check import demo_points
        cfg = load_profiles()
        names = [name for name, _, _ in demo_points(cfg)]
        vias = sum(len(p.get("via") or {}) for p in cfg["profiles"])
        self.assertEqual(len(names), 2 * len(cfg["profiles"]) + vias)
        self.assertTrue(any(" via " in n for n in names))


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


WEB = REPO / "data" / "demo" / "web"
WORK = REPO / "data" / "demo" / "work"


class WebExport(unittest.TestCase):
    """Checks on the committed web JSON (data/demo/web/)."""

    @classmethod
    def setUpClass(cls):
        cls.index = json.loads((WEB / "index.json").read_text(encoding="utf-8"))
        cls.profiles = [json.loads((WEB / f"{p['id']}.json").read_text(encoding="utf-8"))
                        for p in cls.index["profiles"]]

    def test_everything_is_labelled_synthetic(self):
        self.assertTrue(self.index["synthetic"])
        for d in self.profiles:
            self.assertTrue(d["synthetic"])
            self.assertIn("SYNTHETIC", d["notice"])

    def test_injected_bottlenecks_are_recovered_from_the_tracks(self):
        """Every bottleneck the speed model put on a route is found again from GPX timing."""
        pairs = 0
        for d in self.profiles:
            for route in d["routes"]:
                hotspots = d["cells"]["all|all"]["routes"][route["id"]]["hotspots"]
                found = {h["name"] for h in hotspots if h["named"]}
                for name in route["injected"]:
                    pairs += 1
                    self.assertIn(name, found, f"{d['id']} route {route['id']}: {name} not recovered")
                if route["injected"]:
                    self.assertTrue(hotspots[0]["named"],
                                    f"{d['id']} route {route['id']}: worst hotspot is not a named junction")
        self.assertGreaterEqual(pairs, 8)

    def test_every_cell_has_enough_trips(self):
        for d in self.profiles:
            for w in self.index["windows"]:
                for x in self.index["weather"]:
                    cell = d["cells"][f"{w['id']}|{x['id']}"]
                    self.assertGreaterEqual(cell["n"], 15, f"{d['id']} {w['id']} {x['id']}")
                    self.assertLessEqual(cell["p10"], cell["p50"])
                    self.assertLessEqual(cell["p50"], cell["p90"])

    def test_listed_mornings_agree_with_the_figures(self):
        for d in self.profiles:
            for key, cell in d["cells"].items():
                where = f"{d['id']} {key}"
                mins = [m[0] for m in cell["mornings"]]
                self.assertEqual(mins, sorted(mins), where)
                self.assertEqual(len(mins), cell["n"], where)
                for q, name in ((0.1, "p10"), (0.5, "p50"), (0.9, "p90")):
                    self.assertAlmostEqual(percentile(mins, q), cell[name], delta=0.06, msg=f"{where} {name}")
                for rid, rc in cell["routes"].items():
                    self.assertEqual(sum(1 for m in cell["mornings"] if m[1] == rid), rc["n"], where)

    def test_junction_figures(self):
        """Run-up figures exist for every injected junction, and queues take more time than road."""
        for d in self.profiles:
            for route in d["routes"]:
                where = f"{d['id']} route {route['id']}"
                names = [j["name"] for j in route["junctions"]]
                self.assertEqual(sorted(names), sorted(route["injected"]), where)
                if not names:
                    self.assertIsNone(route["queue"], where)
                else:
                    q = route["queue"]
                    self.assertEqual(q["junctions"], len(names), where)
                    self.assertEqual(q["n"], route["n"], where)
                    self.assertTrue(0 < q["road_share"] < q["trip_share"] < 1, f"{where}: {q}")
                self.assertTrue(0 <= route["rain_slower_share"] <= 1, where)
                for key, cell in d["cells"].items():
                    rc = cell["routes"].get(route["id"])
                    if not rc or not names:
                        continue
                    self.assertEqual(len(rc["junctions"]), len(names), f"{where} {key}")
                    for j in rc["junctions"]:
                        self.assertLessEqual(j["p50"], j["p90"], f"{where} {key}")

    def test_rain_is_slower_and_less_reliable(self):
        for d in self.profiles:
            for w in self.index["windows"]:
                clear, rain = d["cells"][f"{w['id']}|clear"], d["cells"][f"{w['id']}|rain"]
                self.assertGreater(rain["p50"], clear["p50"], f"{d['id']} {w['id']}")
                self.assertGreater(rain["p90"], clear["p90"], f"{d['id']} {w['id']}")


class DemoSite(unittest.TestCase):
    SITE = REPO / "demo-site"

    def test_page_says_it_is_synthetic(self):
        html = (self.SITE / "index.html").read_text(encoding="utf-8")
        self.assertGreaterEqual(html.lower().count("synthetic"), 4)
        self.assertIn("not real trips", html)

    def test_no_third_party_scripts(self):
        import re
        html = (self.SITE / "index.html").read_text(encoding="utf-8")
        for src in re.findall(r'<(?:script|link)[^>]+(?:src|href)="([^"]+)"', html):
            self.assertFalse(src.startswith("http"), f"external asset {src}")

    def test_app_refuses_unlabelled_data(self):
        js = (self.SITE / "app.js").read_text(encoding="utf-8")
        self.assertIn("not marked synthetic", js)

    def test_fonts_are_self_hosted_with_their_licences(self):
        fonts = self.SITE / "vendor" / "fonts"
        css = (self.SITE / "style.css").read_text(encoding="utf-8")
        used = re.findall(r"url\(([^)]+)\)", css)
        self.assertTrue(used)
        for ref in used:
            self.assertTrue((self.SITE / ref).is_file(), ref)
            family = Path(ref).name.split("-latin-")[0].replace("-", "").lower()
            licences = [p for p in fonts.glob("OFL-*.txt") if p.stem[4:].lower() == family]
            self.assertEqual(len(licences), 1, f"no licence file for {ref}")
            self.assertIn("SIL Open Font License", licences[0].read_text(encoding="utf-8"))

    def test_orange_is_only_the_bad_day_colour(self):
        for name in ("index.html", "app.js", "copy.js"):
            self.assertNotIn("e85d04", (self.SITE / name).read_text(encoding="utf-8").lower(), name)
        css = (self.SITE / "style.css").read_text(encoding="utf-8").lower()
        self.assertEqual(css.count("#e85d04"), 1)
        self.assertIn("--bad: #e85d04", css)

    def test_every_css_variable_used_is_defined(self):
        # An unknown variable silently drops the whole declaration it sits in.
        css = (REPO / "demo-site" / "style.css").read_text(encoding="utf-8")
        used = set(re.findall(r"var\((--[a-z0-9-]+)", css))
        defined = set(re.findall(r"(--[a-z0-9-]+)\s*:", css))
        self.assertEqual(used - defined, set())

    def test_narrow_screens_still_credit_the_map(self):
        html = (REPO / "demo-site" / "index.html").read_text(encoding="utf-8")
        credit = re.search(r'<p class="credit">(.*?)</p>', html).group(1)
        for link in ("openfreemap.org", "openmaptiles.org", "openstreetmap.org/copyright"):
            self.assertIn(link, credit)

    def test_map_and_legend_use_the_same_speed_colours(self):
        css = (self.SITE / "style.css").read_text(encoding="utf-8")
        js = (self.SITE / "app.js").read_text(encoding="utf-8")
        legend = [re.search(rf"--s{i}: (#[0-9a-f]{{6}})", css).group(1) for i in range(1, 5)]
        drawn = re.findall(r"#[0-9a-f]{6}", re.search(r"var SPEED = \[([^\]]+)\]", js).group(1))
        self.assertEqual(drawn, legend)


@unittest.skipUnless(shutil.which("node"), "node is needed to run demo-site/copy.js")
class SiteCopy(unittest.TestCase):
    """The sentences the page states, written by the site's own copy.js from the committed data."""

    SCRIPT = r"""
const C = require(process.argv[1]), fs = require("fs"), dir = process.argv[2];
const read = f => JSON.parse(fs.readFileSync(dir + "/" + f));
const out = { names: C.ROUTE_NAMES, profiles: {} };
for (const p of read("index.json").profiles) {
  const d = read(p.id + ".json");
  out.profiles[p.id] = { headline: C.headline(d).replace(/<[^>]+>/g, ""), heavy: C.heavyNote(d),
                         evidence: C.evidence(d),
                         routes: d.routes.map(r => r.id), queues: d.routes.map(r => C.queueSentence(d, r)) };
}
// Made-up figures for the cases the committed data does not happen to contain.
const made = (early, late) => {
  const cell = ([p50, p90, n]) => ({ p50, p90, n, mornings: [] });
  const d = { cells: { "before8|rain": cell(early), "8to9|rain": cell(late),
                       "before8|clear": cell(early), "8to9|clear": cell(late) } };
  return { headline: C.headline(d).replace(/<[^>]+>/g, ""), evidence: C.evidence(d) };
};
out.made = { reverse: made([50, 60, 16], [47, 70, 15]), tie: made([50, 60, 16], [51, 60, 16]),
             worse: made([50, 60, 16], [47, 56, 16]), level: made([50, 60, 16], [50, 60, 16]) };
console.log(JSON.stringify(out));
"""

    @classmethod
    def setUpClass(cls):
        res = subprocess.run(["node", "-e", cls.SCRIPT, str(REPO / "demo-site" / "copy.js"), str(WEB)],
                             capture_output=True, text=True, check=True)
        cls.out = json.loads(res.stdout)

    def test_every_route_has_a_site_name(self):
        for pid, prof in self.out["profiles"].items():
            self.assertEqual(sorted(self.out["names"][pid]), sorted(prof["routes"]), pid)

    LEAD = "In rain, leaving before 8 instead of 8–9 "

    def test_each_commuter_has_its_own_headline(self):
        tails = {
            "whitefield-jpnagar": "saves 17 minutes on a typical morning but is 4 minutes worse on a bad day",
            "marathahalli-hsr": "saves 6 minutes on a typical morning and 4 on a bad day",
            "hebbal-rajajinagar": "saves 5 minutes on a typical morning and 6 on a bad day",
            "ecity-jayanagar": "saves 14 minutes on a typical morning and 17 on a bad day",
        }
        for pid, tail in tails.items():
            self.assertEqual(self.out["profiles"][pid]["headline"],
                             self.LEAD + tail + " (16 mornings each).", pid)
        # Whitefield's split rests on the heavy-rain mornings, and the page has to say so.
        self.assertIn("would save 13 on a typical morning and 14 on a bad one",
                      self.out["profiles"]["whitefield-jpnagar"]["heavy"])

    def test_headline_wording_whichever_way_the_figures_point(self):
        made = self.out["made"]
        self.assertEqual(made["reverse"]["headline"], self.LEAD + "is 3 minutes worse on a typical morning "
                         "but saves 10 minutes on a bad day (16 and 15 mornings).")
        self.assertEqual(made["tie"]["headline"], self.LEAD + "saves 1 minute on a typical morning "
                         "but makes no difference on a bad day (16 mornings each).")
        self.assertEqual(made["worse"]["headline"], self.LEAD + "is 3 minutes worse on a typical morning "
                         "and 4 on a bad day (16 mornings each).")
        self.assertEqual(made["level"]["headline"], self.LEAD + "makes no difference on a typical morning "
                         "or a bad day (16 mornings each).")

    def test_a_difference_is_never_called_nothing(self):
        sentences = [p[k] or "" for p in self.out["profiles"].values() for k in ("headline", "evidence", "heavy")]
        sentences += [m[k] for m in self.out["made"].values() for k in ("headline", "evidence")]
        for text in sentences:
            self.assertNotIn("nothing", text)

    def test_junction_sentence(self):
        profiles = self.out["profiles"]
        self.assertEqual(profiles["whitefield-jpnagar"]["queues"][0],
                         "Three queues cover 14% of the road and take over a quarter of the trip; "
                         "rain slows everything.")
        self.assertIn("passes no named junction", profiles["hebbal-rajajinagar"]["queues"][0])
        self.assertIn("rain slows almost everything", profiles["hebbal-rajajinagar"]["queues"][1])


@unittest.skipUnless((WORK / "pipeline_summary.json").exists(), "run generate_demo.py pipeline first")
class RealParserOnSyntheticTrips(unittest.TestCase):
    def test_every_trip_classified_cleanly(self):
        import json
        for r in json.loads((WORK / "pipeline_summary.json").read_text(encoding="utf-8")):
            self.assertEqual(r["trips"], 240, r["profile"])
            self.assertEqual(r["discarded"], 0, r["profile"])
            self.assertEqual(r["flagged"], 0, r["profile"])
            self.assertEqual(r["directions"], {"Home to Office": 120, "Office to Home": 120}, r["profile"])

    def test_clusters_match_the_routes_driven(self):
        import csv
        for pid in ("whitefield-jpnagar", "marathahalli-hsr", "hebbal-rajajinagar", "ecity-jayanagar"):
            with open(WORK / pid / "manifest.csv", newline="") as f:
                driven = {r["filename"]: (r["leg"], r["route_id"]) for r in csv.DictReader(f)}
            with open(WORK / pid / "master_trips.csv", newline="") as f:
                rows = list(csv.DictReader(f))
            seen = {}
            for r in rows:
                seen.setdefault(driven[r["filename"]], set()).add(r["route_cluster"])
            for key, labels in seen.items():
                self.assertEqual(len(labels), 1, f"{pid} {key} split across clusters {labels}")
            for leg in ("outbound", "return"):
                labels = [next(iter(v)) for k, v in seen.items() if k[0] == leg]
                self.assertEqual(len(labels), len(set(labels)), f"{pid} {leg}: two routes share a cluster")


if __name__ == "__main__":
    unittest.main()
