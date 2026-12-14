# Houston Post-Storm Route Planner: web app

A plain static MapLibre GL JS site (no build step): `index.html`, `app.js`, `style.css`,
plus vendored libraries in `vendor/`, the basemap style in `basemap/`, fonts in `fonts/` and map icons in `icons/`. It reads the pipeline's
citywide gold files in `data/` (contract v2: `docs/contract.md` "v2 citywide"), or the small test cut in `fixtures/`.

## Open it locally (one command)

```bash
uv run python web/serve.py        # then open http://localhost:8000/
```

`serve.py` is standard-library only (so `python3 web/serve.py` works too) and supports HTTP
Range requests, which PMTiles needs (Python's `http.server` does not). Options:
`uv run python web/serve.py 8080` (other port), `--bind 0.0.0.0`, `--site` (serve the built `site/`).

Opening `index.html` straight from disk (`file://`) does not work: browsers block module
scripts and range requests there.

### URL options

| URL | What it does |
|---|---|
| `/` | Landing page: "What's between you and your route out after a storm?", address search, and "Or browse the map and select a home" |
| `?fixtures=1` | Use `fixtures/` even if `data/` exists. Without it, the app uses `data/` and falls back to `fixtures/` automatically when `data/meta.json` is missing (a "Test data" note is shown) |
| `?addr=<label>[&zip=<ZIP>]` | Skip the landing page and start the story for that home, e.g. `?addr=502 Avenue of Oaks Street`. Labels, not ids: block and home ids change with every build |
| `?view=free` | Open straight into the free map (the whole city; homes are clickable from zoom 15) |
| `?mode=flood` | Free map mode: `exposure` (default), `flood`, `trees`, `poles`, `hierarchy` |
| `?step=flood` | With `addr`: jump to a story step (`start`, `route`, `flood`, `poles`, `trees`, `total`, `finale`, `end`) |

## What it shows (docs/history/redesign-plan.md)

1. **Landing**: address search over every Houston home (no geocoder): house number and street in any
   order; street names come from `search.json`, then only the homes shards whose number range fits are
   fetched (at most 6 per query, cached; D154). Without a number it suggests streets. Spaced house
   numbers ("2407 B") are one number, and road numbers (FM 1960, I 45, Loop 610) are part of the street
   (D183, D186). "Or browse the map and select a home" opens the free map on the whole city; homes are drawn and clickable from zoom 15
   ("Zoom in to click a home"; a click away from the streets below zoom 15 zooms in there; D156).
2. **Story** (scroll or swipe; the wheel scrolls the story): Starting point (55-degree 3D view from the
   home toward the route end) → your route out (fly-along once, then a tilted view of the whole route, fitted above the card on phones) →
   flood (street pieces colored by flood zone over soft zone areas) → utility poles (poles within reach
   of the route highlighted) → trees (canopy raster plus the counted trees as dots) → total exposure →
   fuel and food (3 nearest gas stations, 2 nearest supermarkets) → explore. Hazard steps use a low
   camera (pitch 20). Cards fade in with how much of them is on screen, and the map cross-fades from one
   step's layers to the next with the same scroll progress (D126). `prefers-reduced-motion` keeps the
   tilt but drops all animation (camera jumps, no fly-along; D125). **Skip** jumps to the free map.
3. **Free map**: segmented control Total exposure · Flood · Trees · Utility poles · Road hierarchy, a
   scale-aware legend (an item is listed only when its layer is drawn at the current zoom), clickable
   homes, address search, and a popup on any street with flood, trees and poles and their percentiles.
   Bottom-center bubbles: **Start over** and **Export your field map as PDF**. Top-right (i): how to read
   the map, data sources and dates, credits.
4. **PDF**: `window.print()` with a print stylesheet: one Letter page, flat map snapshot (exposure-colored
   streets, flood zone areas, canopy tint, poles within reach of the route, house, route, route end, gas and
   supermarkets) plus "On your way out" metrics (route length, length per flood zone, poles, trees, nearest
   gas and supermarket), a capped turn list, a two-row legend of what the page shows, and the safety footer (D127, D128).

**Look** ("Drafting table"): paper `#F4ECDD`, coffee `#3B2A20`, ochre `#D9A62E`, pencil `#8A8175`;
Fraunces 600 headings and Work Sans text, self-hosted. The basemap is our own style
(`basemap/style.json`) on OpenFreeMap vector tiles, recolored, with Work Sans map labels from
self-hosted glyph PBFs (`fonts/glyphs/`). Exposure ramp sage / ochre / brick; flood zones aubergine
`#732B5B` (floodway) / vermilion brick-red `#D43125` (100-year) / mustard-gold `#DFC662` (500-year) /
taupe-tan `#9C907C` (community): at least 12 dE00 apart from each other and 15 from the route line under
every simulated color-vision deficiency. Flood and exposure colors are never shown in the same view
(separate steps, modes and legends; the PDF shows flood only as soft areas under exposure streets), so
flood vs exposure only needs 8 dE00 (normal vision). Colored street lines have a thin dark edge for contrast on paper.
Colors, cross pairs and contrast are checked with `tools/check_colors.py` (also under simulated
color-vision deficiencies).

**Data loading** (D151): first paint needs only `meta.json` and `index.json` (47 KB) plus tiles;
`search.json` and `all_areas.geojson` load right after; `places.geojson` and the block/homes shards
only when a home is chosen. Shards are cached for the session; the app never fetches all of them.

**Route** (contract v2 "Route", D152): the browser walks next hops from the home's block through the
block shards (`walkRoute`), fetching each shard once, and builds the route line, the card counts
(flood feet per zone, poles, trees, exposure levels), the PDF directions and the counted pole and tree
dots from that walk, not from rendered tiles. Homes with no route in the map data get an honest card
(no drivable street within 600 ft, or a street that does not connect to a freeway entry; D158); homes
already on a freeway entry say so. The nearest 3 gas stations and 2 supermarkets are computed in the
browser, straight line (D161). 3D buildings come from the basemap's own `building` layer (D157).

**Route drawing**: a short connector from the home to the snapped point, the first leg, then the
driven blocks; the exit block itself is not drawn. The route is a 3 px coffee line over a soft glow
drawn *below* the street colors as a soft pale-honey halo `#F5D9A0` (at least 10 dE00 from the paper
and from the ochre "moderate" streets), so hazard colors stay visible; the end gets an arrow and "To I-610",
placed in a small paper box on the side with the fewest streets and places under it.

Wording follows `docs/history/ux-addendum.md`: exposure, "watch for", possible not certain. No road is
ever drawn as closed or impassable.

## Flood polygons are public

Since 2026-12-13 (a project decision while HCFCD terms are pending) the pipeline writes `data/flood.pmtiles`
and `data/flood_pieces.pmtiles`, and the app always shows them in the flood step and mode. The old
`?flood=1` flag is gone. `build_site.sh` still never copies `web/private/`.

## Publish to GitHub Pages

The site is a static folder; nothing is re-pulled in CI and nothing is scheduled.

```bash
bash web/build_site.sh            # assembles site/ (excludes web/private, web/fixtures, tools), checks the v2 files and the 100 MB file limit, prints sizes
uv run python web/serve.py --site # optional: check the built site locally
```

`site/` is gitignored. To publish:

```bash
bash web/build_site.sh && bash web/publish_pages.sh
```

`publish_pages.sh` pushes `site/` to the `gh-pages` branch as one fresh commit, replacing that
branch's history (owner decision D139), so old copies of the site don't pile up in the repo. The app
data (`web/data/`) is never committed to `main`. GitHub Pages serves the `gh-pages` branch
(Settings > Pages > Deploy from a branch, `gh-pages`, `/`). There is no scheduled rebuild: the site is
a snapshot.

## Files

| Path | What |
|---|---|
| `index.html`, `app.js`, `style.css` | The app (ES module, no build) |
| `vendor/` | MapLibre GL JS 6.22.0 and PMTiles 4.5.0 from npm; versions and sha256 in `vendor/VERSIONS.txt` |
| `basemap/style.json` | Our basemap style: OpenFreeMap Positron layers recolored to the palette, Work Sans labels |
| `fonts/` | Fraunces 600 and Work Sans 400/600 woff2 (@fontsource, OFL) and SDF glyph PBFs for map labels; `fonts/VERSIONS.txt` |
| `icons/` | House, gas pump, supermarket basket and route-end arrow (SVG) |
| `tools/vendor.sh` | Re-vendors the libraries: `bash web/tools/vendor.sh [maplibre-version] [pmtiles-version]` (uses `npm pack`) |
| `tools/fonts.sh` | Re-vendors the fonts and rebuilds the glyphs (`npm pack`, fonttools via uv, `build_pbf_glyphs` from crates.io) |
| `tools/make_basemap.py` | Rebuilds `basemap/style.json` from the OpenFreeMap Positron style (`uv run python web/tools/make_basemap.py`) |
| `tools/check_colors.py` | Color-vision check of the ramps (CVD simulation + CIEDE2000): `uv run python web/tools/check_colors.py` |
| `fixtures/` | Test data: a v2 cut of the city build around Lindale Park (grid cell 17_12, its routes' block shards trimmed to the blocks used, tiles z12+; D162) |
| `tools/cut_v2.py` | Cuts a v2 data folder out of a city build: `uv run python web/tools/cut_v2.py web/data web/fixtures --fixture --tiles-min-zoom 12` rebuilds the fixtures |
| `tools/build_artifact_preview.py` | Preview copy for hosts without `.pmtiles` support (tiles as base64 JSON, vector and raster); holds a Lindale Park cut of the city build so it fits one publish (64 MiB, 256 files; D163) |
| `serve.py` | Local static server with Range support |
| `build_site.sh` | Assembles `site/` for Pages |
| `data/` | Pipeline output (not written by the web app) |
| `private/` | Private pipeline files (never published) |

Tooling notes: if OpenFreeMap tiles cannot be
reached within 8 s the app falls back to a plain paper background; our layers and labels still render.
