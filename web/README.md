# Storm access map: web app

A plain static MapLibre GL JS site (no build step): `index.html`, `app.js`, `style.css`,
plus vendored libraries in `vendor/`. It reads the pipeline's gold files in `data/`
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
| `/` | Landing page: big address search, plus a link to a map of all Houston neighborhoods |
| `?fixtures=1` | Use `fixtures/` even if `data/` exists. Without it, the app uses `data/` and falls back to `fixtures/` automatically when `data/meta.json` is missing (a yellow "Fixture data" note is shown) |
| `?addr=<address id>` | Skip the landing page and start the story for that home |
| `?area=<area_id>` | Start the story for a scored neighborhood (no home) |
| `?view=free` / `?view=browse` | Open straight into the free map / the all-neighborhoods map |
| `?mode=exposure` | Free map colored by exposure instead of criticality |
| `?step=flood` | With `addr`/`area`: jump to a story step (`roads`, `buildings`, `flood`, `poles`, `trees`, `total`, `finale`, `end`) |
| `?flood=1` | Show the private MAAPNext flood polygons (see below) |

## What it shows

1. **Landing**: address search (type-ahead over `addresses.json`, entirely offline, no geocoder)
   and a small "browse a map of Houston neighborhoods" link (`all_areas.geojson`; scored areas in
   teal, click one to start its story).
2. **Story** (scroll; the wheel scrolls the story, the map can still be dragged with a mouse):
   your home in its neighborhood, then one layer per step: roads by criticality with your route
   out, buildings, flood zones, power poles, trees (each with a count card along the route out from
   `routes.json` `counts`), then roads by total exposure, then the finale: nearest gas, grocery and
   freeway on-ramp. The bottom-center **Skip** button jumps to the free map at any time; at the end it
   moves up and becomes **Export your field map as PDF**.
3. **Free map**: search, neighborhood picker, Criticality / Exposure toggle with legend, layer
   checkboxes, and a click popup on any street with the per-factor values (trees, flood, poles)
   and percentiles. Top-right (i) opens data sources and dates from `meta.json`.
4. **PDF**: `window.print()` with a print stylesheet: the map snapshot (house, exposure-colored roads,
   route, gas/grocery/freeway points) plus short directions, legend and safety footer, all on one
   Letter page. Choose "Save as PDF" in the print dialog.

**Route drawing** (`routes.json`, contract round 3): a short connector from the home marker to the
snapped point, then `first_leg`, then the driven whole blocks `blocks[0 .. n-2]`; the last element of
`blocks` is the exit block (the destination, not driven), and the exit is marked at `exit_lonlat`.
Block counts on the cards count the driven blocks plus the partial first block. The route looks the
same in every step: a dark casing (`#1f2933`) around a teal core (`#0e7c86`); only in the flood step
the core is orange (`#e66101`) so it stands apart from the blue flood coloring.

Wording follows `docs/ux-addendum.md`: exposure, "watch for", possible not certain. No road is
ever drawn as closed or impassable.

## The private flood flag

MAAPNext flood polygons are **not public**. The pipeline writes them to `web/private/flood.pmtiles`
(gitignored). The app only requests that file when the URL has `?flood=1`, and silently skips the
layer if the file is absent. `build_site.sh` never copies `web/private/` (and aborts if a flood file
sneaks into `site/`). Without the flag the flood step still shows the route's flood lengths and
advice from `routes.json` (derived numbers) and colors streets by their block flood exposure.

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
| `tools/vendor.sh` | Re-vendors the libraries: `bash web/tools/vendor.sh [maplibre-version] [pmtiles-version]` (uses `npm pack`) |
| `fixtures/` | Invented test data following `docs/contract.md` (incl. the "Additions") |
| `tools/make_fixtures.py` | Rebuilds the fixtures (`uv run python web/tools/make_fixtures.py`; needs `tippecanoe`); `--flood` also writes a fake `web/private/flood.pmtiles` if none exists |
| `serve.py` | Local static server with Range support |
| `build_site.sh` | Assembles `site/` for Pages |
| `data/` | Pipeline output (not written by the web app) |
| `private/` | Private flood tiles (never published) |

Tooling notes: tippecanoe v2.82 (built from source, `/usr/local/bin`) is only needed to rebuild
fixtures. The basemap is OpenFreeMap Positron (`tiles.openfreemap.org`, no key); if it cannot be
reached within 8 s the app falls back to a plain background and our layers still render.
