# Status for Thomas (2026-12-13)

Both milestones are built and reviewed: the Lindale Park pipeline (bronze → silver → gold) and the MapLibre story app.
Six review rounds were run by separate reviewer agents, with the last round being a fresh clone that rebuilt everything from source.
Details are in `REVIEW.md`; every default chosen is in `DECISIONS.md` (D1–D83).

## Open it
```bash
cd storm-access-map
uv run python web/serve.py                      # http://localhost:8000/
# add ?flood=1 to see the private MAAPNext polygons (local only)
bash pipeline/run.sh                            # full rebuild, ~4.5 min from scratch (tippecanoe v2 on PATH)
```

## What runs
- **Pipeline**, one command. Sources: Overture 2026-11-18.0 (roads, addresses, buildings, places, poles), COH civic clubs and super neighborhoods, Meta/WRI canopy height v2, and HCFCD MAAPNext flood hazard zones.
  - Scoring is in DuckDB spatial SQL. Gold output is PMTiles (z16) plus small JSON files.
  - Coverage: 15,644 blocks scored; 851 Lindale Park homes, each with a route that starts at the house and ends at an I-45 or I-610 feeder.
  - A fresh clone reproduces the committed outputs byte for byte. The only exceptions are key order and the build timestamp.
- **App**, with the flow from your add-on:
  - A landing search, plus a map of all Houston neighborhoods.
  - A story with one layer per step: roads, buildings, flood, poles, trees, total exposure, then the gas / grocery / on-ramp finale.
  - Free map with a criticality/exposure toggle, an info panel (sources, dates, "different years" note) and a one-page "Export your field map as PDF".
  - The Pages build is 19 MB, with no flood polygons.

## Needs you
1. **Boulevards (your check by eye).** Side streets < main roads < freeway access holds, but Avenue of Oaks and Lindale St are single two-way lines in Overture, so they rank as side streets. Divided roads are detected automatically, giving 15 blocks such as Collingsworth and Winter. List your boulevards in `pipeline/config/boulevards.csv`, then run `bash pipeline/run.sh --skip-bronze`. Lindale St is in North Lindale (`cc-639`), not Lindale Park (`cc-567`).
2. **Poles.** overpass-api.de resets connections from the build container, so only Overture's OSM-derived poles are in: 481 in the box, none within reach of any Lindale Park route. Run `MAPILLARY_TOKEN=... uv run python -m pipeline.pull_mapillary_poles` on your machine, then `bash pipeline/run.sh --mapillary data/bronze/mapillary_poles.parquet`. The Mapillary script is written but untested, because no token was available here.
3. **GitHub / Pages.** No GitHub credentials were available, so the repo is local only. Create the repo and push `main`, then follow `web/README.md` "Publish" (a gh-pages branch, or a manual-only Actions workflow). No scheduled jobs.
4. **MAAPNext terms.** The polygons are never committed or published. The public files carry derived numbers: per-block flood exposure, and route feet by zone. If HCFCD objects even to derived numbers, say so; they can be dropped from the public build.

## Defaults worth a look (full list in DECISIONS.md)
- Percentiles rank blocks within the downloaded box around Lindale Park (~6 × 8 km), not the whole City of Houston (D5).
- Levels: low < 40, moderate 40–70, high ≥ 70 on the weighted percentile total (D6). That gives 53% / 42.5% / 4.5%.
- Route cost is travel time by road class. Hazards and poles never change the route (D10); routes start at the house (D27).
- Frontage roads are found by name ("… Frontage Road"), because Overture has no frontage flag (D8).
- Trees: canopy ≥ 3 m. "Trees along your route" counts crowns (canopy height peaks) whose height reaches the route (D13–D14).
- Flood zones are made exclusive by priority (Extreme > High > Moderate/Community) before measuring (D26).
- Pole reach is 35 ft, with ×1.25 for corner poles (D17).
- Homes are all Overture addresses in the club; there is no residential filter yet (D11).

## Known limits
- The canopy data is from 2019 imagery; the other layers are from 2025–2026. The info panel says so.
- Flood touches most blocks (91 of 93 club blocks), mostly Community Flooding and Moderate zones, so the flood step is very blue. That is the data, not a bug.
- Only the pilot area is built. The landing map lists all neighborhoods, but only Lindale Park has scores.
- Remaining review nits: reruns reorder keys in two JSON files, and the phone "Map key" needs a scroll inside the card.
- Out of scope as agreed: homes-per-block counts, data validation, scheduled refresh.
