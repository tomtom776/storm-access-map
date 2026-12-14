# Storm access map: working brief (interim spec)

This is the client's summary spec. The full design doc (`docs/design.md`) and
UX spec (`docs/ux-spec.md`) may arrive later; **where they exist and differ, they win.**
If they are absent, this brief is the source of truth.

## Goal
A Houston "storm access map" GIS capstone: for each residential block, show how
critical it is for getting out to a freeway after a storm, and how exposed it
is to storm hazards (falling trees, flooding, power poles). Pilot area:
**Lindale Park civic club** (Houston, north of downtown, near I-45 / 610).
Widen only if time allows.

## Repo and tooling
- One repo: `pipeline/` (Python + Bash), `web/` (MapLibre GL JS), outputs served by GitHub Pages.
  Each file < 100 MB; the site < ~1 GB.
- Python tooling is **uv** only: `pyproject.toml`, `uv.lock`, `uv run ...`. No conda, no requirements.txt.
- Snapshot in time: no scheduled refresh, no CI that re-pulls data.
- Never commit secrets. Mapillary token only from the `MAPILLARY_TOKEN` env var.
- **MAAPNext flood polygons must never be public** (not on Pages, not committed) until HCFCD
  answers on terms. Keep them local / behind a flag.

## Architecture (medallion)
- **Bronze**: raw GeoParquet in `data/bronze/` (gitignored). MAAPNext flood zones pulled as
  tiles at high zoom, polygonized, smoothed once, cached as ONE smoothed-polygon GeoParquet
  used for both analysis and display. No S3 copy.
- **Silver**: scored GeoParquet in `data/silver/`, processed in **DuckDB spatial SQL**.
- **Gold**: PMTiles via tippecanoe (max zoom ~16) + small JSON files, in `web/data/`.

## Data
- **Roads**: Overture transportation segments (class, subclass with `link` = ramps, routes
  such as `US:I 45` and `US:I 610`, connectors). `speed_limits` and `destinations` too sparse to use.
- **Neighborhoods**: City of Houston civic clubs (COH_Civic_Clubs_view FeatureServer layer 5;
  drop Contact and Address) and super neighborhoods (COH_Super_Neighborhoods_view). A house
  picks the **smallest** civic club or super neighborhood it intersects.
- **Trees**: Meta/WRI canopy height model v2 (HARC 2018 CHM as backup). Cell-reach exposure:
  a canopy cell of height h can reach a road if it is within h of it. It is **exposure, not a prediction**.
- **Flood**: MAAPNext classes, weights: floodway/Extreme = 3, 100-yr/High = 2,
  500-yr/Moderate = 1, Community Flooding = 1. Exposure = weighted share of block length per zone.
- **Poles**: potential hazard only ("watch for"); reach 30-40 ft; small bump for corner poles;
  **never changes the route**. Sources now: OSM + Overture. Must also accept Mapillary output
  later: GeoParquet from `pull_mapillary_poles.py` with columns `id, value, first_seen, last_seen, geometry`.

## Scoring
- Nothing is ever marked closed or impassable, not even floodway.
- Two scores per block: **criticality** and **hazard exposure**.
- Criticality (MVP) = road class only (residential < tertiary < secondary < primary < freeway access).
  One route from the house to the nearest freeway on-ramp or feeder (I-45, 610, I-10, 59).
  Homes-per-block counts are a future improvement.
- Exposure = concentration per 100 ft, per block (split segments at intersections if needed).
- Total = percentile rank per factor across the City of Houston, weighted 45% trees,
  45% flood, 10% poles, shown as low / moderate / high. Keep each factor too.

## App (first MapLibre app)
- Address search or neighborhood pick; zoom to the area.
- Roads styled by criticality and by exposure, with a toggle.
- The route out drawn.
- Top-right info icon with data sources and dates.
- Bottom-center PDF button (placeholder fine).
- Calm, clean styling. Openable locally with one command, and on Pages if the repo is set up.

Out of scope now: full scroll story, finished PDF layout, homes-per-block counts, data validation, scheduled refresh.

## Process
- Producer builds; a separate reviewer checks each milestone against the spec, runs the code,
  inspects outputs (row counts, score ranges, map renders). Loop until it passes.
- `REVIEW.md` logs every review round: what was checked, what failed, what was fixed,
  what still differs from the spec and why.
- `DECISIONS.md` logs every open choice resolved with a default.

---

# Environment facts (found by the orchestrator, 2026-12-12)

The build runs in a cloud container with a network allowlist. Reachable:
- Overture S3 (`s3://overturemaps-us-west-2/release/2026-11-18.0/`, latest release). Use an anonymous
  DuckDB secret: `CREATE SECRET anon (TYPE s3, KEY_ID '', SECRET '', REGION 'us-west-2')`
  (the container has unrelated AWS env creds that otherwise break anonymous reads).
- Meta canopy: `https://dataforgood-fb-data.s3.amazonaws.com/` prefix `forests/v2/` (subfolders
  `global/`, `California/`, `gt/`). v1 also at `forests/v1/`.
- City of Houston ArcGIS:
  - Civic clubs: `https://services.arcgis.com/NummVBqZSIJKUeVR/arcgis/rest/services/COH_Civic_Clubs_view/FeatureServer/5`
    (native SR 2278, fields incl. CivicID, CivicName, Contact, Address, City, State...).
  - Super neighborhoods: spec says layer 3 of COH_Super_Neighborhoods_view; check
    `services.arcgis.com/NummVBqZSIJKUeVR/.../COH_Super_Neighborhoods_view/FeatureServer/3` first;
    a copy also exists at `https://services2.arcgis.com/PYn6bWCjT6bhw1z3/arcgis/rest/services/COH_Super_Neighborhoods_view/FeatureServer/0`.
- MAAPNext (HCFCD) tiled image service, LERC2D tiles, Web Mercator, ~1 m pixels, `Image,TilesOnly`:
  `https://tiledimageservices2.arcgis.com/nLl0k0Mja5hnSeSl/arcgis/rest/services/MAAPNext_FloodHazardZones/ImageServer`
  Raster attribute table: 1 = High Risk, 2 = Extreme Risk, 3 = Moderate Risk, 4 = Community Flooding.
  (Tiles at `.../ImageServer/tile/{z}/{y}/{x}`; decode with the `lerc` Python package.)
  Also `MAAPNext_FloodRiskType` (Riverine / Coastal / ...), not needed for weights.
- Overpass (`overpass-api.de`) for OSM power poles; OpenFreeMap (`tiles.openfreemap.org`) basemap.
- npm registry and PyPI work. unpkg/jsdelivr CDNs, nominatim, extensions.duckdb.org do NOT.
- DuckDB extensions: installed from PyPI packages `duckdb-extension-spatial` / `-httpfs` (pinned to
  duckdb 2.0.0). Load with `INSTALL '<path to .duckdb_extension in site-packages>'` then `LOAD`.
- `tippecanoe` v2.82 is installed at /usr/local/bin (built from source; record this in README).
- No GitHub credentials: the repo is local only (`/home/user/storm-access-map`). Pages is prepared,
  not pushed.
- Chromium + Playwright are preinstalled (`require('playwright')` in node) for render checks.
