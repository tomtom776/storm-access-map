# Gold data contract (pipeline → web), v2 citywide

The pipeline writes these files to `web/data/`; the web app reads only these. Either side may extend
fields; neither may rename them without updating this file. Where a field says "as v1", its
definition is in the pilot contract, [`docs/history/contract-v1.md`](history/contract-v1.md).

**v2 replaces every pilot (v1) file.** The pipeline writes only the files listed here to
`web/data/` (the city build; `web/data/` is gitignored on main and published via gh-pages) and
deletes the v1-only files (`routes.json`, `addresses.json`, `route_trees.geojson`,
`route_poles.geojson`, `onramps.geojson`, `poles.geojson`, `buildings.pmtiles`). A pilot build
(`--extent pilot`) writes the same v2 format to `data/gold/pilot/`. There is no per-home route list:
the browser builds a route by walking next hops through the **block graph**.

Files (all JSON is UTF-8, minified, keys sorted; coordinates are WGS84 lon/lat):

| file | what | loaded |
|---|---|---|
| `index.json` | grid, cells, block id ranges, code lists | at start (small) |
| `search.json` | street name -> cells (+ house number range) | at start (~1-2 MB, gzip ~5x) |
| `blocks/<cx>_<cy>.json` | block graph shard of one grid cell | on demand |
| `homes/<cx>_<cy>.json` | homes of one grid cell | on demand |
| `places.geojson` | all gas stations + full-size supermarkets of the build | at start or for the finale |
| `areas.geojson`, `all_areas.geojson` | civic clubs + super neighborhoods (full / simplified) | as before |
| `meta.json` | sources, scoring, counts | at start |
| `roads.pmtiles` | blocks with exposure + hierarchy, thinned at low zoom | tiles |
| `flood.pmtiles`, `flood_pieces.pmtiles` | MAAPNext zone areas; street length per zone | tiles |
| `poles.pmtiles` | all utility poles | tiles |
| `homes.pmtiles` | home points (clickable) z15+ | tiles |
| `canopy.pmtiles` | canopy raster | tiles |

No `buildings.pmtiles`: the 3-D buildings come from the OpenFreeMap basemap source `openmaptiles`
(see "3-D buildings" below).

## Grid (shards)

`index.json.grid = {"lon0": -95.803, "lat0": 29.496, "d": 0.025}` (fixed; identical for the pilot).
For a point: `cx = Math.floor((lon - lon0) / d)`, `cy = Math.floor((lat - lat0) / d)`, key
`` `${cx}_${cy}` ``. A cell is ~2.4 km x 2.8 km. Keys can be negative (the routing margin reaches
past `lon0`/`lat0`). A home is in the cell of its stored `lon`/`lat` (the 6-decimal values in the
shard). A block is in the cell of its midpoint, defined as the point halfway along its decoded `g`
line (6-decimal coordinates) with length measured in plain degrees (lon, lat as x, y); its line may
run into neighbouring cells. (R14 m3/m6, 2026-12-13) Only cells listed in
`index.json.cells` exist: `cells[key] = {"id0": first block id or null, "nb": blocks, "nh": homes}`;
fetch `blocks/<key>.json` only when `nb > 0` and `homes/<key>.json` only when `nh > 0`.

Which blocks are in the shards: every scored block (the city plus 1.5 km) and every block a home's
route can use (snapped blocks, driven blocks, exit blocks and the next-hop chain from every end of
those), so `na`/`nb` always point to a block that exists. The rest of the routing margin (the
network reaches ~10 km past the city so edge homes find their nearest entry, D172) is not shipped.

## Block ids and the block graph

- **Block id**: a global integer `0 .. n_blocks-1`. The blocks of one cell have consecutive ids
  `id0 .. id0+nb-1`. To find a block's shard: `index.json.block_ranges` is a list `[id0, key]` sorted
  by `id0`; take the last entry with `id0 <= id` (binary search). Inside the shard the block is at
  position `k = id - shard.id0`; every per-block array below is indexed by `k`.
- **Node id**: a global integer for each intersection/end point (block ends). `a[k]` is the node at
  the first coordinate of `g[k]`, `b[k]` the node at the last coordinate.
- Ids are stable for a given build only (they are re-numbered when the data changes); do not
  store them in long-lived links. Use the home's label or lon/lat for deep links.

## `blocks/<key>.json` (columnar)

Shard fields: `v` (2), `cell` (key), `id0`, `n` (number of blocks), `names` (street names used by
`nm`), and per-block arrays of length `n`:

| field | type | meaning |
|---|---|---|
| `g` | string | line geometry, Google encoded polyline (lat, lon pairs) with `index.json.line_precision` (6) decimals; order = from node `a` to node `b` |
| `a`, `b` | int | node ids at the start / end of `g` |
| `ow` | int | travel allowed: 0 both ways, 1 only a->b, 2 only b->a, 3 neither |
| `s` | float | travel time of the whole block, seconds (default speeds by class, D10) |
| `ca`, `cb` | float or null | seconds from node a / node b to the nearest freeway entry (incl. the entry block); null = cannot reach one |
| `na`, `nb` | int or null | **next hop**: the block id to drive next after arriving at node a / node b (null = no route from that node) |
| `x` | 0/1 | 1 = freeway entry block (on-ramp or feeder); a route stops when it reaches one |
| `exits` | object | only for entry blocks: `{"<k>": [exit_name, highway, kind]}`, kind `ramp` or `feeder` (see "Route"). `highway` is one corridor label, or at most two joined by `;` with the main one first (for a ramp: the freeway it leads onto) |
| `len` | float | block length, feet (1 decimal) |
| `nm` | int | index into `names` (street name, may be "") |
| `rk` | int 1-5 | road hierarchy rank (`crit_rank`) |
| `rl` | int 0-5 | road hierarchy label: index into `index.json.road_labels` = `Residential, Tertiary, Secondary, Primary, Freeway access, Boulevard` |
| `sc` | 0/1 | 1 = scored (inside the scoring extent); 0 = routing-only block outside it: all hazard fields below are null |
| `te`, `fe`, `pe` | float | tree exposure per 100 ft, flood exposure (0-3), pole exposure per 100 ft |
| `tp`, `fp`, `pp`, `tot` | float 0-100 | percentiles (tree, flood, pole) and total (0.45/0.45/0.10), 1 decimal |
| `lvl` | int | total level: index into `index.json.levels` = `low, moderate, high`; computed from `tot` as stored (1 decimal): low < 40.0 <= moderate < 70.0 <= high, so the two always agree |
| `fz` | [4 floats] or null | feet of the block in each exclusive flood zone, order `index.json.zones` = `Extreme, High, Moderate, Community` (1 decimal) |
| `fl` | [[t0, t1, z], ...] or null | the same as intervals along the block: fractions `0 <= t0 < t1 <= 1` (4 decimals) of its length measured from node `a`, `z` = zone index; sorted, never overlapping, never empty; null when `fz` is null. On strongly curved blocks the interval positions are approximate (their total may differ from `fz`); use `fz` for whole blocks and `fl` only to split the first block |
| `tr` | [int] or null | tree ids (countable crowns) whose height reaches the block (distance <= height) |
| `pl` | [int] or null | pole ids within 35 ft of the block |
| `ho` | int | homes whose route uses this block: homes whose route **starts** on it (their snapped block, first leg, `d` != 0) plus homes that drive the whole block; the exit block counts only when a route drives it; 0 = on no route |

Points used by this shard's `tr` / `pl` (also those of blocks that stick out of the cell), as
parallel arrays: `t_id`, `t_x`, `t_y`, `t_h` (crown height, m, 1 decimal) and `p_id`, `p_x`, `p_y`,
`p_c` (1 = corner pole). `x`/`y` are integers in units of `1 / index.json.point_units` (1e-6) degrees
from the cell's south-west corner: `lon = lon0 + cx*d + t_x/1e6`, `lat = lat0 + cy*d + t_y/1e6`.
Tree and pole ids are global (the same tree has the same id in every shard), so counting distinct
ids along a route that crosses shards is correct.

## `homes/<key>.json` (columnar)

`v`, `cell`, `n`, `streets` (street labels used by `st`), `areas` (area ids used by `ar`), and arrays
of length `n`, sorted by street label, then house number:

| field | type | meaning |
|---|---|---|
| `num` | string | house number as in the address ("1234", "1234A") |
| `st` | int | index into `streets`; the label is `` `${num} ${streets[st]}` `` (e.g. "4810 Avenue of Oaks Street") |
| `pc` | string | ZIP code ("" if unknown); two homes can share a label in different ZIPs |
| `lon`, `lat` | float | address point (6 decimals) |
| `ar` | int or null | index into `areas`: the smallest civic club or super neighbourhood containing the home (`area_id` as in areas.geojson) |
| `blk` | int or null | snapped block id (null: no drivable street within 600 ft, so no route) |
| `t` | float | snapped position on `blk`, fraction of its length from node `a` (5 decimals) |
| `d` | int or null | direction the route starts: 1 toward node `b`, -1 toward node `a`, 0 = the home is on a freeway entry block already (zero-length route), null = no route |
| `rlen` | int or null | route length, feet: first leg (`t` and `len` as stored) + stored `len` of every driven block, rounded, so the walk below gives the same within 0.5 ft |
| `xb` | int or null | the entry (exit) block id the route reaches |

A home's stable key within a build is `<cell>/<index>`; `homes.pmtiles` carries it.

## Route (how the browser walks it)

```
blk = home.blk; t = home.t; d = home.d             // d null -> "no route"; d 0 -> on the feeder, length 0
first leg = the part of g[blk] from fraction t to its end (d = 1) or from t back to its start (d = -1)
node = (d == 1) ? b[blk] : a[blk]
next = (d == 1) ? nb[blk] : na[blk]
driven = []
loop:
  e = next                                           // fetch e's shard via block_ranges if needed
  if x[e] == 1: exit = e; entry point = node; stop   // the exit block itself is not driven
  driven.push(e)
  if node == a[e]: node = b[e]; next = nb[e] else: node = a[e]; next = na[e]
```
- Draw `first leg` + every block in `driven`; mark the exit at the entry point (the end of the exit
  block's `g` at `node`). Route length = first-leg length + sum of `len` of `driven` (= `rlen`).
- Exit name: for `kind == "feeder"` use `exit_name` as is ("North Freeway Frontage Road (I-45
  feeder)"); for `kind == "ramp"` append ` from <name of the last driven block with a name>`
  ("I-610 on-ramp from Fulton Street"), as v1 did.
- Counts along the route (same rules as v1 `counts`): trees = distinct ids in `tr` of all `driven`
  blocks, plus the first block's `tr` trees whose point is within its height (`t_h` m x 3.2808 ft) of
  the first-leg line; poles = distinct `pl` ids of the driven blocks plus the first block's poles
  within 35 ft of the first leg; flood feet per zone = sum of `fz` of the driven blocks plus, for the
  first block, the overlap of each `fl` interval with the leg's range ([t, 1] for d = 1, [0, t] for
  d = -1) times `len`. `flood_worst` = the first zone (Extreme, High, Moderate, Community) with feet
  > 0. Distances in feet may use a local flat projection (x = lon * 111319.49 * cos(lat) * 3.2808,
  y = lat * 110946 * 3.2808); the pipeline's own check (pipeline/report.py) does exactly this and
  matches the pipeline's projected counts on 99%+ of the pilot routes.
- Nearest gas / supermarkets / on-ramp: compute in the browser from `places.geojson` (straight
  line, 3 gas, 2 supermarkets, as v1) and the route (network distance = route length).
- Every step is guaranteed by the pipeline's check: it ends on an entry block, consecutive blocks
  share the node, one-way rules hold, no cycles (pipeline/report.py walks every home).

## `search.json`

`{"v": 2, "cells": [key, ...], "streets": [[street_label, [[cell_index, min_number, max_number], ...]], ...]}`
sorted by street label. `cell_index` points into `cells`; the numbers are the numeric part of the
house numbers in that cell. To search "4810 avenue of oaks": match the street part against the
labels (token prefixes, as v1 search), keep cells whose range contains the number (or all cells of
the street when no number is typed), fetch those `homes/<key>.json`, then match full labels there.

## `index.json`

`v`, `extent` (`city` | `pilot`), `grid` (above), `cells`, `block_ranges`, `n_blocks`, `n_homes`,
`zones`, `road_labels`, `levels`, `line_precision` (6), `point_units` (1000000).

## `roads.pmtiles` (layer `blocks`, z10-14; over-zoom above 14: set the source `maxzoom` to 14)

One LineString per block. Fields: `id` (int, the block id: joins the shards), `name`, `road_class`,
`crit_rank`, `crit_label`, `length_ft`, `on_route` (0/1: `homes_out` > 0), `homes_out` (int, homes
whose route drives it), `is_target` (0/1 freeway entry), `scored` (0/1); for scored blocks also
`tree_pct`, `flood_pct`, `pole_pct`, `total_pct`, `total_level`, `tree_exp`, `flood_exp`, `pole_exp`.
Thinning: rank 3-5 from z10, rank 2 (tertiary, boulevard) from z12, rank 1 from z13 (every block at
z13+). No `block_id` string any more: use `id`.

## `flood_pieces.pmtiles` (layer `flood_pieces`, z12-14; over-zoom above 14)

One (Multi)LineString per block x exclusive zone: `id` (block id), `zone`, `on_route` (0/1).

## `flood.pmtiles` (layer `flood`, z10-14; over-zoom above 14)

Smoothed MAAPNext polygons, fields `zone`, `weight` (as v1). Published per `PUBLISH_FLOOD_POLYGONS`.

## `poles.pmtiles` (layer `poles`, z13-15)

Points: `id` (int, the pole id used in the shards' `pl` / `p_id`), `corner` (0/1), `source`
(`mapillary` | `overture`).

## `homes.pmtiles` (layer `homes`, z15 only; over-zoom above)

Points: `c` (cell key), `k` (index in `homes/<c>.json`), `label`. Clicking a point gives the home
without a search: fetch `homes/<c>.json` and read index `k`.

## `canopy.pmtiles` (raster)

As v1 (PNG 256 px, colour #4F7A3A, alpha by height) but 8-bit palette PNGs and zooms **z11-15**
(over-zoom above 15; set the raster source `maxzoom` to 15). Pilot build: z12-16.

## `places.geojson`

As v1 (`place_id`, `name`, `kind` gas | grocery, `brand`, `address`), for the city bbox + ~5 km.

## `areas.geojson`, `all_areas.geojson`

As v1, plus `homes` (int, homes in the area). `built` = the area has homes. `areas.geojson` has full
geometry for every area touching the build bbox (the whole city), `all_areas.geojson` simplified.

## 3-D buildings

The basemap source `openmaptiles` (OpenFreeMap, OpenMapTiles schema) has a `building` layer at
z13-14 (over-zoomed above) with `render_height` and `render_min_height` (metres) and `hide_3d`.
Use a `fill-extrusion` layer on `source: "openmaptiles"`, `source-layer: "building"`, filter
`["!=", ["get", "hide_3d"], true]`, height `["get", "render_height"]`, base
`["get", "render_min_height"]`. This replaces `buildings.pmtiles` (dropped; it would have been
~100+ MB citywide).

## `meta.json`

As v1 plus `contract` (2), `extent`, `counts` {blocks, scored_blocks, entries, homes,
homes_with_route, poles, trees, gas, grocery}. `pilot_area` is null for the city build.
