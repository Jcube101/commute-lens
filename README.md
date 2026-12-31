# commute-lens

![Python](https://img.shields.io/badge/python-3.10%2B-e85d04)
![Data](https://img.shields.io/badge/your%20data-stays%20local-e85d04)
![Demo](https://img.shields.io/badge/demo-100%25%20synthetic-e85d04)
![Tests](https://img.shields.io/badge/demo%20tests-32%20passing-e85d04)
![License](https://img.shields.io/badge/license-MIT-lightgrey)

> Bengaluru traffic is unpredictable. I built a system to find patterns in it anyway.

![Synthetic demo of a fictional Whitefield to JP Nagar commute in rain: a headline saying that leaving before 8 saves 17 minutes on a typical morning but is 4 minutes worse on a bad day, beside a map of median speeds and one dot for every morning](docs/demo-hero.png)

*The demo above is synthetic: four fictional commuters, a hand-set traffic model, real road geometry. No real trips are shown anywhere in this repo. [How the demo works](#demo--four-fictional-commuters).*

commute-lens ingests GPS tracks from OsmAnd, enriches them with weather and fuel data, and surfaces patterns in a daily Bengaluru commute — departure time windows that beat traffic, routes that consistently underperform, stops that inflate your trip timer without you noticing.

It is designed around a real commute with unusual geometry: three anchor points (home, office, a nearby mall used as a parking proxy), two valid parking scenarios, mid-trip stops that appear as timestamp gaps rather than slow-speed sequences, and OsmAnd's displacement-based recording that stops logging entirely when the car is stationary.

---

## Why this exists

Google Maps (and every other live-routing app) answers one question well: **"how do I get there right now?"** It has no memory. Close the app after today's drive and every signal it just showed you — how long the Silk Board crawl actually cost you, whether last Tuesday's rain made things worse, whether leaving 15 minutes earlier is worth it on your specific route — is gone. There's no accumulation, no trend, no "compared to what."

commute-lens exists to answer a different question: **"given everything I know about this commute, what should I actually do?"** That requires data that survives past a single trip:

- **Distributional insight, not a single ETA.** Maps gives you one number for right now. This gives you the full spread of durations for a departure window, so you can see reliability (tight vs. wildly variable) instead of a single point estimate that might be the best or worst day you've ever had.
- **Attribution, not just outcome.** When a trip runs long, this pipeline can tell you *why* — a genuine traffic slowdown, an unplanned stop, a walk from parking that ate 10 minutes, or rain that historically adds X minutes on this route. Maps just shows you were late.
- **Personal geometry Maps doesn't model.** This commute has a parking quirk (a mall used as an overflow lot when office parking is full) and a mid-trip redirect scenario that no general-purpose routing app has any concept of. The classifier here is built around *this* commute's real shape, not a generic origin-destination pair.
- **A record that compounds.** Every GPX file adds to a personal dataset that gets more useful over time — 10 trips give you a heatmap, 40 give you patterns, 200 give you a predictive departure-time model. Google Maps can't build you a model of your own commute because it doesn't keep your history in a form you can analyze.
- **Fuel cost and mileage tracking**, tied to petrol price history and actual trip computer readings — something no routing app touches at all.

In short: Maps optimizes a single trip in the moment. This optimizes the *pattern* of a repeated commute over months, using only data you own.

---

## What it produces

| Output | Description |
|---|---|
| `master_trips.csv` | One row per trip — GPS-derived fields plus weather, mileage, fuel cost, stop locations, sheet notes |
| `heatmap.html` | Speed-coloured road segments, green to red, built from all classified trips |
| `dashboard.html` | Departure time buckets, route comparison, weekly trends, fuel cost breakdown |

---

## Quick start

```bash
git clone https://github.com/Jcube101/commute-lens.git
cd commute-lens

# Create and enter a virtual environment
python -m venv .venv

# Windows (PowerShell)
.venv\Scripts\Activate.ps1
# Windows (Git Bash)
source .venv/Scripts/activate
# macOS / Linux
source .venv/bin/activate

pip install -r requirements.txt

cp config.example.yaml config.yaml
# edit config.yaml with your anchor coordinates, vehicle, and sheet URL

python src/main.py
```

Once you're done for the session, run `deactivate` to leave the virtual environment.

This gets the pipeline running against your own commute data. For the full walkthrough — OsmAnd recording settings, anchor coordinate setup, sidecar sheet structure, and troubleshooting — see [CONTRIBUTING.md](CONTRIBUTING.md).

---

## How it works

```
OsmAnd GPX files
      |
      v
  parser.py          — classify trips, detect stops & walks, extract GPS metrics
      |
      v
  bluelink.py        — Hyundai Bluelink daily trip aggregates (optional)
      |
      v
  weather.py         — Open-Meteo weather at departure hour, cached locally
      |
      v
  Google Sheet CSV   — mileage, day type, notes (fetched live)
      |
      v
  petrol_prices.csv  — fuel price by date range
      |
      v
  master_trips.csv   — enriched, one row per trip
      |
      v
  cluster.py         — DBSCAN route clustering, labels via Nominatim
      |
      v
  analysis.py        — speed heatmap (Folium) + dashboard (Plotly)
```

---

## Trip classification

The parser classifies each GPX file (or merged group) against three anchor coordinates defined in `config.yaml`:

| Pattern | Classification |
|---|---|
| HOME → OFFICE | Valid outbound, parking = Office |
| HOME → MALL | Valid outbound, parking = Mall |
| HOME → OFFICE (mid-route) → MALL | Scenario C — sent to mall after arriving at office |
| OFFICE/MALL → HOME | Valid return |
| End at anchor, start elsewhere | Partial trip — kept for heatmap, flagged `partial=True` |
| No anchor match | Discarded silently |

Consecutive GPX files with a gap under 30 minutes are merged before classification, handling OsmAnd auto-splits at petrol bunks.

### Walk detection

When a trip's recorded endpoint is near OFFICE or HOME and the final segment shows sustained walking speed (< 7 km/h for > 3 minutes over < 1 km), the parser truncates the trip at the last point where vehicle speed exceeded 7 km/h. This handles the common case of parking at the mall and walking to the office with OsmAnd still recording. The truncated endpoint is used for all classification, distance, and duration calculations. The 1 km distance cap filters out slow traffic crawl that would otherwise trigger false positives.

When the walk origin falls within range of both MALL and OFFICE (which are only ~218m apart), and the distances are within 55m of each other, MALL is preferred — reflecting the real-world parking prior (mall parking is 4x more frequent than office parking).

### Mid-trip stop detection

OsmAnd uses displacement-based recording: when the car is stationary, the GPS simply stops logging. A stop appears as a time gap between two points at nearly the same coordinates — not as a sequence of slow-speed readings.

A gap is flagged as a stop when all four conditions hold:

- Gap > 20 minutes
- Spatial displacement < 150 m
- Speed at entry < 15 km/h
- Midpoint is not within any anchor radius

On real trips this strips a long mid-trip stop out of the raw duration, so the adjusted figure is driving time only.

### Stop location enrichment

Detected stops are matched against named waypoints defined in `config.yaml`. If a stop falls within a waypoint's radius, the `stop_location` field is populated with the waypoint name (e.g. "Shooting Range"). Waypoints also detect dwell time for suspected unreported stops — trips where the user forgot to pause recording. Waypoints enrich stop analysis without affecting trip classification.

---

## Demo — four fictional commuters

The real pipeline runs on private data, so the public demo is **entirely synthetic**: four fictional commuters, driven by a hand-set traffic model along real Bengaluru road geometry, then processed by the same parser and clustering code that handle real trips.

| Commuter | Morning routes | Named bottlenecks on the way |
|---|---|---|
| Whitefield → JP Nagar | Outer Ring Road; Varthur – Sarjapur Road | Marathahalli bridge, Iblur, Silk Board |
| Marathahalli → HSR Layout | Outer Ring Road | Marathahalli bridge, Iblur |
| Hebbal → Rajajinagar | Outer Ring Road; Bellary Road | Hebbal flyover |
| Electronic City → Jayanagar | Hosur Road; Bannerghatta Road | Silk Board |

The demo site is about one thing: departure time and weather move the typical morning and the bad one, and not always together. Pick a commuter, a departure window (before 8, 8–9, after 9) and clear or rain, and it shows:

- a headline comparing leaving before 8 with leaving 8–9 in rain, for whichever commuter you pick, with the number of mornings
- the typical time (P50), the bad day (P90, 1 morning in 10) and the buffer between them, each with its number of mornings
- every synthetic morning as a dot, with the heavy-rain ones ringed
- a map of median speed for every 250 m of road, with the time through each junction
- the routes side by side, and how much of the trip the junction queues take

For the fictional Whitefield → JP Nagar commuter (times in minutes):

| Leaving | Weather | Typical | Bad day | Mornings |
|---|---|---|---|---|
| Before 8 | Clear | 59 | 66 | 24 |
| 8–9 | Clear | 72 | 79 | 24 |
| Before 8 | Rain | 75 | 107 | 16 |
| 8–9 | Rain | 92 | 103 | 16 |

In clear weather, going early saves 13 minutes on a typical morning and 13 on a bad one. In rain it saves 17 on a typical morning but is 4 minutes worse on a bad day. That split rests on a few heavy-rain mornings (4 of the 16 before 8, 3 of the 16 in 8–9): leave them out and going early saves 13 typical and 14 bad. The site says so under the headline, and every figure carries its count.

A live routing app gives one number for right now. This gives the spread.

### How it is built

1. **Routes** — fetched once from the public OSRM demo server and cached in `data/demo/osrm_cache/`. After that the generator is offline.
2. **Speed model** — time-of-day congestion evaluated at the moment the car reaches each stretch, rain, day-to-day variation, and queues at the named junctions that grow at peak and in rain. Every parameter is hand-set from public knowledge. Nothing is fitted to real trips.
3. **Synthetic GPX** — 960 OsmAnd-format files (120 working days, two legs, four commuters), byte-reproducible from one seed.
4. **The real pipeline** — `parser.py` and `cluster.py` run unchanged on those files. All 960 classify cleanly.
5. **Export** — speeds are measured back from the GPX timestamps, not read from the model. A test checks that every bottleneck the model injected is rediscovered from the tracks.
6. **Site** — `demo-site/` is plain HTML, CSS and JavaScript with no build step. MapLibre and the two fonts (Newsreader and Instrument Sans, SIL Open Font License) are vendored; only the basemap tiles come from outside (OpenFreeMap).

```bash
python src/generate_demo.py all            # regenerate everything (offline, about 7 minutes on a Raspberry Pi 5)
python -m unittest discover -s tests       # 32 tests, no network (the site-copy tests need Node)
python3 scripts/build_demo_site.py         # copy the site to ~/sites/commute-lens-demo
python3 -m http.server 3005 --bind 127.0.0.1 --directory ~/sites/commute-lens-demo
```

Committed: the profiles, bottleneck table, route cache, the site (`demo-site/`), its JSON (`data/demo/web/`, about 140 KB) and two sample GPX files per commuter. The full GPX set (about 100 MB) is regenerated, not committed. See [data/demo/README.md](data/demo/README.md).

Rainy mornings are deliberately over-sampled so every combination has at least 16 trips. That is a sampling choice, not a claim about Bengaluru's weather.

> The project gets more useful the longer it runs. Real data improves the analysis over time — 10 trips give you a heatmap, 40 give you patterns, 200 give you predictions. Rare for a portfolio project.

---

## Data privacy

`config.yaml`, `data/gpx/`, and `outputs/` are all gitignored. Your coordinates, routes, waypoints, and sheet URL never leave your machine.

The demo is kept apart from all of that by construction: the demo code raises an error if it tries to open any of those paths, the site is assembled only from git-tracked files into a directory outside the repo, and a local-only leak check (`src/demo_leak_check.py`) compares everything publishable against the real anchors before it is committed.

---

## Roadmap

- **Phase 1** (complete): GPX parser, incremental processing, stop detection
- **Phase 2** (complete): Weather enrichment, sheet join, petrol price, Bluelink daily aggregates, walk detection, full pipeline
- **Phase 3** (complete): Route clustering (DBSCAN), speed heatmap (Folium + CartoDB Positron), analytics dashboard (Plotly)
- **Infrastructure — Track A** (complete): real pipeline migrated to jobpi (Raspberry Pi), manual SSH trigger, nothing exposed publicly
- **Phase 4 — Track B** (built, not yet hosted): synthetic demo generator, real parser and clustering run on synthetic trips, MapLibre GL JS demo site. Public hosting at `commute.job-joseph.com` is the remaining step
- **Phase 4b** (not started): real travel times for the four demo corridors, polled from a traffic routing API, if the provider's terms allow storing and publishing them
- **Phase 5**: Junction bottleneck ranking, day-of-week variance, seasonal patterns
- **Phase 6**: Predictive departure model, commute cost calculator, city-level traffic intelligence

See [ROADMAP.md](ROADMAP.md) for detail.

---

## Contributing / forking

Want to run this for your own commute? See [CONTRIBUTING.md](CONTRIBUTING.md) — it walks through OsmAnd setup, anchor configuration, sheet structure, and first run.
