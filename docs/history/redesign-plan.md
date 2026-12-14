# Plan: "Houston Post-Storm Route Planner" — brand, story, map and PDF redesign (one batch)

## Context
The Lindale Park pilot works and passed review, but Thomas finds it vanilla and unrefined: no coherent
brand, a boring basemap, jarring colors (purple roads, dark-green route blob, orange exposure), a weak
first card, hazards that are hard to see, a free map that is hard to navigate without an address, and
places that are wrong (corner stores as "groceries"). This batch gives the app one calm, methodical
"planning workshop" identity and makes the hazards themselves visible, so people use it to plan and
think, not as a single source of truth. Built in one pass, then reviewed (producer/reviewer loop,
REVIEW.md) and republished (Pages + preview).

## Thomas's choices (2026-12-13)
- 3D: **pitched 3D** (MapLibre, no new services): tilted view with extruded buildings and canopy, camera
  looking from the home toward the freeway, fly-along at start and route summary; hazard steps flat.
- Floodplain: **publish the MAAPNext zone areas on the public site** (Thomas's decision while HCFCD terms are
  pending; logged in DECISIONS.md with the date and that it reverses the earlier "never public" rule).
  Changes: flood tiles move from `web/private/` to `web/data/flood.pmtiles`; `build_site.sh` stops refusing
  them; the `?flood=1` flag goes away; README/STATUS privacy text rewritten; info panel credits HCFCD MAAPNext
  with "terms pending". The cached bronze stays out of git as before. Easy to reverse: one gold flag
  (`PUBLISH_FLOOD_POLYGONS`) moves the file back to `web/private/`.
- Look: **Drafting table** — ground #F4ECDD warm paper, ink #3B2A20 coffee, accent #D9A62E ochre,
  pencil #8A8175; headings Fraunces 600, text Work Sans 400 (self-hosted); exposure ramp sage #9DB38A /
  ochre #D9A62E / brick #A6432D (checked for colorblind separation and contrast on paper); route = 3 px
  coffee line with soft amber glow under the hazard coloring; coffee house icon for home.
  Flood zone colors chosen to sit in this palette yet differ from the exposure ramp (e.g. floodway deep
  oxblood, 100-yr red-brick hatch-free fill, 500-yr gold, Community pale ochre), validated the same way.

## 1. Brand and look (whole app, basemap, PDF)
- Name: "Houston Post-Storm Route Planner" (eyebrow, <title>, PDF header, README).
- Vibe: calm, pensive planning desk — warm paper ground, coffee-brown ink, a yellow/ochre accent,
  pencil-gray secondary. One palette, one display face + one text face, self-hosted (woff2 from
  @fontsource via npm, no CDN). Drafting table, see above.
- Basemap: our own style JSON derived from OpenFreeMap positron/OSM-liberty tiles (same free tiles, no key),
  recolored to the palette: paper land, muted water, soft parks, quiet road casings, labels in the brand
  text face. Glyphs: build PBF glyph ranges for the chosen font (font-maker/build_pbf_glyphs) and host them
  in web/fonts/ so map labels match the UI.
- Map symbology:
  - Home: house-shaped icon (SVG → map image), not a dot.
  - Route out: thin line with a soft glow (blurred wide line underneath), drawn *below* the exposure/hazard
    coloring so the street colors stay visible.
  - Gas vs grocery: distinct icon shapes + colors (pump vs basket), both in palette.
  - Remove the freeway on-ramp point symbol; the route's end gets a small arrow/label "To I-610" instead.
  - Legends are scale-aware: an item is listed only when its layer is visible at the current zoom.
- New exposure ramp (replaces light→dark orange): a 3-step low/moderate/high ramp that reads on the new
  paper basemap and is colorblind-safe (validated with the dataviz skill's checker); same ramp in PDF.

## 2. Landing and search
- Eyebrow "HOUSTON POST-STORM ROUTE PLANNER"; title "What's between you and your route out after a storm?";
  subtitle "Enter a home address to find your route out of a neighborhood and what hazards to be aware of.";
  secondary button "Or browse the map and select a home".
- Browse now opens the map at the built area (Lindale Park) with home points clickable; clicking a home
  starts the same story as a search. The all-neighborhoods picker and the "pick a neighborhood" path are removed.

## 3. Story (steps and cards)
Order: Starting point → Flood → Poles → Trees → Total exposure → Finale (places) → Free map.
- Card 1 eyebrow "STARTING POINT", title = the address, body: "Here is your starting point in the
  neighborhood. Scroll or swipe to view potential hazards along your way out of the neighborhood after a
  storm. Become familiar with your route before the next one hits."
- Remove the Buildings/"Your neighbors" card (buildings stay as quiet basemap context; shown in 3D, see section 6).
- Flood step: street pieces colored by the zone they pass through (e.g. Extreme/floodway deep red,
  100-yr red, 500-yr gold, Community a muted ochre/brown; final colors from the palette), not blue shades;
  plus the MAAPNext zone areas themselves drawn softly in the same zone colors (public, per Thomas).
- Poles step: keep highlighted pole dots along the route; wording "utility poles" (Mapillary can't tell
  power from phone/cable poles); keep "Downed lines may be live. Stay well back and report them to CenterPoint."
- Trees step: show the canopy height raster softly in green in the background, plus the counted trees
  along the route as points.
- Total exposure step comes before road hierarchy anywhere both appear.
- Keep the route summary card ("this is the distance of your route out and what to watch for").

## 4. Places (pipeline)
- Gas: the 3 nearest gas stations per home (was 1).
- Grocery: full-size supermarkets only, matched on Overture brand/name (H-E-B, Kroger, Walmart Supercenter/
  Neighborhood Market, Fiesta, Aldi, Food Town, Sellers Bros, Sprouts, Whole Foods, Randalls, Trader Joe's,
  Target w/ groceries); list kept in `pipeline/config/grocery_brands.csv` so Thomas can edit it.
  Nearest 1 (or 2) per home. Search radius widened since big stores are farther away.
- Remove on-ramp from the finale symbology (the route end already shows the freeway).

## 5. Free map, controls, PDF, info
- Rename "criticality" → "road hierarchy" in every UI string, legend, PDF and docs (data field `crit_rank`
  unchanged; contract documents the label).
- Replace the Layers checkbox panel with one segmented control: Total exposure (default) · Flood · Trees ·
  Utility poles · Road hierarchy. Each shows that factor's street coloring plus its own source layer
  (flood areas / canopy raster / pole dots).
- Floating bubble buttons bottom-center: "Start over" (back to the landing search, clears the home) next to
  "Export your field map as PDF". Remove the hidden "Replay the story" link.
- Without an address the free map shows "Click a home to plan its route out" and clickable home points.
- PDF field map: palette + fonts of the app; route as glow under hazard coloring; flood zone areas,
  canopy raster tint and pole dots along the route; house icon; 3 gas + grocery icons; directions list.
  Still one Letter page, no sources panel.
- Info panel: restyled; keep sources, dates, "exposure, not a prediction", different-years note; add
  "road hierarchy" explanation and Mapillary credit.

## 6. 3D scene (pitched 3D, chosen)
MapLibre pitched 3D: extruded Overture buildings (height, else levels × 3.5 m, else ~6 m) in paper tones;
canopy as soft green drape (raster) with tall crowns optionally extruded; camera ~60° pitch, bearing from the
home toward the route's exit at "Starting point", animated fly-along the route at the route summary;
hazard steps ease back to near-flat so street colors read; reduced-motion users get static 2D views.
PDF stays 2D. Buildings tiles gain a `height_m` field.

## 7. Queued fixes
- Phone "Map key" first row hidden until scroll; sort keys/features for byte-stable reruns.

## Data and pipeline changes
- `pipeline/silver_routes.py` / `gold.py`: gas top-3, supermarket filter, per-route flood pieces as lines
  (`web/data/route_flood.geojson` or a `flood_pieces` layer in roads.pmtiles: block pieces with `zone`).
- Canopy raster → `web/data/canopy.pmtiles` (PNG raster tiles, z12–16, green alpha ramp; CC BY 4.0 credit).
- Counted trees along routes → `web/data/route_trees.geojson`.
- `docs/contract.md` updated; preview builder (`web/tools/build_artifact_preview.py`) extended to raster tiles.

## Files
- `web/index.html`, `web/app.js`, `web/style.css`, new `web/basemap/style.json`, `web/fonts/` (woff2 + glyph PBFs),
  `web/icons/` (house, pump, basket SVG).
- `pipeline/silver_routes.py`, `pipeline/gold.py`, new `pipeline/config/grocery_brands.csv`, canopy tiling step.
- `docs/contract.md`, `README.md`, `web/README.md`, `DECISIONS.md`, `STATUS.md`.

## Execution
Producer agent (pipeline) and producer agent (web) in parallel against the updated contract; separate
reviewer agent checks against `docs/ux-addendum.md` + this plan (screenshots desktop + iPhone 13, card
numbers vs data, PDF one page, privacy, 0 console errors); loop until PASS; log rounds in REVIEW.md.

## Verification
- `bash pipeline/run.sh --skip-bronze` exits 0; route checks PASS; routes unchanged (851/851).
- `uv run python web/serve.py`: full walk for 3 homes desktop + phone; visual check of palette, house icon,
  glow route under hazard colors, flood street colors by zone, canopy raster, 3 gas + supermarket icons,
  scale-aware legend, Start over + PDF bubbles, browse → click a home.
- `bash web/build_site.sh` (site < 1 GB; flood.pmtiles now included by decision; no fixtures) → push gh-pages;
  rebuild + republish preview.
- Visual sign-off: reviewer screenshots compared against the Drafting table spec above (palette hex values,
  fonts loaded, no purple/orange left), plus colorblind check of the exposure and flood ramps.
