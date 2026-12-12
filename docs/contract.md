# Gold data contract (pipeline → web)

The pipeline writes these files to `web/data/` (public) and `web/private/` (never public).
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

## `web/private/flood.pmtiles` (NEVER public; gitignored; not copied to the Pages site)
Layer `flood`: smoothed MAAPNext polygons, field `zone` (`Extreme`, `High`, `Moderate`, `Community`), `weight`.
The app shows it only when opened with `?flood=1` AND the file loads (local review only).

---
## Additions for docs/ux-addendum.md (story flow, finale, PDF)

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
