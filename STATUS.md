# Status (2026-12-13)

**Houston Post-Storm Route Planner**, the Lindale Park pilot. The pipeline and the redesigned app are
built and reviewed by separate reviewer agents. Every round is in `REVIEW.md`, every default in
`DECISIONS.md` (D1–D118), and the approved redesign in `docs/redesign-plan.md`.

## Open it
```bash
uv run python web/serve.py          # http://localhost:8000/
bash pipeline/run.sh --skip-bronze   # rebuild from cached downloads (~1 min); without the flag, a full re-download (~5 min)
```
- Live site: GitHub Pages from the `gh-pages` branch (`https://tomtom776.github.io/storm-access-map/` once Pages is on).
- Republish: `bash web/build_site.sh`, then copy `site/` to `gh-pages`. Steps are in `web/README.md`.

## What it does
- **Landing:** "What's between you and your route out after a storm?" Search an address, or browse the map and click a home.
- **Story:**
  1. Starting point, a 3D view from the home toward the freeway.
  2. Route summary.
  3. Flood: street pieces colored by MAAPNext zone, over the zone areas.
  4. Utility poles: exactly the poles counted along the route.
  5. Trees: the canopy height layer, with the trees counted along the route.
  6. Total exposure.
  7. Fuel and food: the 3 nearest gas stations and the 2 nearest supermarkets.
  8. Free map.
- **Free map:** switch between Total exposure, Flood, Trees, Utility poles and Road hierarchy. "Start over" and
  "Export your field map as PDF" buttons. The PDF is one Letter page.
- **Look:** "Drafting table" style: warm paper, coffee ink, an ochre accent, Fraunces and Work Sans (self-hosted), and a
  recolored OpenFreeMap basemap. The flood and exposure colors are checked for colorblind separation (`web/tools/check_colors.py`).
- **Data:**
  - 15,644 scored blocks, and 851 homes, each with one route to an I-45 or I-610 feeder.
  - Per route (median): 23 utility poles, 13 trees.
  - Places: 278 gas stations (deduplicated, named by brand) and 38 full-size supermarkets across 12 brands.
  - Site size is 38 MB.

## Decisions the project owner made
- **MAAPNext flood polygons are public** while HCFCD terms are pending (D85). To pull them back, set
  `PUBLISH_FLOOD_POLYGONS = False` in `pipeline/common.py` and re-run.
- **Mapillary poles** (PR #1) are used city-wide, clipped to the scoring box (D84). They are mostly last seen in 2012 or 2015 and
  can't tell power poles from phone or cable poles. The app says so.

## Still needs the owner
1. **Boulevards:** Avenue of Oaks and Lindale St are single two-way lines in Overture, so they rank as side
   streets. List boulevards in `pipeline/config/boulevards.csv`. Lindale St needs `cc-639`, North Lindale.
2. **Editable place lists:** `pipeline/config/grocery_brands.csv`, `gas_brands.csv`, `gas_exclude.csv`,
   `places_exclude.csv`.
3. **Pages:** turn it on in Settings > Pages, using the `gh-pages` branch.
4. **Stale branches:** `wip/web-redesign` (a work-in-progress backup) and `houston-utility-poles` (merged) can be
   deleted. This session can't delete branches.

## Known limits
- Percentiles rank blocks within the box around Lindale Park (~6 × 8 km), not the whole city (D5).
- The layers come from different years: canopy 2019, Overture 2026, poles mostly 2012/2015, MAAPNext current.
- Only Lindale Park is scored.
- The basemap's tiles and sprite come from OpenFreeMap. If they're blocked, the app falls back to a plain paper background.
- Out of scope as agreed: homes-per-block counts, data validation, scheduled refresh.
