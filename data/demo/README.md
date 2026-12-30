# data/demo — synthetic demo data

**Everything in this folder is synthetic.** The four commuters are fictional.
No file here was derived from a real person's trips, home, workplace or
schedule, and the generator is physically blocked from reading the real
pipeline's inputs (`config.yaml`, `data/gpx/`, `outputs/`).

| Path | What it is | Committed |
|---|---|---|
| `profiles.yaml` | The four fictional commuters, the random seed, the sampling design | yes |
| `bottlenecks.yaml` | Named Bengaluru junctions and their hand-set severity curves | yes |
| `osrm_cache/` | Road geometry fetched once from the public OSRM demo server | yes |
| `geocode_cache.json` | Cached road names for route labels (Nominatim) | yes |
| `web/` | Compact JSON the demo site loads (fields: see [SPECS.md](../../SPECS.md)) | yes |
| `samples/` | A few example synthetic GPX files | yes |
| `gpx/` | The full synthetic GPX set (about 100 MB) | no — regenerated |
| `work/` | Intermediate CSVs from the parser and clustering | no — regenerated |

## Regenerating

```bash
python src/generate_demo.py all
```

The run is offline and byte-reproducible from the seed in `profiles.yaml`.
Network access happens only with `--refresh-routes`, at most one request per
second, to fetch routes that are not in `osrm_cache/` yet.

## What is and is not real

- **Real:** the road geometry (OpenStreetMap, via OSRM) and the junction names.
- **Not real:** every trip, timestamp, speed, delay and weather label. Speeds
  come from a hand-set model of time of day, weather and the named junctions.
  The model's parameters were chosen from public knowledge and were never
  fitted to anyone's recorded trips.
- **Sampling, not climate:** rainy mornings are deliberately over-represented
  so that every departure-window and weather combination has enough trips to
  summarise. The rain share says nothing about Bengaluru's actual weather.

## Attribution

Road geometry © OpenStreetMap contributors, available under the Open Database
License (ODbL), routed with the Open Source Routing Machine (OSRM) demo server.
