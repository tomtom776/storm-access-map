# Pipeline (bronze → silver → gold)

Builds the Post-Storm Route Planner data for **all of the City of Houston** (default) or, for
comparison, the original **Lindale Park pilot** (`--extent pilot`). Gold follows the
**contract v2** in `docs/contract.md` ("v2 citywide"): a block graph and homes as grid shards, a
street search index and vector/raster tiles.

`web/data/` is **gitignored on main**: the pipeline writes there and the files are published only
via the `gh-pages` branch (see the root README). A pilot build writes the same format to
`data/gold/pilot/` and never touches `web/data/`.

## Run

```bash
bash pipeline/run.sh                              # = uv run python -m pipeline.run --extent city
bash pipeline/run.sh --skip-bronze                # rebuild silver + gold + check from cached bronze
bash pipeline/run.sh --from gold                  # only gold + check (also: --from routes, exposure, ...)
bash pipeline/run.sh --extent pilot               # Lindale Park pilot -> data/gold/pilot/
bash pipeline/run.sh --refresh                    # re-download every bronze source
uv run python -m pipeline.report                  # self-check only (STORM_EXTENT=pilot for the pilot)
```

Needs: `uv` (deps in `pyproject.toml` / `uv.lock`), `tippecanoe` v2.x on PATH (v2.82.0 built from
source into `/usr/local/bin` in the build container), network access to Overture S3, the Meta
canopy bucket, City of Houston ArcGIS and HCFCD MAAPNext. DuckDB 2.0.0's spatial/httpfs extensions
load from the `duckdb-extension-*` PyPI packages (DECISIONS D1). Machine used: 4 cores, 15 GB RAM;
the city bronze takes ~5 GB of disk (`data/bronze/city/`, gitignored).

Bronze downloads are cached per extent in `data/bronze/<extent>/` and skipped when present unless
`--refresh` (MAAPNext tiles are cached one file each, so an interrupted pull resumes). Silver
(`data/silver/<extent>/`) and gold always rebuild and are deterministic: reruns give identical
files except `meta.json` `built_at`. The run prints the time of every step and ends with the
self-check (`report.py`), which walks the route of **every home** through the gold shards the
way the browser does and compares the Lindale Park homes with the v1 pilot routes.

### City build, measured 2026-12-13 (4 cores, 15 GB RAM)

| step | time | notes |
|---|---|---|
| bronze-overture | ~25 s | box = city + ~10 km: 697,015 segments, 952,488 connectors, 2,039,022 addresses, 10,588 places |
| bronze-sources | ~36 min first pull (cached after) | 48,049 MAAPNext tiles -> 128,785 flood polygons; 7 canopy tiles |
| blocks | 10 s | 777,451 blocks (374,813 scored), 15,646 freeway entry blocks |
| trees | 6 min | 4,930,361 crowns |
| poles | 6.5 min | 272,825 Mapillary + Overture poles -> 287,545 |
| exposure | 2 min | |
| routes | 77 s | 620,033 homes, 618,842 (99.81%) with a route; 2,824 gas stations, 452 supermarkets (after D190/D191) |
| gold | 3.4 min | 275.2 MB (10^6 bytes, as `report.py` prints; `du -sh` shows ~265M on disk) in 863 files, largest canopy.pmtiles 48.0 MB; 383 k blocks shipped |
| check | 13 s | walks all 620,033 homes through the shards |

`bash pipeline/run.sh --skip-bronze` = ~21 min. Peak RAM stays under ~8 GB (DuckDB capped at
7 GB, `STORM_DUCKDB_MEM`; DECISIONS D149).

## Steps

| step | module | what it does |
|---|---|---|
| bronze | `bronze_overture.py` | Overture `2026-11-18.0` via DuckDB + anonymous S3 for `BBOX` (city bbox + ~10 km, D172): road segments, connectors, addresses, places (bbox + ~5 km), infrastructure poles; buildings only for the pilot |
| bronze | `bronze_sources.py` | COH civic clubs + super neighborhoods (whole city); city: Meta/WRI CHM v2 z10 COG tiles touching the scoring extent → `canopy_meta_v2.vrt`; MAAPNext LERC tiles (1 m) over the scoring extent, polygonized + smoothed once in 4 km chunks with a one-tile margin and clipped to each chunk → `flood_maapnext.parquet` (column `chunk`). Pilot: as before (Overpass poles attempt, clipped canopy GeoTIFF, one mosaic) |
| silver | `silver_blocks.py` | DuckDB SQL: blocks (segments split at real intersections), one-way flags, **freeway rule from road data** (mainline = motorway or grade-separated trunk; label from route refs; ramps = motorway/trunk link chains touching a mainline; feeders = parallel streets named as frontage or after the freeway), boulevard rule, road hierarchy, `is_target` (freeway entry), `scored` (in the scoring extent) |
| silver | `silver_trees.py` | rasterio/scipy in 4 km chunks on 4 processes: canopy cell-reach per scored block; crown tops |
| silver | `silver_poles.py` | DuckDB SQL: Overture + Mapillary (citywide parquet) poles, deduped within 10 ft, corner flag |
| silver | `silver_exposure.py` | DuckDB SQL: exclusive flood zones (per chunk), flood pieces and intervals per block, pole/tree exposure, percentiles over the scored blocks, total, level |
| silver | `silver_routes.py` | homes (addresses in the city, one per number + street + ZIP), smallest area, street-aware snapping (SQL); **one multi-source reverse Dijkstra from every freeway entry** (Python heapq) → next hop, distance, driven length and exit per node; each home's start direction and route length; homes routed through each block; places |
| gold | `gold.py` | contract v2: `blocks/` and `homes/` shards on a 0.025° grid, `index.json`, `search.json`, `places.geojson`, areas, `roads/flood/flood_pieces/poles/homes.pmtiles` (tippecanoe), meta; removes non-v2 files; size check |
| gold | `gold_canopy.py` | canopy → 8-bit palette PNG tiles (z11-15 city, z12-16 pilot) → `canopy.pmtiles` |
| check | `report.py` | self-check: sizes, score ranges, homes/routes stats, route walk of every home, pilot comparison |

Every choice and parameter is logged in `docs/DECISIONS.md` (D4–D35, D85–D92, D107–D110, D140–D150, D170–D182, D190–D191).

## Boulevard override list

`pipeline/config/boulevards.csv` (columns `name, area_id, note`): each row makes the residential
blocks of that street name that touch that area polygon (`area_id` as in `areas.geojson`, e.g.
`cc-567` = Lindale Park) crit_rank 2 / "Boulevard". This is in addition to the automatic
divided-roadway rule. It ships with only the header; fill it from local knowledge, then
`bash pipeline/run.sh --skip-bronze`.

## Outputs

`data/bronze/<extent>/*` (raw), `data/silver/<extent>/*` (scored GeoParquet), both gitignored, and
the gold files of contract v2 (`docs/contract.md`, "v2 citywide") in `web/data/` (city) or
`data/gold/pilot/` (pilot). The v1 per-home files (routes.json, addresses.json, ...) are no longer produced.

## Supermarket brand list

`pipeline/config/grocery_brands.csv` (`pattern,label`): a place is a full-size supermarket when the
regex `pattern` matches its lower-case Overture brand or name; `label` becomes its name. Edit it and
re-run `bash pipeline/run.sh --skip-bronze`. `pipeline/config/grocery_exclude.csv` (`pattern,reason`) drops chain offices, warehouses, fuel stations, curbside points and store departments.

Gas stations: `pipeline/config/gas_exclude.csv` (`pattern,reason,scope`, regex on the lower-case name; scope `all`, or `unbranded` = only places without a gas brand label)
drops non-stations; `pipeline/config/gas_brands.csv` (`pattern,label`) gives the display name; one
station is kept per 40 m spot. `pipeline/config/places_exclude.csv` (`place_id,reason`) drops
single listings by id: places Overture puts in the wrong spot, office suites and delivery businesses
listed as gas stations, a second listing of one store. Places only (no routing): re-run
`STORM_EXTENT=city uv run python -c "from pipeline import silver_routes; silver_routes.write_places()"`
then `uv run python -m pipeline.run --extent city --from gold` (homes shards do not store places).

## Mapillary poles (already included: `datasets/houston_utility_poles_15m.parquet`)

To pull a fresh copy for every super neighborhood (needs a Mapillary client token):

```bash
export MAPILLARY_TOKEN='MLY|...'                            # never commit it
uv run --script pipeline/pull_houston_utility_poles.py      # -> datasets/houston_utility_poles_15m.parquet
bash pipeline/run.sh --skip-bronze                          # rebuild with it
```

Output schema: `id, value, first_seen, last_seen, geometry` (EPSG:4326 points, detections within 15 m merged).
The token is read from the environment only.
