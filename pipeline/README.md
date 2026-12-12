# Pipeline (bronze → silver → gold)

Builds the storm access map data for one pilot civic club (default **Lindale Park**).

## Run

```bash
bash pipeline/run.sh                          # = uv run python -m pipeline.run --area "Lindale Park"
bash pipeline/run.sh --refresh                # re-download every bronze source
bash pipeline/run.sh --skip-bronze            # rebuild silver + gold from cached bronze only
bash pipeline/run.sh --mapillary path.parquet # add Mapillary poles (see below)
```

Needs: `uv` (deps in `pyproject.toml` / `uv.lock`), `tippecanoe` v2.x on PATH (v2.82.0 built from
source into `/usr/local/bin` in the build container), and network access to Overture S3, the Meta
canopy bucket, City of Houston ArcGIS and HCFCD MAAPNext (Overpass optional). DuckDB 2.0.0's
spatial/httpfs extensions load from the `duckdb-extension-*` PyPI packages (DECISIONS D1).

Bronze downloads are cached: a step is skipped if its file exists in `data/bronze/` unless
`--refresh`. Silver and gold always rebuild (under a minute). The run ends with a self-check
(row counts, score ranges, homes/routes, route-end sanity, round-1 review checks, criticality of
named streets around the pilot).

## Steps

| step | module | what it does |
|---|---|---|
| bronze | `bronze_overture.py` | Overture `2026-11-18.0` via DuckDB + anonymous S3: road segments, connectors, addresses, buildings, places, infrastructure poles, for the bbox in `common.py` |
| bronze | `bronze_sources.py` | COH civic clubs (layer 5, Contact/Address dropped) and super neighborhoods (whole city) + layer edit dates; OSM poles (Overpass); Meta/WRI CHM v2 canopy clipped from two z10 COG tiles; MAAPNext LERC tiles at 1 m → mosaic → polygonize → **one** smoothing pass → `flood_maapnext.parquet` |
| silver | `silver_blocks.py` | DuckDB SQL: split segments at real intersections (on projected length) into blocks, one-way flags, freeway association (frontage roads by name, ramps by link-chain fill), boulevard rule, `crit_rank`, route-target flag |
| silver | `silver_trees.py` | rasterio/scipy: canopy cell-reach per block; crown tops (CHM local maxima) for route tree counts |
| silver | `silver_poles.py` | DuckDB SQL: merge + dedupe OSM / Overture / Mapillary poles, corner flag |
| silver | `silver_exposure.py` | DuckDB SQL: mutually exclusive flood zones, flood/pole/tree exposure, percentiles, total, level |
| silver | `silver_routes.py` | homes, smallest-area neighbourhood, street-aware snapping (SQL); directed reverse Dijkstra to the nearest on-ramp/feeder from the home's snap point (Python); first-leg geometry and counts along the route, nearest gas/grocery (SQL) |
| gold | `gold.py` | `web/data/*` per `docs/contract.md`, `web/private/flood.pmtiles`, size check (< 100 MB each) |
| check | `report.py` | self-check printout |

Every choice and parameter is logged in `DECISIONS.md` (D4–D35).

## Boulevard override list

`pipeline/config/boulevards.csv` (columns `name, area_id, note`): each row makes the residential
blocks of that street name that touch that area polygon (`area_id` as in `areas.geojson`, e.g.
`cc-567` = Lindale Park) crit_rank 2 / "Boulevard". This is in addition to the automatic
divided-roadway rule. It ships with only the header; fill it from local knowledge, then
`bash pipeline/run.sh --skip-bronze`.

## Outputs

`data/bronze/*` (raw, gitignored), `data/silver/*` (scored GeoParquet, gitignored), and:

| file | content |
|---|---|
| `web/data/roads.pmtiles` | layer `blocks`, z10-16, one feature per block with criticality + exposure fields |
| `web/data/buildings.pmtiles` | layer `buildings`, z13-16, Overture footprints (`height`) |
| `web/data/routes.json` | one route per home start point: `first_block` + `first_leg` (partial block from the home) + `blocks`, exit, length, counts along the route (trees, poles, flood feet by zone, worst zone) |
| `web/data/addresses.json` | pilot homes: label, lon/lat, area, route, nearest gas / grocery / on-ramp |
| `web/data/areas.geojson`, `all_areas.geojson` | civic clubs + super neighborhoods near the build / city-wide (simplified) |
| `web/data/poles.geojson`, `places.geojson`, `onramps.geojson`, `meta.json` | points + sources and ISO dates |
| `web/private/flood.pmtiles` | MAAPNext polygons, **never public** (gitignored) |

## Mapillary poles (optional)

```bash
export MAPILLARY_TOKEN='MLY|...'     # never commit it
uv run python -m pipeline.pull_mapillary_poles          # -> data/bronze/mapillary_poles.parquet
bash pipeline/run.sh --skip-bronze                      # the pole step picks the file up
```

Output schema: `id, value, first_seen, last_seen, geometry` (EPSG:4326 points). The token is read
from the environment only and sent as an HTTP header; it is never logged.
