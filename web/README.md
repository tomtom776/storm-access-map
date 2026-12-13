# Houston Post-Storm Route Planner: web app

A plain static MapLibre GL JS site (no build step): `index.html`, `app.js`, `style.css`,
plus vendored libraries in `vendor/`, the basemap style in `basemap/`, fonts in `fonts/` and map icons in `icons/`. It reads the pipeline's gold files in `data/`
(see `docs/contract.md`), or small invented fixtures in `fixtures/` until those exist.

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
| `?fixtures=1` | Use `fixtures/` even if `data/` exists. Without it, the app uses `data/` and falls back to `fixtures/` automatically when `data/meta.json` is missing (a "Fixture data" note is shown) |
| `?addr=<address id>` | Skip the landing page and start the story for that home |
| `?view=free` | Open straight into the free map (Lindale Park, clickable homes) |
| `?mode=flood` | Free map mode: `exposure` (default), `flood`, `trees`, `poles`, `hierarchy` |
| `?step=flood` | With `addr`: jump to a story step (`start`, `route`, `flood`, `poles`, `trees`, `total`, `finale`, `end`) |

## What it shows (docs/redesign-plan.md)

1. **Landing**: address search (type-ahead over `addresses.json`, offline, no geocoder) and
   "Or browse the map and select a home" (free map at Lindale Park; click a home dot to plan its route out).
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

**Route drawing** (`routes.json`, contract round 3): a short connector from the home to the snapped
point, then `first_leg`, then the driven whole blocks `blocks[0 .. n-2]`; the last element of `blocks`
is the exit block (the destination, not driven). The route is a 3 px coffee line over a soft glow
drawn *below* the street colors as a soft pale-honey halo `#F5D9A0` (at least 10 dE00 from the paper
and from the ochre "moderate" streets), so hazard colors stay visible; the end gets an arrow and "To I-610",
placed in a small paper box on the side with the fewest streets and places under it.

Wording follows `docs/ux-addendum.md`: exposure, "watch for", possible not certain. No road is
ever drawn as closed or impassable.

## Flood polygons are public

Since 2026-12-13 (a project decision while HCFCD terms are pending) the pipeline writes `data/flood.pmtiles`
and `data/flood_pieces.pmtiles`, and the app always shows them in the flood step and mode. The old
`?flood=1` flag is gone. `build_site.sh` still never copies `web/private/`.

## Publish to GitHub Pages

The site is a static folder; nothing is re-pulled in CI and nothing is scheduled.

```bash
bash web/build_site.sh            # assembles site/ (excludes web/private, web/fixtures, tools) and prints its size
uv run python web/serve.py --site # optional: check the built site locally
```

`site/` is gitignored. Two ways to publish (pick one; nothing here pushes for you):

**A. `gh-pages` branch** (simplest)

```bash
bash web/build_site.sh
git worktree add --orphan -b gh-pages /tmp/gh-pages   # first time only (git >= 2.42)
rsync -a --delete --exclude .git site/ /tmp/gh-pages/
cd /tmp/gh-pages && git add -A && git commit -m "Publish site" && git push origin gh-pages
```

Then in GitHub: Settings > Pages > Source: "Deploy from a branch", branch `gh-pages`, folder `/`.

**B. Pages Actions artifact** (manual trigger only): commit `web/data/` (the gold files; each < 100 MB),
then add `.github/workflows/pages.yml`:

```yaml
name: pages
on: workflow_dispatch          # manual only: no schedule, no data re-pull
permissions: { contents: read, pages: write, id-token: write }
jobs:
  deploy:
    runs-on: ubuntu-latest
    environment: { name: github-pages }
    steps:
      - uses: actions/checkout@v4
      - run: bash web/build_site.sh
      - uses: actions/upload-pages-artifact@v3
        with: { path: site }
      - uses: actions/deploy-pages@v4
```

and set Settings > Pages > Source: "GitHub Actions". Note the root `.gitignore` line `data/` also
matched `web/data/`; a `!web/data/` exception was added so the gold files can be committed.

GitHub Pages serves HTTP Range requests, so PMTiles work there as-is.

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
| `fixtures/` | Invented test data following `docs/contract.md` (incl. "Redesign changes") |
| `tools/make_fixtures.py` | Rebuilds the fixtures (`uv run --with pillow --with pmtiles python web/tools/make_fixtures.py`; needs `tippecanoe`) |
| `tools/build_artifact_preview.py` | Preview copy for hosts without `.pmtiles` support (tiles as base64 JSON, vector and raster) |
| `serve.py` | Local static server with Range support |
| `build_site.sh` | Assembles `site/` for Pages |
| `data/` | Pipeline output (not written by the web app) |
| `private/` | Private pipeline files (never published) |

Tooling notes: tippecanoe v2.82 is only needed to rebuild fixtures. If OpenFreeMap tiles cannot be
reached within 8 s the app falls back to a plain paper background; our layers and labels still render.
