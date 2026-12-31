# commute-lens — Roadmap

---

## Phase 1 — Foundation (complete)

**Goal:** Get real commute data into a structured CSV.

- [x] OsmAnd auto-record configured: 7 km/h trigger, 10m displacement, 10min auto-split gap, 3s/5s interval
- [x] GPX data quality confirmed with real files
- [x] OsmAnd speed namespace confirmed and handled in parser
- [x] Anchor coordinates set up in `config.yaml` (gitignored)
- [x] Minimal sidecar sheet built (`Commute_Sidecar.xlsx`) and published to Google Sheets
- [x] Petrol price reference seeded (`data/reference/petrol_prices.csv`)
- [x] GPX transfer method confirmed: OsmAnd share → Google Drive → manual copy to `data/gpx/`
- [x] `parser.py` — GPX reader, trip classifier, merger, haversine, speed extraction, parking detection, partial flag, mid-trip stop detection, incremental processing
- [x] Parser tested against 5 real GPX files — all classifications verified
- [x] Stop detection confirmed: a long mid-trip stop correctly stripped on a real trip

---

## Phase 2 — Enrichment (complete)

**Goal:** Produce a complete `master_trips.csv` with all fields populated.

- [x] `weather.py` — Open-Meteo forecast + archive APIs, fetches weather condition (Clear/Cloudy/Rain/Heavy Rain), temperature, precipitation. Uses OFFICE coordinates. Cached in `outputs/weather_cache.json`
- [x] `bluelink.py` — Bluelink daily aggregate fetcher. Runs on every pipeline execution, fetches last 4 months of daily stats (distance, drive/idle time, avg/max speed, trip count), upserts to `outputs/bluelink_daily.csv`. Silent on failure — pipeline continues gracefully
- [x] `main.py` — single entry point: runs parser incrementally, fetches Bluelink daily aggregates, fetches sheet CSV live, looks up petrol price, enriches all rows with weather and derived fields, writes master_trips.csv
- [x] `petrol_prices.csv` seeded
- [x] `sheet_csv_url` added to `config.yaml` — sheet fetched fresh on every run
- [x] Parser resilient to malformed GPX files (skips with warning instead of crashing)
- [x] Verify end-to-end: `python src/main.py` tested with 19 GPX files (14 classified trips, 3 discarded, 1 malformed skipped), 12 sheet rows, weather for all dates, Bluelink 87 daily records
- [x] 14 classified trips (5 full + 9 partial) with full data — ready for Phase 3

### Bluelink API findings (2026-04-21)

- Login works (region=6, brand=2, `hyundai_kia_connect_api` v4.10.3). Vehicle discovered, monthly and daily aggregates returned
- **Per-trip mileage (km/l) is not available** from the India API — cannot replace manual sheet entry
- Per-trip data limited to: start/end timestamps and start/end coordinates. Per-trip drive time, distance, speed exist only as daily aggregates
- History depth: Jan 2026 – present (~4 months). Dec 2025 and earlier returns empty
- Library bug: `update_day_trip_info()` crashes on India data (missing `tripTime` field). Raw JSON via `_get_trip_info()` works — used in `bluelink.py`

---

## Phase 3 — Outputs (complete)

**Goal:** Turn structured data into useful visuals.

- [x] `cluster.py` — DBSCAN path similarity clustering (separate for outbound/return), descriptive route labels via Nominatim reverse geocoding. Clustering active: outbound 1 cluster (Outbound route A, 11 trips), return 2 clusters (Return route A 7, Return route B 3). `route_cluster` column in `master_trips.csv`
- [x] `heatmap.html` — Folium map with CartoDB Positron tiles + LayerControl (top-right). 4 toggleable layers: Commute trips (on by default, speed-coloured), Partial trips (off, dashed), Non-commute (off, grey), Flagged (off, purple). Coverage-weighted thickness. No home/office markers
- [x] `dashboard.html` — Plotly self-contained HTML. Full non-outlier non-flagged trips only for stats. Charts: departure time vs duration scatter, day-of-week bar, duration trend, mileage trend, parking pie. #e85d04 orange + dark theme
- [x] `analysis.py` — generates both outputs from `master_trips.csv` and GPX files. Called by `main.py` steps 6–7
- [x] Pipeline: 7 steps (parse → Bluelink → sheet → petrol → enrich+outliers → cluster → visualise)
- [x] Walk detection: trailing walk segments auto-truncated (< 7 km/h, > 3 min, < 1 km). Guard: skipped on trips <10 km or <20 min
- [x] Distance outlier detection: >2.5 SD from direction mean distance → excluded from stats
- [x] Suspected unreported stop detection: duration >2.5 SD + effective speed <15 km/h + no gap → excluded from stats
- [x] Near-office classification: 150m–800m from OFFICE → included in heatmap, excluded from stats
- [x] Partial trip filter: ≥10 km AND ≥20 min minimum, otherwise discarded
- [x] Malformed file dedup: skipped filenames added to processed.json so they're never reprocessed as data (the console warning still reprints every run since the directory is fully re-scanned each time — cosmetic, not a data bug)
- [x] MALL preference for ambiguous walk origins: when MALL and OFFICE distances are within 55m, prefer MALL (parking prior: 12:3 ratio)
- [x] Named waypoints for stop location enrichment: `waypoints` section in config.yaml, `stop_location` field in master_trips.csv. 7 stops matched to Shooting Range
- [x] Current counts (2026-05-27): 34 trips (22 full commute + 11 partial + 1 flagged), 30 discarded
- [x] Walk detection drift fix (2026-08-09): trailing stationary GPS points (phone set down after arrival, still reading <7 km/h) were inflating `walk_duration_mins`. `WALK_DRIFT_GAP_SECONDS = 30.0` caps the walk segment at the last point before a >30s logging gap. Fixed a 43.5 → 10.7 min misread on the 2026-06-25 trip
- [x] Deleted redundant malformed GPX file (`2026-04-18_20-52_Sat.gpx`) — a truncated duplicate fully covered by `2026-04-18_20-52_Sat_2.gpx`
- [x] Current counts (2026-08-09): 133 GPX files, 77 classified trips (59 full + 18 partial), 3 flagged

### Bluelink login (broke 2026-08-09, fixed 2026-12-08)

`{"step": 5, "upgrade": false}` from Hyundai's India signin endpoint turned out to be a password-change prompt on the account. Changing the password restored login with no code change; the steps are in CLAUDE.md. Server history appears to cover only about four months, so run the pipeline at least every three months.

---

## Infrastructure — Pi Migration (Track A, complete)

**Goal:** Move the real pipeline off Windows onto jobpi (the Raspberry Pi already hosting other personal services) without changing its privacy posture — this is purely a hosting change, not a step toward public exposure.

- [x] Repo cloned to `~/projects/commute-lens` on jobpi, venv created, all requirements installed
- [x] `config.yaml` (real coordinates/credentials) and all 133 GPX files copied to the Pi via `scp`
- [x] Full 7-step pipeline verified end-to-end on the Pi (77 trips: weather, sheet join, petrol lookup, clustering, heatmap/dashboard generation all working; Bluelink login was failing at the time and degraded gracefully as designed)
- [x] Manual SSH trigger preserved — `ssh` in and run `python src/main.py` by hand, no systemd timer or cron, same "deliberate Go" decision as on Windows
- [x] Nothing exposed publicly — no Cloudflare Tunnel entry, no subdomain; reachable only via SSH on the LAN/Tailscale
- [ ] Retire the Windows copy of the pipeline once the Pi has run stably for a few weeks

---

## Phase 4 — Demo mode and portfolio (Track B) (built 2026-11-17, not yet hosted)

**Goal:** Make this presentable as a portfolio project without exposing personal location data. Public target: `commute.job-joseph.com`, hosted on jobpi via Cloudflare Tunnel — serving only synthetic demo output, never the real pipeline from Track A above.

**Status:** Generator, real-pipeline run, web export, demo site and README are built (2026-11-17), and the site was redesigned (2026-12-31). 960 synthetic trips, 32 tests passing, leak check passing. Hosting is the remaining step. The frontend lives in `demo-site/` and `scripts/build_demo_site.py` assembles the served directory from git-tracked files only.

### Synthetic demo mode (`generate_demo.py`)

- [x] `generate_demo.py` — synthetic GPX generator using OSRM road geometry for 4 fictional Bengaluru commuters:
  - Whitefield → JP Nagar
  - Marathahalli → HSR Layout
  - Hebbal → Rajajinagar
  - Electronic City → Jayanagar
- [x] Realistic speed profiles per segment: time-of-day and weather as inputs
- [x] Known Bengaluru bottlenecks baked in: Silk Board, Iblur, Marathahalli bridge, Hebbal flyover
- [x] `data/demo/` — committed: profiles, bottleneck table, seed, OSRM route cache, compact web JSON (`data/demo/web/`), 1–2 sample GPX per profile. **Not committed:** bulk synthetic GPX (`data/demo/gpx/`) and per-profile intermediate CSVs (`data/demo/work/`) — byte-reproducible from the seed, gitignored
- [x] Demo anchors live in `data/demo/profiles.yaml` (public, fictional coordinates only — no real locations)
- [x] Synthetic GPX runs through the real `parser.py` + `cluster.py` via a separate demo runner; `main.py` and `analysis.py` are bypassed and no existing `src/` module is modified. Speed-model parameters are hand-set from public knowledge, never fitted to real trip data

### Portfolio frontend

- [x] MapLibre GL JS + OpenFreeMap tiles — interactive commuter profile explorer
  - Select commuter profile (4 corridors)
  - Toggle departure time window (before 8am / 8-9am / after 9am)
  - Toggle weather (clear / rain)
  - See the median speed map update per selection, with the time through each junction
  - See the typical trip (P50), the bad day (P90) and the buffer between them, each with its number of mornings, and a dot for every synthetic morning
  - Compare the two routes where there are two
- [x] Key narrative: distributional patterns over time, not real-time routing — what Google Maps cannot tell you
- [x] v1 UI covers the morning leg only (the departure windows are morning windows); both legs are generated, evening windows are a later add-on
- [x] No build step — vanilla JS, pinned MapLibre and self-hosted fonts, so the Pi needs no Node to serve it
- [x] Pre-launch preview is via SSH tunnel only: a temporary static server bound to `127.0.0.1:3005` on the Pi, viewed from Windows with `ssh -L 3005:127.0.0.1:3005 jcube@192.168.1.63` → `http://localhost:3005`. Nothing is ever bound to the LAN, so there is nothing to remove at go-live beyond stopping the temporary server

### Portfolio polish

- [x] `README.md` — #e85d04 orange badges, synthetic demo screenshot as hero visual
- [ ] Serve the demo output from jobpi at `commute.job-joseph.com` — nginx static vhost on `127.0.0.1:3005` (reserved in dev-meta PORTS.md; no systemd unit needed), serving an exported directory outside the repo that contains only tracked files. Cloudflare Tunnel ingress entry goes above the `*.job-joseph.com` wildcard. All tunnel config changes are batched into a single `cloudflared` restart, done only on an explicit go (it briefly drops every tunnelled hostname, including the family calendar)
- [ ] Portfolio page on job-joseph.com (Lovable prompt)
- [ ] Add to CV alongside other projects
- [ ] Clearly labelled "illustrative" on portfolio — real analysis runs locally on the Pi, never exposed

### Narrative arc

- Launch: synthetic demo + open-sourced pipeline
- 3 months: 60+ real trips, anonymised aggregate insights published
- 6 months: departure time prediction model — novel output beyond what Maps provides
- The project gets more useful the longer it runs — rare for a portfolio project

---

## Phase 4b — Real corridor data (not started)

**Goal:** measured travel times for the four demo corridors, so the departure-time and weather patterns can be shown on real traffic without exposing anyone's commute. The corridors and their endpoints are fictional commuters' and already public.

**First, before any code:** read the terms of the routing provider (likely TomTom, not yet decided) and confirm:

- [ ] Results may be stored, and for how long
- [ ] Stored results, and figures derived from them (typical, bad day), may be published on a public site
- [ ] What attribution is required
- [ ] The free request allowance covers four corridors at the planned polling interval

If storing or publishing is not allowed, pick another provider or drop this phase.

**Then:**

- [ ] Poll the routing API from the Pi for the four demo corridors on weekday peaks
- [ ] Record real Open-Meteo weather with each poll, at the corridor's coordinates
- [ ] Find out what the API returns (whole-route time, or speeds per section): the current map draws a median speed for every 250 m
- [ ] Keep real and synthetic data in separate files, and label which is which on the site
- [ ] Keep the API key out of git
- [ ] Run the poller on a timer on the Pi. This is a scoped exception to the "no scheduled runs" rule below, which still applies to the personal pipeline

---

## Phase 5 — Commute Depth (same project, post-40 trips)

**Goal:** Squeeze more insight out of accumulated commute data.

- [ ] **Junction bottleneck ranking** — rank every junction on the route by average time cost across all trips. Needs speed + location only. Output: ranked list of "this signal costs you X minutes per commute on average"
- [ ] **Day-of-week consistency scoring** — not just average duration per day but variance. Which days are predictable vs wildly variable. More useful for planning than averages alone
- [ ] **Seasonal traffic patterns** — 6–12 months of data reveals whether certain months are structurally worse. School terms, monsoon, festival seasons all show up in the data
- [ ] **Fuel efficiency vs road type** — correlate mileage (from sheet) with elevation profile and stop-start density from GPX. Understand whether a longer, smoother route actually saves fuel

---

## Phase 6 — Standalone Projects (new repos, built on same pipeline)

**Goal:** Extend the recording habit into broader personal and community tools.

- [ ] **Predictive departure model** — train a simple model (decision tree) on historical trips: date, day of week, time, weather, duration. Output: "given it is a Tuesday in October and raining, leave by 8:10 for 80% chance of arriving under 35 minutes." Needs ~200 commute trips for reasonable accuracy
- [ ] **Commute cost of living calculator** — annual summary of hours and rupees spent commuting. "Your commute cost you 312 hours and Rs 47,000 last year." Useful for WFH negotiation, relocation decisions, car upgrade decisions. Needs commute GPX + sheet data only
- [ ] **Personal movement archive** — the same pipeline processes any trip recorded in OsmAnd, not just commutes. Over years this becomes a personal geography dataset — every road driven, every city visited, total distance covered. Storage is trivial (~50 MB per year of GPX). No sheet entry needed for non-commute trips, just keep OsmAnd running
- [ ] **City-level traffic intelligence** — if multiple contributors share anonymised GPX exports from the same city, the speed-per-segment data aggregates into crowd-sourced road speed intelligence. Same infrastructure as commute-lens, just aggregated. Privacy-respecting alternative to Waze built on OsmAnd. Long-term stretch goal

### Recording habit note

The 40-trip threshold applies to commute optimisation specifically. The GPX recording habit is worth maintaining indefinitely regardless. For non-commute trips — road trips, weekend drives, intercity travel — just keep OsmAnd running. No sheet entry needed. The parser classifies non-commute GPX as `unrelated` and sets it aside cleanly, but the data is retained for future use.

---

## Deferred / won't do (for now)

- **OBD-II integration** — Hyundai Exter AMT does not expose standard OBD-II easily. Manual mileage from trip computer is sufficient.
- **Automated GPX sync from Google Drive** — adds OAuth dependency for a one-minute manual step. Not worth it. (Future option: FolderSync app on Android for automatic phone→Drive sync)
- **Scheduled runs** — `python src/main.py` is the trigger. No cron, no daemon, no Task Scheduler. (One scoped exception: the Phase 4b corridor poller.)
- **Real-time traffic overlay** — would require a paid maps API. Out of scope for personal project. (Phase 4b is different: it collects history for public corridors and overlays nothing live.)
