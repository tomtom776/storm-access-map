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
(row counts, score ranges, homes/routes, route-end sanity, round-1/round-3 review checks, road
hierarchy of named streets around the pilot, redesign checks).

## Steps

| step | module | what it does |
|---|---|---|
| bronze | `bronze_overture.py` | Overture `2026-11-18.0` via DuckDB + anonymous S3: road segments, connectors, addresses, buildings, places, infrastructure poles, for the bbox in `common.py` |
| bronze | `bronze_sources.py` | COH civic clubs (layer 5, Contact/Address dropped) and super neighborhoods (whole city) + layer edit dates; OSM poles (Overpass); Meta/WRI CHM v2 canopy clipped from two z10 COG tiles; MAAPNext LERC tiles at 1 m → mosaic → polygonize → **one** smoothing pass → `flood_maapnext.parquet` |
| silver | `silver_blocks.py` | DuckDB SQL: split segments at real intersections (on projected length) into blocks, one-way flags, freeway association (frontage roads by name, ramps by link-chain fill), boulevard rule, road hierarchy (`crit_rank`), route-target flag |
| silver | `silver_trees.py` | rasterio/scipy: canopy cell-reach per block; crown tops (CHM local maxima) for route tree counts |
| silver | `silver_poles.py` | DuckDB SQL: merge + dedupe OSM / Overture / Mapillary poles, corner flag |
| silver | `silver_exposure.py` | DuckDB SQL: mutually exclusive flood zones, flood street pieces per block × zone, flood/pole/tree exposure, percentiles, total, level |
| silver | `silver_routes.py` | homes, smallest-area neighbourhood, street-aware snapping (SQL); directed reverse Dijkstra to the nearest on-ramp/feeder from the home's snap point (Python); first-leg geometry and counts along the route, 3 nearest gas / 2 nearest supermarkets by brand (SQL), trees counted per route |
| gold | `gold.py` | `web/data/*` per `docs/contract.md` (flood polygons in `web/data/` or `web/private/` per `PUBLISH_FLOOD_POLYGONS`), size check (< 100 MB each) |
| gold | `gold_canopy.py` | canopy height raster → PNG tiles z12-16 → `web/data/canopy.pmtiles` (`pmtiles` writer) |
| check | `report.py` | self-check printout |

Every choice and parameter is logged in `DECISIONS.md` (D4–D35, D85–D92, D107–D110).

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
| `web/data/roads.pmtiles` | layer `blocks`, z10-16, one feature per block with road hierarchy (`crit_rank`, `crit_label`) + exposure fields |
| `web/data/buildings.pmtiles` | layer `buildings`, z13-16, Overture footprints (`height`, `height_m`) |
| `web/data/routes.json` | one route per home start point: `first_block` + `first_leg` (partial block from the home) + `blocks`, exit, length, counts along the route (trees, poles, flood feet by zone, worst zone) |
| `web/data/addresses.json` | pilot homes: label, lon/lat, area, route, 3 nearest gas, 2 nearest supermarkets, nearest on-ramp |
| `web/data/areas.geojson`, `all_areas.geojson` | civic clubs + super neighborhoods near the build / city-wide (simplified) |
| `web/data/poles.geojson`, `places.geojson`, `onramps.geojson`, `meta.json` | points + sources and ISO dates |
| `web/data/flood.pmtiles` | MAAPNext polygons, layer `flood` (`zone`, `weight`); public by Thomas's decision (D85), `web/private/` when the flag is False |
| `web/data/flood_pieces.pmtiles` | layer `flood_pieces`: street length per block × exclusive flood zone (`block_id`, `zone`, `on_route`) |
| `web/data/canopy.pmtiles` | PNG raster z12-16, green with alpha by canopy height (≥ 3 m), CC BY 4.0 |
| `web/data/route_trees.geojson` | crowns counted on some route: `tree_id`, `height_m`, `route_ids` |
| `web/data/route_poles.geojson` | poles counted on some route: `pole_id`, `source`, `corner`, `route_ids` |

## Supermarket brand list

`pipeline/config/grocery_brands.csv` (`pattern,label`): a place is a full-size supermarket when the
regex `pattern` matches its lower-case Overture brand or name; `label` becomes its name. Edit it and
re-run `bash pipeline/run.sh --skip-bronze`.

Gas stations: `pipeline/config/gas_exclude.csv` (`pattern,reason`, regex on the lower-case name)
drops non-stations; `pipeline/config/gas_brands.csv` (`pattern,label`) gives the display name; one
station is kept per 40 m spot. `pipeline/config/places_exclude.csv` (`place_id,reason`) drops
places Overture puts in the wrong spot.

## Mapillary poles (optional)

```bash
export MAPILLARY_TOKEN='MLY|...'     # never commit it
uv run python -m pipeline.pull_mapillary_poles          # -> data/bronze/mapillary_poles.parquet
bash pipeline/run.sh --skip-bronze                      # the pole step picks the file up
```

Output schema: `id, value, first_seen, last_seen, geometry` (EPSG:4326 points). The token is read
from the environment only and sent as an HTTP header; it is never logged.
