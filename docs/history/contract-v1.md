# Gold data contract v1 (Lindale Park pilot) — historical

Superseded by the citywide contract v2 in [`docs/contract.md`](../contract.md), which refers back here where a field is unchanged ("as v1").


The pipeline writes these files to `web/data/` (public) and `web/private/` (gitignored).
The web app reads only these. Either side may extend fields; neither may rename them without
updating this file.

## `web/data/roads.pmtiles` (tippecanoe, layer name `blocks`, minzoom 10, maxzoom 16)
One LineString feature per block (Overture segment split at intersections/connectors).

| field | type | meaning |
|---|---|---|
| `block_id` | string | stable id: `<overture segment id>:<part index>` |
| `name` | string | street name (may be empty) |
| `road_class` | string | Overture class (`residential`, `tertiary`, ...) |
| `subclass` | string | Overture subclass (`link` for ramps), may be empty |
| `crit_rank` | int 1-5 | 1 residential, 2 tertiary, 3 secondary, 4 primary, 5 freeway access (motorway, ramps/links, feeders/frontage) |
| `crit_label` | string | `Residential`, `Tertiary`, `Secondary`, `Primary`, `Freeway access` |
| `length_ft` | float | block length in feet |
| `tree_exp` | float | tree exposure per 100 ft |
| `flood_exp` | float | flood exposure (weighted share of length, 0-3) |
| `pole_exp` | float | pole exposure per 100 ft |
| `tree_pct`, `flood_pct`, `pole_pct` | float 0-100 | percentile rank of each factor across the scoring extent |
| `total_pct` | float 0-100 | 0.45·tree_pct + 0.45·flood_pct + 0.10·pole_pct |
| `total_level` | string | `low`, `moderate`, `high` |
| `on_route` | int 0/1 | block is used by at least one home's route out |

## `web/data/routes.json`
`{ "routes": { "<route_id>": { "blocks": ["<block_id>", ...], "exit": "<name of on-ramp/feeder>", "exit_lonlat": [lon, lat], "length_ft": n } } }`

## `web/data/addresses.json`
`{ "addresses": [ { "id": "...", "label": "1234 Main St", "lon": n, "lat": n, "area_id": "...", "route_id": "..." } ] }`

## `web/data/areas.geojson`
FeatureCollection of civic clubs and super neighborhoods covering the built extent. Properties:
`area_id`, `name`, `kind` (`civic_club` | `super_neighborhood`), `bbox` [w,s,e,n], `built` (bool: scored data exists).

## `web/data/poles.geojson`
Points: `pole_id`, `source` (`osm` | `overture` | `mapillary`), `corner` (bool).

## `web/data/meta.json`
`{ "built_at": "...", "scoring_extent": "...", "sources": [ { "name", "provider", "url", "date", "license", "note" } ] }`

## `web/data/flood.pmtiles` (public since 2026-12-13, see "Redesign changes")
Layer `flood`: smoothed MAAPNext polygons, field `zone` (`Extreme`, `High`, `Moderate`, `Community`), `weight`.
With `PUBLISH_FLOOD_POLYGONS = False` in `pipeline/common.py` it goes to `web/private/flood.pmtiles` instead (old rule).

---
## Additions for docs/history/ux-addendum.md (story flow, finale, PDF)

### `routes.json`: per-route hazard counts along the route (not a radius)
Each route object gains:
`"counts": { "trees": int, "poles": int, "flood_ft": { "Extreme": n, "High": n, "Moderate": n, "Community": n }, "flood_worst": "Extreme"|"High"|"Moderate"|"Community"|null }`
- `trees`: number of individual trees (canopy crowns, e.g. local maxima of the CHM above the
  min height, deduplicated) whose fall reach touches the route. A count a person can picture, not a cell count.
- `poles`: poles within reach of the route.
- `flood_ft`: route length in feet by zone (max weight where overlapping). `flood_worst` drives the advice text.
Note: flood_ft/flood_worst are derived numbers, not MAAPNext polygons; they may be public.

### `addresses.json`: each address gains
`"nearest": { "gas": {"name","lon","lat","dist_ft"}, "grocery": {...}, "onramp": {...} }` (network or straight-line distance; say which in meta.json).

### `web/data/buildings.pmtiles`: layer `buildings`, Overture building footprints for the built extent (field `height` if present). minzoom 13, maxzoom 16.

### `web/data/places.geojson`: Overture places, points: `place_id`, `name`, `kind` (`gas` | `grocery`), `address`.

### `web/data/onramps.geojson`: points of freeway on-ramp/feeder entries used as route exits: `exit_id`, `name`, `highway` (I-45 / I-610 / I-10 / I-69/US-59).

### `web/data/all_areas.geojson`: ALL City of Houston super neighborhoods + civic clubs (simplified, small) for the "map of all Houston neighborhoods" landing view. Properties as areas.geojson (`built` true only where scored data exists).

### Round-1 pipeline changes (2026-12-12)

**`routes.json`: routes start at the home, not at the start of its block.** Each route object:
`{ "first_block": "<block_id>", "first_leg": [[lon, lat], ...], "blocks": ["<block_id>", ...], "exit", "exit_id", "exit_lonlat", "length_ft", "counts" }`
- `first_leg`: the part of `first_block` from the home's snapped point to the end of that block in the
  travel direction (a LineString coordinate list, in travel order). Draw it as a line; do NOT highlight
  the whole `first_block`.
- `blocks`: the whole blocks driven after the first leg, in order (may be empty if the first leg
  already reaches the exit, or if the home sits on a feeder; then `first_leg` has 2 identical points and
  `length_ft` is 0).
- `length_ft` and all `counts` cover only `first_leg` + `blocks`.
- Routes are now per home start point (one per address, shared only by addresses snapped to the same point).

**`roads.pmtiles`: `crit_label` may be `"Boulevard"`** (with `crit_rank` 2): a residential street drawn as
a divided roadway (two opposite one-way carriageways). Same rank as tertiary, distinct label.

**`area_id`** is `cc-<CivicID>` / `sn-<POLYID>` where that id is unique and positive, else
`cc-o<OBJECTID>` / `sn-o<OBJECTID>`. Always unique and non-null.

### Round-3 pipeline changes (2026-12-12): where a route stops
- A route stops at `exit_lonlat`: the point where it first reaches the exit block (the feeder or on-ramp).
  `length_ft`, `addresses[].nearest.onramp.dist_ft` and all `counts` cover `first_leg` plus every block
  in `blocks` **except the last one**.
- `blocks` is unchanged for compatibility: its last element is still the exit block (`== exit_id`).
  **To draw the driven route, draw `first_leg` + `blocks[0 .. n-2]`**, then mark the exit at `exit_lonlat`.
  Optionally draw the exit block as the destination, but not as driven road. When `blocks` is empty
  (the home is already on the feeder), `first_block == exit_id` and `first_leg` is 2 identical points.
- No `last_leg` field: the route never drives any part of the exit block, so nothing needs trimming.
- `roads.pmtiles` `on_route` = 1 only for driven blocks: the first block when its leg has length, plus
  the whole blocks before the exit. The exit block is 0 unless another route drives it.

---

## Redesign changes (2026-12-13, docs/history/redesign-plan.md)

New and changed pipeline outputs. Routes are unchanged (851/851 identical, same `routes.json` bytes).

- **Flood polygons are public** (project decision while HCFCD terms are pending; reverses the earlier
  "never public" rule). `web/data/flood.pmtiles`, layer `flood`, fields `zone`, `weight`, z10-16
  (2.3 MB). The gold flag `PUBLISH_FLOOD_POLYGONS` in `pipeline/common.py` (True) controls it; set it
  False and re-run gold to move the file back to `web/private/` (the copy in the other folder is
  deleted). Bronze rasters/polygons stay gitignored.
- **`web/data/flood_pieces.pmtiles`** (separate file, not in roads.pmtiles, so roads stays one layer
  and the flood pieces can be loaded only for the flood step). Layer `flood_pieces`, z10-16, one
  (Multi)LineString per block × exclusive zone (the street length inside that zone, pieces ≥ 0.5 ft).
  Fields: `block_id` (joins `blocks`), `zone` (`Extreme`/`High`/`Moderate`/`Community`), `on_route`
  (0/1, same meaning as on `blocks`: the block is driven by some route). 14,201 pieces, 3.2 MB.
- **`web/data/canopy.pmtiles`**: raster PMTiles, PNG 256 px tiles, z12-16 over the build bbox
  (342 tiles, 5.8 MB). Pixel = canopy height (Meta/WRI CHM v2, 1 m, 2019) averaged to the tile
  resolution; colour `#4F7A3A` (79,122,58); alpha 0 below 3 m, then 70 at 3 m rising linearly to
  210 at ≥ 25 m (quantized in steps of 10). Use as a MapLibre `raster` source (`tileSize` 256,
  maxzoom 16). License CC BY 4.0 (in the PMTiles metadata and meta.json).
- **`web/data/route_trees.geojson`**: Points (crown tops) that are counted on at least one route.
  Properties `tree_id` (string), `height_m` (float, 1 decimal), `route_ids` (sorted list of route ids
  in `routes.json`). 493 crowns, 0.24 MB. For a route, the trees with its id sum to its tree count.
- **`addresses.json` `nearest`**: `gas` is now a **list of the 3 nearest** gas stations, and
  `grocery` a **list of the 2 nearest full-size supermarkets**, nearest first. Each item:
  `{name, brand, lon, lat, dist_ft}`. `onramp` is unchanged (one object). Every home has 3 distinct
  gas stations and 2 supermarkets (farthest nearest supermarket 6,081 ft).
- **`places.geojson`**: properties `place_id`, `name`, `kind` (`gas` | `grocery`), `brand`, `address`.
  `grocery` = full-size supermarkets only, matched on Overture brand or name against
  `pipeline/config/grocery_brands.csv` (`pattern,label`; regex on lower-case text); `name` is the
  label (e.g. `H-E-B`), same-brand duplicates within 650 ft merged. Places are pulled for the build
  bbox + ~5 km. Gas counts and rules: see "Round-8 fixes" below.
- **`buildings.pmtiles`** gains `height_m` (float): Overture `height`, else `num_floors` × 3.5,
  else 6; values ≤ 0 count as missing and the minimum is 3. `height` stays.
- **`onramps.geojson`** is still written (the app does not draw it).
- **Naming**: "criticality" is now called **road hierarchy** in docs and in the labels the pipeline
  emits. Field names `crit_rank` and `crit_label` are unchanged.
- **Byte-stable reruns**: `addresses.json` (sorted by street, number, id), `places.geojson`,
  `route_trees.geojson` are written with sorted keys and features; all files except
  `meta.json` (`built_at`) are identical between reruns.

### Round-8 fixes (2026-12-13)

- **Gas stations deduplicated and filtered.** Non-stations are dropped by name regex
  (`pipeline/config/gas_exclude.csv`: EV chargers, "… Bank" intersection names, fuel company
  offices/depots, terminals/CNG/industrial, laundromat, tyre shop, CAT scale, Bitcoin ATM; 22 rows).
  `name` (and `brand`) is the brand label from `pipeline/config/gas_brands.csv` when the Overture
  name, else brand, matches (e.g. "STAR STOP # 68" with brand Exxon → "Exxon", "Chevron Station
  Houston" → "Chevron"); otherwise the Overture name. Then one station per 40 m spot, any name:
  branded first, then confidence. 278 gas stations, none within 40 m of another; every home's 3
  nearest are 3 distinct stations.
- **Supermarkets:** same brand at the same address is one store (Food Town listed twice, 2.5 km
  apart: higher confidence kept); `pipeline/config/places_exclude.csv` drops listed place_ids (the
  Walmart placed at the convention center). 38 supermarkets, same 12 brands; homes' nearest 2 unchanged.
- **New `web/data/route_poles.geojson`**: Points, the poles counted on at least one route. Properties
  `pole_id` (string, as in poles.geojson), `source`, `corner` (bool), `route_ids` (sorted list).
  494 poles, 0.37 MB. For every route, the features listing it = `counts.poles` (checked, 851/851).
- **`route_trees.geojson` `tree_id` is a string** (as the contract says).
- **meta.json:** the OpenStreetMap/Overpass poles row is only written when Overpass poles were used
  (not in this build); the flood note says "project decision", not a person's name.


---

