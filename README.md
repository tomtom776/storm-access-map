# Houston Post-Storm Route Planner

**What's between you and your route out after a storm?**

Enter a Houston home address and the map walks you along that home's route out of the neighborhood to
the nearest freeway entry, one hazard at a time: flood zones, utility poles and trees along the way.
Then it shows the nearest gas stations and supermarkets, and gives you a one-page field map to print.

**Open the app: <https://tomtom776.github.io/storm-access-map/>**

It covers the whole City of Houston: about 620,000 homes, 99.8% of them with a route out. It is a
planning aid, not a live map. Hazards are things that *could* be in your way, and the map never
marks a road closed or tells you to drive through water.

Created by [Thomas Quintero](https://www.thomasrquintero.com) as a GIS capstone.

## How it works

![Technology stack: data sources, the Python/DuckDB pipeline, GitHub Pages hosting and the MapLibre app in the browser](docs/tech-stack.svg)

1. **Roads, addresses and places** come from Overture Maps. Every street is cut into blocks between
   intersections.
2. **Each block is scored** for flood (HCFCD MAAPNext flood hazard zones), falling trees (Meta/WRI
   canopy height) and utility poles (Mapillary street-imagery detections). Scores are ranked across
   the city into low, moderate and high exposure.
3. **Routes:** one pass over the whole road network finds, for every block, the next block toward the
   nearest freeway entry (an on-ramp or frontage road), by travel time with one-way streets respected.
   Hazards never change the route.
4. **The app** follows those "next block" links in your browser to draw your route and count what is
   along it. The data is static files (PMTiles and small JSON pieces), so the site needs no server.

The data is a snapshot (Overture release 2026-11-18). Layers come from different years: canopy 2019,
utility poles mostly 2012-2015, MAAPNext current at download.

## Run it yourself

You need [uv](https://docs.astral.sh/uv/) and [tippecanoe](https://github.com/felt/tippecanoe) 2.x.

```bash
bash pipeline/run.sh            # download, process and write the app data to web/data (first run ~1 hour)
uv run python web/serve.py      # open http://localhost:8000/
```

More detail: [`pipeline/README.md`](pipeline/README.md) (data steps, options, timings) and
[`web/README.md`](web/README.md) (app, site build and publishing).

## What's in this repo

| Folder | Contents |
|---|---|
| `pipeline/` | The data pipeline (Python, DuckDB): raw downloads → scored blocks → app data. Editable lists in `pipeline/config/` (store brands, exclusions, boulevards, feeder exceptions) |
| `web/` | The map app (MapLibre GL JS), its build and publish scripts |
| `datasets/` | Inputs that can't be re-downloaded without a key: Mapillary utility poles and super neighborhood boundaries |
| `docs/` | The data contract the app reads ([`contract.md`](docs/contract.md)), every design decision ([`DECISIONS.md`](docs/DECISIONS.md)), every review round ([`REVIEW.md`](docs/REVIEW.md)), and the original specs in `docs/history/` |

The app data itself is not stored on `main`; it is published with the site on the `gh-pages` branch.

## Data sources

- [Overture Maps](https://overturemaps.org): roads, addresses, gas stations and supermarkets (release 2026-11-18)
- [HCFCD MAAPNext](https://www.maapnext.org): flood hazard zones. Published here while HCFCD's terms for a public copy are pending
- [Meta / World Resources Institute canopy height v2](https://registry.opendata.aws/dataforgood-fb-forests/): tree heights (CC BY 4.0)
- [Mapillary](https://www.mapillary.com): utility pole detections from street imagery (CC BY-SA)
- City of Houston GIS (ArcGIS feature services): civic clubs and super neighborhoods
- [OpenFreeMap](https://openfreemap.org) / OpenStreetMap: basemap and 3D buildings

## Lessons learned

### While scoping
- **Overture's neighborhood divisions were too coarse** (Woodland Heights isn't one), so neighborhoods
  come from the City of Houston's 470 civic clubs, with the 88 super neighborhoods as the fallback.
- **Overture had no power poles in the Lindale Park pilot area**, so poles come from Mapillary
  street-imagery detections. Mapillary can't tell power poles from phone or cable poles, so the app says "utility poles".
- **MAAPNext only serves map tiles**: 4 zone classes, no depth or velocity, no download. The pipeline
  rebuilds smoothed zone polygons from about 48,000 high-zoom tiles.
- **TxDOT traffic counts only cover state roads**, so road hierarchy comes from Overture road class.
- **Raw county lidar was too costly to process**, so trees come from the Meta/WRI canopy height map.
- **The tool never marks a road closed.** Hazards are things to watch for; the person decides.

### Data processing and tech stack
- **Pre-computing a route per home doesn't scale.** At 620,000 homes the per-home files would pass the
  1 GB site limit. Storing one "next block toward the freeway" per block (one shortest-path pass from
  every freeway entry at once) and letting the browser follow it cut the city to about 275 MB.
- **Find freeway entries from the road data, not from names.** A name rule missed the Beltway 8 feeders
  ("Sam Houston *Parkway*" next to the "Sam Houston *Tollway*") and lengthened about 85,000 routes.
  Geometry (one-way, parallel, close to the mainline) plus name stems fixed it.
- **The road network must reach past the city.** With only 3 km of margin, Huffman homes were routed
  16 miles to US-90 because the closer Grand Parkway ramps sat just outside the box. A 10 km margin
  gives the same routes as 20 km.
- **DuckDB handles a whole city on a laptop-sized machine**, if memory is capped and big spatial joins
  run in chunks. Without the cap, two steps ran out of memory.
- **Small format details break joins.** Two sources tagged the same lon/lat coordinates differently
  (EPSG:4326 vs OGC:CRS84) and would not union until the tag was stripped; the pilot's canopy grid sat
  half a pixel off and shifted tree counts.
- **Overture place categories are noisy.** "Gas station" included a refinery, an industrial supplier and
  ATMs; "supermarket" included warehouses and offices. Brand lists plus editable exclusion lists fixed it.
- **Static hosting goes a long way.** PMTiles with HTTP range requests, small JSON shards fetched on
  demand, vendored libraries and self-hosted fonts: no server, no API keys, no CDN.
- **Byte-stable outputs make reruns reviewable.** If a rerun changes a file, something really changed.
- **Accessibility settings need care.** "Reduce motion" was first treated as "no 3D tilt", so many
  phones saw a flat map; it now means "no animation" and keeps the tilt.
- **A separate reviewer catches real bugs.** Every milestone was checked by a reviewer that had not seen
  how it was built (logged in `docs/REVIEW.md`). It caught the missed Beltway feeders, the Huffman
  routes, and 7,600 addresses like "2407 B Anita St" that search couldn't find.

## Future improvements

- **Road hierarchy by use:** count how many homes' routes cross each block, so shared collector streets
  rank above side streets of the same class. The next-block data now makes this cheap.
- **Trees:** a tree-by-tree canopy from the 2024 Houston lidar with a published individual-tree
  detection method, then rerun the fall-reach counts.
- **Poles:** flag poles that already lean (for example from street imagery) and weight them higher;
  add newer pole detections, since most are from 2012-2015.
- **Validation:** compare exposure scores with City of Houston 311 downed-tree and debris reports and
  Houston TranStar high-water reports.
- **Feeder roads:** check the frontage-road rule on the ground. Two roads are handled by an explicit
  list (`pipeline/config/feeder_exceptions.csv`); others may exist.
- **Refresh:** a scheduled rebuild when Overture or MAAPNext updates. Today it is a one-time snapshot
  with source dates in the info panel.

## Still open

- Are the flood weights (floodway 3, 100-year 2, 500-year and community 1) right?
- How complete and current is Houston's pole coverage? Mapillary gives about 287,000 poles citywide,
  mostly last seen 2012-2015; OpenStreetMap poles were not added.
- Does HCFCD allow a public copy of MAAPNext? The zones are published while that answer is pending; one
  setting (`PUBLISH_FLOOD_POLYGONS` in `pipeline/common.py`) takes them off the site.
