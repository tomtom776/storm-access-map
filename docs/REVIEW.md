# Review log

Every review round, in order. The reviewer is a separate agent that has not seen the producer's reasoning; it checks each milestone against `docs/design.md` and `docs/ux-spec.md` (or `docs/brief.md` until those exist), runs the code, and inspects outputs.


## Round 1 — Milestone 1 (pipeline) — 2026-12-12

Reviewer: independent agent (did not see the producer's reasoning). Scope: `pipeline/`, `data/`, `web/data/`, `web/private/`; the rest of `web/` is out of scope.

### What was checked
- Tooling: `pyproject.toml` + `uv.lock` (`uv lock --check` OK), no requirements.txt/conda; one entry command `bash pipeline/run.sh`; bronze cache + `--skip-bronze`; `git log --all` for committed `data/`, `web/private/`, `site/`, `.env` (none); `git log -p` grep for token/secret/key (only the anonymous-S3 `SECRET ''` and the Mapillary header code; no real secrets); Mapillary token read only from `MAPILLARY_TOKEN`, sent in a header.
- Ran `bash pipeline/run.sh --skip-bronze`: exit 0, 47.4 s wall.
- Read every pipeline module. Inspected bronze/silver/gold with DuckDB, geopandas, shapely; read PMTiles headers and metadata bytes directly.
- Independent recomputes: percentiles and total for a 300-block sample; flood exposure with polygon-priority differencing for all 20,678 blocks; route lengths, tree and pole counts for 2 routes; route connectivity and one-way legality for all 176 routes; smallest-area assignment for all 851 homes; snap street vs address street.
- Rendered `/tmp/claude-0/s/261542117081/scratchpad/review_m1_crit.png` (blocks by crit_rank) and `/tmp/claude-0/s/261542117081/scratchpad/review_m1_level.png` (blocks by total_level), with the route for 101 Avenue of Oaks overlaid, and looked at both.

### Results
- Medallion: bronze GeoParquet for Overture segments/connectors/addresses/buildings/places/poles, COH civic clubs (470) and super neighborhoods (88); canopy and MAAPNext mosaic cached as GeoTIFF. MAAPNext is ONE smoothed polygon GeoParquet (`data/bronze/flood_maapnext.parquet`, 4,481 polygons, level 9 / 1 m, 1,368 tiles). `gold.py` builds `web/private/flood.pmtiles` from that same file (tippecanoe adds only its usual tile simplification, `--simplification=2`, about 0.3 m at z16). Silver scoring is DuckDB spatial SQL (canopy raster work in rasterio and the Dijkstra in Python, which is reasonable).
- PMTiles (v3, MVT): `roads.pmtiles` layer `blocks`, z10-16, bounds -95.4108,29.7627,-95.3185,29.8746, every contract field present plus `highway`, `is_target`. `buildings.pmtiles` layer `buildings`, z13-16, fields `building_id`, `height`. `web/private/flood.pmtiles` layer `flood`, z10-16, fields `zone`, `weight`. Largest file 9.2 MB (`web/data` is 18 MB in total). The only flood file is `web/private/flood.pmtiles` (gitignored, never in git history, not in `site/`). Public files carry only derived flood numbers.
- Blocks: 20,678, no duplicate ids, no null scores. crit_rank by class: 1 = 14,555, 2 = 1,387, 3 = 3,739, 4 = 5, 5 = 992. The class to rank mapping is correct, and frontage roads of all four freeways are detected (I-69/US-59 238, I-45 203, I-610 182, I-10 68).
- Factors: tree_exp 0 to 1,960 per 100 ft (median 8, 54% > 0); flood_exp 0 to 3 (median 1, 77% > 0); pole_exp 0 to 9.5 (3% > 0). Percentile recompute (share strictly lower ÷ (n−1)): max error 1.4e-14 on all three factors and on the total (0.45/0.45/0.10). Level cutoffs <40 / 40-70 / ≥70 are applied with 0 mismatches. Levels: 56% low, 39% moderate, 5% high.
- Routes: 851 homes, all assigned to cc-567, which matches an independent smallest-polygon check 851/851. Every home has one of 176 distinct routes. 0 broken block chains, 0 one-way violations, no HOV or mainline blocks. Every route's last block is a target: 122 end on the I-610 feeder (North Loop East Frontage Rd), 54 on the I-45 feeder (North Freeway Frontage Rd), none on a ramp. Routing cost is length/speed only, so hazards and poles never affect it, and nothing is marked closed. Route length_ft equals the sum of its block lengths for all routes. Tree counts recomputed by hand match: r91c7469c79 29 = 29, rb2f490b28f 15 = 15. Pole counts are 0 for every route; the nearest pole to any route is 2,462 ft away and no pole lies inside Lindale Park (Overpass limit, not the producer's fault).
- Check by eye (named streets inside the Lindale Park polygon): North Freeway, North Loop (East), North Loop East Frontage Rd, Hardy Toll = 5; Fulton St, Irvington Blvd = 3; English St, Stokes St, Enid St = 2; everything else = 1. That includes Avenue of Oaks St, Lindale St, Woodard, Graceland, Melbourne, Frisco, Reid, Caplin, Helmers and King. There is no rank 4 inside the club. Render: inside the club almost every street is gray (1), with only English St (2), the Fulton/Irvington edges (3) and 610 (5) standing out. The total_level map is mostly moderate E-W streets with scattered high blocks and low frontage roads, which looks plausible.

### FAILURES
1. **major: flood overlap handling ("max weight where overlapping") is broken.** `silver_exposure.py` unions line pieces clipped from overlapping smoothed polygons. GEOS does not merge near-collinear pieces, so overlapping lengths are counted twice. 1,203 blocks (5.8%) have zone feet adding up to more than the block length, up to 1.54×. Example: `9a967640-…:3` East Burress St has High 15.4 + Moderate 12.3 = 27.7 ft on a 17.98 ft block, so flood_exp is 2.40 instead of about 1.86. Recomputed with polygon priority differencing (Extreme > High > Moderate > Community): 859 blocks differ by more than 0.01, 49 by more than 0.1 (max +0.54), and 146 total_level values change. Because ties are ranked on raw floats, 21 blocks at flood_exp 1.0000x get flood_pct 75.8 instead of 40.2 (+16 total_pct). 114 of 176 routes have flood_ft adding up to more than the route length (up to +2.5%, for example Community 1,978 vs 1,891 ft on r05f0a34808). Fix: resolve priority on the polygons (difference) before intersecting, or use linear-reference intervals, and round flood_exp before ranking.
2. **major: `area_id` is not unique.** 47 civic clubs get `cc-0` (CivicID = 0), 22 get null (CivicID null), and cc-1073 is shared by First Montrose Commons and Westmoreland. `all_areas.geojson` has 22 null ids and 71 duplicate ids. `areas.geojson` has `cc-0` four times (including Woodkind Heights, Woodland Courts and A.C. Allen, next to the pilot) and `cc-620` twice. The pilot is unaffected, but the contract key and the "smallest civic club" assignment break for any other area. Fix: fall back to OBJECTID when CivicID is null, 0 or duplicated, and dissolve multipart clubs.
3. **major: the route includes the whole first block, including the part behind the home (D11).** On average 340 ft (14%) of each home's route is road the person never drives. 226 of 851 homes have more than 20% of their route behind them (max 79%). Trees, flood_ft, onramp dist_ft and the drawn route all include it. The render shows it: for 101 Avenue of Oaks the route is drawn about 900 ft east of the house, while the home actually heads west and then north to the 610 feeder. The addendum says counts must be "along the person's route out". "Simple and explainable" does not justify this. Fix: trim the first block at the snap point, and key routes by (start block, side, direction) or store a per-home start fraction.
4. **major: the addendum's check by eye fails for boulevards.** Avenue of Oaks and Lindale St (the neighborhood's boulevards) are rank 1, the same as side streets. Inside the club the only middle tier is English, Stokes and Enid (2), and the main roads Fulton and Irvington are 3. The addendum wins over the brief's class-only MVP. D22 acknowledges the gap but leaves it failing. Fix: a route-usage bump (on_route / homes served per block), or a divided-road (dual one-way carriageway) cue, so boulevards land between side streets and main roads.
5. **minor:** Percentiles are ranked within the bbox (20,678 blocks), not across the City of Houston (D5). This is documented and recorded in meta.json, so it is acceptable for M1, but the app should say so.
6. **minor:** Block split points do not sit on their connectors. 1,079 blocks start more than 3 ft from their `from_node` connector (p99 11.9 ft, max 51 ft), because `ST_LineSubstring` uses planar lon/lat fractions while Overture's `at` uses true length. The result is small gaps and offsets at intersections.
7. **minor:** 5,585 blocks (27%) are shorter than 50 ft, because segments are split at every connector rather than only at intersections. The 50 ft rate floor (D15) limits the damage, but these slivers still get their own ranks and levels.
8. **minor:** 112 of 851 homes (13%) snap to a block on a different street than their address (420 Avenue of Oaks → Helmers St; 209/301 Kelley St → 610 frontage; 5209 Irvington → English St). Prefer a block whose name matches the address street within the snap radius.
9. **minor:** `gold.py` never deletes its `tempfile.mkdtemp` folders. Three `/tmp/gold_*` folders of 36 MB each are left behind, each holding `flood.geojsons` (MAAPNext polygons) outside `web/private`. Also, the public PMTiles metadata embeds absolute local paths and the temp folder name. As a result `roads.pmtiles` and `buildings.pmtiles` change by 1 byte on every rerun of identical data (git churn, and a local path is leaked).
10. **minor:** There is no repo-level README for the pipeline (one command, `--skip-bronze`/`--refresh`, how the tippecanoe v2.82 build was installed), although the brief asks for the tippecanoe note and D3 points to a README section. Also, `networkx` and `pillow` are declared but unused.

### Still differs from spec (and whether acceptable)
- No OSM poles from Overpass; only the 481 Overture (OSM-derived) poles. The environment limit is accepted, and D18 is honest about it. The pole factor is effectively zero across the pilot.
- City-wide percentiles: not done (item 5). Acceptable for M1 if the UI states the extent.
- Every route exits on a frontage road (feeder), never on a ramp. This is allowed by "on-ramp or feeder" and is acceptable.
- Homes are all Overture addresses, including commercial ones (D11). Acceptable for M1.

### Verdict: **FAIL**
Four majors (items 1-4). Everything else (tooling, secrets, privacy of flood polygons, contract fields, PMTiles zooms, percentile math, routing legality, area assignment for the pilot) passes.

## Round 2 — Milestone 2 (web app) — 2026-12-12

Reviewer: independent agent (did not see the producer's reasoning). Scope: `web/` (app, server, build script), checked against `docs/ux-addendum.md` > `docs/brief.md`, using `docs/contract.md`. Pipeline data values are out of scope. Screenshots are in `/tmp/claude-0/s/261542117081/scratchpad/review_m2/` (1366×860 and iPhone 13, deviceScaleFactor 1).

### What was checked
- Started the app as documented: `uv run python web/serve.py` (one command, port 8000; it serves Range requests). Stopped it afterwards.
- Playwright walk on the REAL `web/data/`: landing → keyboard search "101 Avenue of Oaks" + Enter → intro → roads → buildings → flood → poles → trees → total → finale → end → free map (criticality/exposure toggle, street popup) → info dialog → PDF (`__prepareExport()` + `emulateMedia('print')` + `page.pdf()`, and the real button with `window.print` stubbed, clicked 3 times). Second home: 511 Fairbanks St (via `?addr=` and Skip).
- Neighborhood entry: landing "browse" → all-Houston map → click on Lindale Park → area story (flood, poles, trees, finale).
- Card numbers vs `routes.json` / `addresses.json`: 101 Avenue of Oaks (route rb2f490b28f: trees 15, poles 0, flood High 300 + Moderate 1,747 ft, worst High, exit North Loop East Frontage Rd, 2,044 ft; nearest Shell 2,519 ft, L.a.t. Produce 3,252 ft, on-ramp 2,044 ft) and 511 Fairbanks (r69e912a162: trees 26, Valero 992 ft, Chapman Food Market 3,106 ft, 2,408 ft).
- Network log for every run; `?flood=1` run separately; `bash web/build_site.sh`; `git rev-list --all --objects` and `git log -p` grep for private/flood files and secrets; grep of app text for closed/impassable/danger/avoid/reroute.
- Console errors in every state; iPhone 13 viewport (landing, search, intro, roads, trees, finale, end, free); basemap failure (all `openfreemap` requests aborted); keyboard Tab order and PageDown through the story.

### Results
- **Landing** (01, 30): calm, centered; the search box sits at 37-44 % of the height (mobile about 45 %), with the "browse a map of Houston neighborhoods" pill below it. The search is focused on load and works as an ARIA combobox (arrow keys and Enter); it matches abbreviations both ways (02).
- **After search** (03): the landing slides up, the map fills the frame, zooms to Lindale Park with a dashed outline, and the home is a dark dot. URL becomes `?addr=…`.
- **Story** (04-11): one layer per step in the addendum order. Each card's numbers match routes.json exactly: 15 trees; 0 poles (empty-but-honest, the known upstream limit); flood total 0.4 mi with "about 300 ft" in a 100-year zone, advice "If water is on the road, find another way."; 511 Fairbanks shows 26 trees. Roads are colored by criticality (Purples, wider = more critical) and by total exposure (amber/orange/brown) with correct legends. Finale: route exit 0.4 mi north; Shell 0.5 mi east; L.a.t. Produce 0.6 mi west (straight line). The on-ramp equals the route exit, so it is merged into the "Freeway" line, which is correct. The bottom-center Skip is present in every step. At "end" it moves up (bottom 20 → 58 px) and becomes a teal "Export your field map as PDF" (11). In the free map it stays as Export (12). Skip from the intro goes to the free map (24).
- **Free map** (12-14): Criticality/Exposure segmented toggle, legend, layer checkboxes, route card ("Watch for along the way: 15 trees, 0 power poles, a high flood zone"), street popup with per-factor values and percentiles. Calm and legible.
- **Tone**: no "closed/impassable/danger/avoid/reroute" anywhere in the UI except in the negations ("No road … is ever shown as closed or impassable"). Tree card uses the addendum sentence plus "Neighbors with the right tools can often clear these quickly." Pole card: "Downed lines may be live. Stay well back and report them to CenterPoint." Flood advice is Extreme "Turn Around, Don't Drown." / High "…find another way." / Moderate+Community "Check conditions first." Routing never changes for hazards. Nothing encourages driving through water or approaching lines.
- **Info (i)** top-right (15): "These scores describe exposure, not a prediction", "The layers come from different years", the scoring extent ("not across the whole City of Houston"), and every meta.json source with provider, date and license.
- **PDF** (16, `field_map.pdf` → `pdfpage-1.png`): one Letter page; title + address; map snapshot with the house, exposure-colored roads, the teal route and the gas/grocery/freeway points; directions with distance and compass direction; a watch-for line; a compact legend; no sources panel. Export works repeatedly (3/3 clicks printed). With `?flood=1` the private polygons are shown on screen (25) but stripped from the PDF (26).
- **Privacy**: no request to `private/` in any run without `?flood=1` (and none to `fixtures/`). `site/` is 19 MB (19,801,886 bytes), largest file 9.2 MB, with no flood file, no `private/` and no fixtures. Git history has no `web/private` object and no flood file; the only secret-like strings are the anonymous S3 `SECRET ''` and env-only `MAPILLARY_TOKEN` code.
- **Console**: no errors in any state (only basemap filter warnings from the OpenFreeMap style and GPU ReadPixels notes). The basemap-failure run logs the expected aborted fetch and falls back to a plain background, with HTML label chips; it stays usable (41).
- **Mobile** (30-34): landing fits, cards sit at the bottom with the route visible above them, Export does not collide with the end card, and the free panel starts collapsed.

### FAILURES
1. **major: place and on-ramp labels overlap into illegible text whenever all places are shown.** This happens in the free map without a home (what Skip from the landing and `?view=free` open) and in the neighborhood-story finale. `pts-label` uses `text-allow-overlap: true`, and `onramps.geojson` has near-duplicate points, so you get "NortNorth Loop East Frontage RoacRoad (I-610 feeder)" and "STARSTOP # 68" printed over "North Freeway Frontage Road (I-45 feeder)". Labels also spill under the story card ("Heights Produce / Farmers Market / Airline Drive" stacked). Evidence: `50_free_noaddr.png` (top center and lower left), `23_area_finale.png`. This fails "clean, legible, nothing overlapping". Fix: let symbols collide (`text-allow-overlap: false`, `text-optional`, keep allow-overlap only for home/exit/nearest), dedupe on-ramps by name/proximity, or label only on hover at that scale.
2. **minor:** On desktop the bottom-center Skip pill sits on top of the map attribution line ("Scores: storm access map (Overture Maps, …"). Evidence: `03_after_search_intro.png` … `10_step_finale.png`, `20_browse.png`. Fix: lift the attribution, or keep it compact as on phones.
3. **minor:** Point labels are clipped by the card or panel, because the camera padding covers the point but not its centered label: "rocery: L.a.t. Produce" in `10_step_finale.png`, `12_free_crit.png`, `13_free_exposure.png`.
4. **minor:** The home highlight is weak. It is a 9 px dark dot with no "Home"/address label and no "Home" entry in the on-screen legends (the PDF legend has one). In the flood step almost every street is blue, so the route halo barely stands out. Evidence: `03_after_search_intro.png`, `06_step_flood.png`.
5. **minor:** The info panel prints raw values: "civic clubs updated 4331232000000.0" (an epoch-ms float, which is also a wrong date and belongs to the pipeline) and the raw ISO `built_at`. Format dates in `fillInfo()`. Evidence: `15_info.png`.
6. **minor:** Area names appear in ALL CAPS in running text ("Here is your home in LINDALE PARK CIVIC CLUB", the route card, the area story). This is shouty against the calm tone. Title-case them in the app or fix them upstream. Evidence: `03_after_search_intro.png`, `22_browse_story_intro.png`.
7. **minor:** The neighborhood (no-home) story has several gaps. `computeAreaStats()` counts blocks in the area bbox (not the polygon) and only in tiles loaded at that moment, so "264 blocks touch a flood zone" includes streets outside the club and can change with zoom. The intro promises "its way out to the freeway", but no route is drawn. The poles card says "Dots are mapped power poles" when there are 0. "Search your address any time" is shown, but no search box is visible in the story. Evidence: `22_browse_story_intro.png`, `23_area_flood.png`, `23_area_poles.png`.
8. **minor (a11y):** After the landing slides away, `#search` and `#browse-btn` stay keyboard-focusable while `aria-hidden="true"` and off-screen (Tab order in story/free: canvas → zoom → attribution links → hidden search → hidden browse → …). Mark the landing `inert` (or `visibility:hidden`) when not in the landing phase. The info and Skip buttons also come late in the Tab order (after the story). Keyboard search itself and PageDown through the story work.
9. **minor (PDF):** The map snapshot is the screen canvas at 1× scale, so the point labels print at about 5 pt and are hard to read. One line ends "(If water is on the road, find another way.)." (doubled punctuation). Evidence: `pdfpage-1.png`.

Cross-reference to M1 item 3 (not a web bug): the app draws the route faithfully, so for 101 Avenue of Oaks the teal line runs east of the house along Avenue of Oaks although the trip heads west then north (`04_step_roads.png`, `05_step_buildings.png`). On screen this reads as a confusing route.

### Still differs from spec (and whether acceptable)
- Count cards dim to 18 % opacity instead of fully fading out. Acceptable: the active card is clear, and the neighbors give scroll context.
- Flood, poles and trees on the map are shown as street coloring (flood_exp, tree_pct) rather than polygons or tree points, because the contract has no public tree layer and MAAPNext polygons are private (D56). Acceptable.
- The poles step is empty (0 poles along any Lindale Park route). This is the known upstream limit and acceptable; the wording is honest.
- The print footer always adds "If water covers the road: Turn Around, Don't Drown", even when the route's worst zone is High. This is general safety advice and acceptable.
- The PDF is `window.print()`, so the user still picks "Save as PDF". Acceptable per D59 and the addendum ("placeholder fine" in the brief).
- `app.js` still falls back to `fixtures/` if `data/meta.json` fails to load (with a yellow banner). `build_site.sh` refuses to build without data, so on Pages this can only 404. Acceptable.

### Verdict: **FAIL**
There is one major (item 1, overlapping labels in the default free map and in the neighborhood finale) and eight minors. The rest passes: flow, step order, card numbers, finale distances, Skip→Export behavior, tone, info panel, PDF content, privacy (no `private/` requests without `?flood=1`; the site is 19 MB and clean; git history is clean), console, mobile and the basemap fallback. Fixing item 1 (and ideally items 2-4) should be enough for a PASS.

### Producer response to round 1 (2026-12-12)
Re-ran `bash pipeline/run.sh` from clean silver/gold with cached bronze (exit 0), then a `--skip-bronze` run after the meta.json date fix. Numbers are from the self-check, section "Round-1 checks".
1. **Fixed.** Flood zones are now mutually exclusive polygons before intersecting: each polygon minus the union of higher-priority/earlier polygons it touches, in DuckDB (D26). Percentiles rank values rounded to 4 decimals. Check: 0 of 15,644 blocks and 0 of 851 routes have zone feet > length.
2. **Fixed.** `cc-<CivicID>` only when CivicID is non-null, > 0 and unique, else `cc-o<OBJECTID>`; same for `sn-` (D28). The pipeline aborts on null or duplicate ids. areas.geojson: 41/41 unique, 0 null. all_areas.geojson: 557/557 unique, 0 null.
3. **Fixed.** Each route starts at the home's snapped point. Both directions along the origin block are tried (one-way respected), and only the part ahead of the home counts toward length, trees, poles and flood (D27). Format: `first_block` + `first_leg` ([lon,lat] list in travel order) + `blocks` (whole blocks after it), documented in docs/contract.md "Round-1 pipeline changes". Routes are now per home start point: 851 routes for 851 homes. First leg median 471 ft (max 1,296), 23.5% of total route length. One home sits on a feeder and gets a zero-length route. Example: 101 Avenue of Oaks now heads west then north, 1,064 ft (was 2,044).
4. **Rule added; check by eye still not met for the two named streets.** Divided-roadway rule: opposite one-way, same-name segments within 82 ft give crit_rank 2, crit_label "Boulevard" (D29). This yields 37 blocks / 1.1 mi in the bbox. Avenue of Oaks Street and Lindale Street are single two-way centerlines in Overture with no width or median data, so the rule does not catch them and they stay rank 1. Names are not hard-coded. D22 is marked superseded.
5. **Not changed** (accepted for M1). The scoring extent is stated in meta.json `scoring_extent`.
6. **Fixed.** Cuts are made on the projected geometry. Max block-end to connector offset is 0.0016 ft (was 51 ft).
7. **Fixed.** Segments are split only at their ends and at interior connectors shared with another drivable segment (D25). 15,644 blocks; 10.5% are shorter than 50 ft (was 27%).
8. **Fixed.** Snapping prefers the address street within 197 ft (D30). 4 of 851 homes (0.5%) still snap to a different street (was 112).
9. **Fixed.** `TemporaryDirectory` is always removed, and leftover `/tmp/gold_*` folders were deleted. tippecanoe runs with relative names plus `-n`/`-N`. Metadata holds no `/home` or `/tmp` paths. A rerun gave identical md5 for roads, buildings and flood PMTiles (D31).
10. **Fixed.** Added a top-level README.md and pipeline/README.md (the latter was missing in round 1: its write had failed) (pipeline command, `--skip-bronze`/`--refresh`/`--mapillary`, local app, tippecanoe v2.82 built from source, flood privacy rule). Removed `networkx` and `pillow` (D32).
- **Also fixed (web review):** every meta.json source `date` is ISO `YYYY-MM-DD` or null when unavailable. COH uses ArcGIS `editingInfo.lastEditDate` (civic clubs 2025-06-04, super neighborhoods 2025-05-28; it was a wrong epoch value). Canopy date is 2019-11-06, with "imagery year 2019" in the note.
- **Side effects:** fewer, longer blocks change the score distribution. Levels are now 53% low / 42% moderate / 4.5% high. tree_exp median is 21.5 (rates use the 50 ft floor less often). Pole counts are still 0 on every route (no OSM poles from Overpass).

### Producer response to round 2 (web, 2026-12-12)
Re-verified with Playwright on the real gold data in `web/data` (desktop 1280x800 and phone 390x844, deviceScaleFactor 1). Console errors: none. Requests to `private/` without `?flood=1`: 0. Basemap-blocked run: no errors. The fixture run is also clean.
1. **Fixed (major).** Point labels use collision (no overlap) with priority home > way-out/on-ramp > grocery > gas (`symbol-sort-key`) and variable anchors. Same-name on-ramps within 150 m are merged. With no home, the free map and the neighborhood finale show only places within the area's bbox plus a margin, and fit the camera to them, so nothing sits under the card. D68.
2. **Fixed.** The attribution is always folded to the (i) button in the bottom-right corner. The Skip button is centered and moves up when it becomes Export, so it no longer covers the attribution.
3. **Fixed.** Camera padding follows the active story card (its right edge + 50 px) or the free panel, plus a right margin for the info/zoom buttons. D69.
4. **Fixed.** Home is a white-ringed dark dot with a halo, a "Your home" label that is always drawn, and a "Your home" legend entry (screen and PDF). The route keeps a dark casing in every step; in hazard steps it is a wide teal band showing the hazard color inside, drawn above the flood/tree coloring. D70.
5. **Fixed.** Source dates are human-readable. ISO, epoch ms/s and embedded epochs are parsed defensively; implausible values read "date unavailable". The build time shows as e.g. "Built December 12, 2026 at 2:35 PM CST". D71.
6. **Fixed.** Names are title-cased; sentences say "Lindale Park", while the picker keeps "Lindale Park Civic Club". D72.
7. **Fixed.** Neighborhood counts use the polygon (point-in-polygon, holes respected), not the bbox. No route is promised. A 0-poles card reads "No power poles are mapped in Lindale Park yet, so this map cannot show them." The intro and finale have a "Search your address" link that returns to the landing. D73.
8. **Fixed.** The landing is `inert` outside its phase (`#search` cannot take focus in story/free; checked). Info and Skip/Export come first in the DOM, so Tab goes info → Skip → map → zoom. D74.
9. **Fixed.** The PDF map renders at 880x760 CSS px and pixel ratio 3 with larger labels, then restores the screen view. The punctuation now reads "…, and part of it is in a 100-year (high-risk) flood zone. If water is on the road, find another way." The subtitle shows the build date. D75.
- **Route format:** the app draws `first_leg` from the home's snapped point, then `first_block`/`blocks`, and falls back to the old `blocks`-only format. Counts include `first_block`. 101 Avenue of Oaks now draws north from the house to the I-610 feeder. Fixtures were regenerated in the new format (one route per address). D76.
- **Not changed:** the poles step still shows 0 on real data. That is the upstream OSM limit noted in the pipeline response, and the card wording is honest.

## Round 3 — Milestone 1 (pipeline) re-review — 2026-12-12

Reviewer: independent agent (did not see the producer's reasoning). Scope: `pipeline/`, `data/`, `web/data/`, `web/private/`, README/DECISIONS for the pipeline. The rest of `web/` is out of scope. Spec order: `docs/ux-addendum.md` > `docs/brief.md` (no design.md/ux-spec.md), contract `docs/contract.md` incl. "Additions" and "Round-1 pipeline changes".

### What was checked
- `bash pipeline/run.sh --skip-bronze`: exit 0, 48 s wall. Gold md5 before/after: only `web/data/meta.json` changed (`built_at`); `roads.pmtiles`, `buildings.pmtiles`, `web/private/flood.pmtiles`, all JSON/GeoJSON byte-identical. Ran 3 times in total (normal, override test, after removing the test row); the same held each time. Restored with `git checkout web/data`. The tree is as found (the pre-existing uncommitted `web/*` and `DECISIONS.md` edits are not mine).
- Decoded `roads.pmtiles` at z16 (`tippecanoe-decode`): all 15,644 blocks present, the fields and types match the contract (plus `highway`, `is_target`), and gold equals silver within the 2-decimal rounding.
- Independent recomputes in my own scripts (geopandas/shapely, not the pipeline's SQL): flood exposure for all 15,644 blocks from the bronze polygons with priority differencing; percentiles, total and level for all blocks; connectivity, one-way, target and length for all 851 routes; 3 routes recomputed by hand (length, trees from `trees.parquet` crowns, poles, flood_ft by zone); split points against Overture connectors; node degrees; area id uniqueness; PMTiles metadata; git history (objects, secrets, blob sizes).
- Boulevard override test: added `Avenue of Oaks Street,cc-567,test`, ran, checked, removed it, re-ran, `git checkout web/data`.
- Renders (matplotlib via `uv run --with`, the project is not changed): `/tmp/claude-0/s/261542117081/scratchpad/review_m1r3_crit.png` and `/tmp/claude-0/s/261542117081/scratchpad/review_m1r3_level.png`, each with 101 Avenue of Oaks and 511 Fairbanks (first_leg + blocks, home star, exit square) and all 851 homes.

### Round-1 findings, re-verified
1. **Flood overlap: RESOLVED.** Independent recompute: 0 blocks with zone feet > length (max ratio 1.00000002). flood_exp equals mine for all 15,644 blocks (max diff < 0.0001, 0 blocks > 0.01). Silver `block_flood_zone`: 0 over (max excess 2.6e-7 ft). Routes: 0 of 851 with flood_ft sum > length_ft. Ties: percentiles rank values rounded to 4 decimals. 0 tie groups get more than one pct for tree, flood or pole. All 5,023 blocks with flood_exp = 1 get flood_pct 43.72, and zero exposure always gets 0.
2. **area_id: RESOLVED.** areas.geojson has 41 ids (41 unique, 0 null, 1 built = cc-567). all_areas.geojson has 557 ids (557 unique, 0 null); 470 + 88 = 558 bronze rows, and one civic club with a null geometry is dropped. addresses.json: 851 addresses, all `cc-567`, 0 null. `area_sql` aborts on null or duplicate ids.
3. **Route from the home: RESOLVED.** 851 routes for 851 homes, all checked:
   - `first_leg[0]` is the home's projection onto `first_block` (all within 1 ft), and `first_block` equals the silver snap block.
   - The leg ends at a block end whose direction is allowed (0 one-way violations).
   - The chain is connected: the leg end equals the start node of `blocks[0]`, and consecutive blocks share nodes. 0 broken chains, 0 one-way violations, 0 repeated blocks, the first block is never reused, and no mainline lanes are driven.
   - The last block is a target in every route, and no target appears earlier in a route. `exit_id` is the last block, and `exit_lonlat` is the entry end of that block.
   - `length_ft` equals the first leg plus the whole blocks (0 mismatches > 1 ft). The on-ramp `dist_ft` equals `length_ft`.
   - First leg: median 470 ft, max 1,296 ft, 23.5% of total length. One home (718 North Loop East) sits on the I-610 feeder and gets a zero-length route with 2 identical points, as the contract says.
   - Exits: 559 on North Loop East Frontage Rd (I-610), 292 on North Freeway Frontage Rd (I-45).
   - Hand recomputes:

     | address | route | length_ft | trees | poles | flood_ft | mine | path |
     |---|---|---|---|---|---|---|---|
     | 101 Avenue of Oaks | r387eaa0462 | 1,064 | 1 | 0 | High 583 / Moderate 481 | identical | 90 ft first leg west to Fulton, 6 Fulton blocks north, 65 ft feeder block |
     | 511 Fairbanks | re8be6b837a | 2,350 | 23 | 0 | Moderate 2,024 / Community 325 | identical | 947 ft east to Irvington, north to the I-610 feeder |
     | 205 Graceland | r8a5543b0ad | 2,245 | 3 | 0 | High 583 / Moderate 1,662 | 2,244 ft and Moderate 1,661 (rounding) | |

     The render shows both drawn routes starting at the house and heading the right way: 101 Avenue of Oaks goes west then north, which fixes the round-1 "900 ft east" problem.
4. **Boulevards / check by eye: MECHANISM WORKS; result still open for Thomas.**
   - The divided-roadway rule (D29) gives 37 blocks / 1.1 mi in the bbox, none within 1,500 ft of the club.
   - Overture confirms that Avenue of Oaks Street (5 segments) and Lindale Street (9 segments) are two-way single centerlines with no width data. The rule cannot catch them, and that is not a producer bug.
   - Override test: one CSV row moved 4 blocks (2,715 ft, all the Avenue of Oaks blocks that touch cc-567) to rank 2 "Boulevard", in silver and in decoded `roads.pmtiles`. The log reads `boulevards.csv: 1 rows -> 4 blocks`. Routes, scores and every other gold file are unchanged, so criticality does not feed routing.
   - After removing the row, gold is byte-identical to HEAD except `built_at`.
   - The mechanism is documented in README.md, pipeline/README.md and D33.
   - By eye now (blocks touching the club polygon): every side street, including Avenue of Oaks, is 1; English St is 2 (tertiary); Fulton St and Irvington Blvd are 3; the I-610 and I-45 frontage roads are 5. Side streets < main roads < freeway access holds, but boulevards do not rise until Thomas fills the CSV.
   - Notes for Thomas: Lindale Street is not in Lindale Park's polygon (it is in North Lindale `cc-639` / `sn-51`), so its row needs `cc-639`. The Avenue of Oaks blocks outside cc-567 (1,126 ft and 486 ft) stay rank 1 unless a row for that area is added.
5. **City-wide percentiles: unchanged, accepted** (bbox extent stated in meta.json `scoring_extent`).
6. **Split points: RESOLVED.**
   - Block end to connector offset: max 0.0016 ft, 0 blocks > 3 ft. 382 block ends have their connector outside the bronze connector file (segments crossing the bbox edge), so they were not measured.
   - All 4,330 interior split nodes are shared with another drivable segment.
   - 274 of 11,008 block-boundary nodes (2.5%) are degree-2 pass-throughs (Overture segment ends, 180 with the same name on both sides), not intersections. This is acceptable.
7. **Short blocks: RESOLVED.** 1,638 of 15,644 (10.5%, was 27%) are < 50 ft. Most are service (734) and secondary (376), at divided-road intersections. Only 92 touch a degree-2 node.
8. **Snapping: RESOLVED.** 4 of 851 (0.5%) are flagged as a different street. 3 of those are only spelling ("GRACELAND" vs Graceland Street, "MCEWEN" vs Mc Ewen Street). One (718 North Loop East) snaps to the I-610 frontage, which is correct. Snap distance median 83 ft, max 136 ft.
9. **Temp leftovers / metadata paths: RESOLVED.**
   - No `/tmp/gold_*` or other temp folder after 3 runs.
   - The only flood polygon files in the repo are `data/bronze/flood_maapnext.parquet` (+ mosaic), `data/silver/flood_exclusive.parquet` (new, gitignored under `data/`, local) and `web/private/flood.pmtiles` (gitignored).
   - PMTiles metadata has no `/home`, `/tmp` or `gold_` strings in any of the 3 files. `generator_options` uses relative names.
   - Reruns are byte-identical.
   - One leftover is not the producer's: `/tmp/claude-0/s/261542117081/scratchpad/flood_fixed.parquet` is the round-1 reviewer's recompute (`q5.py`/`q6.py`) and holds flood polygons outside `web/private`. Delete it.
10. **README + deps: RESOLVED.**
    - README.md and pipeline/README.md are present and accurate: one command, `--skip-bronze`/`--refresh`/`--mapillary`, tippecanoe v2.82 built from source, D1 extensions, the flood privacy rule, the boulevard CSV.
    - `networkx` and `pillow` are gone, every declared dependency is used, and `uv lock --check` passes.
    - meta.json dates are ISO and plausible: Overture 2026-11-18, canopy 2019-11-06, MAAPNext pulled 2026-12-12, COH 2025-06-04 / 2025-05-28, `built_at` ISO with offset. OSM and Mapillary are null, with explaining notes.

### Core re-check
- total_pct = 0.45·tree + 0.45·flood + 0.10·pole: max error 0.
- Percentiles (share strictly lower ÷ (n−1), on 4-decimal values): max error 1.4e-14 on all three.
- Levels <40 / 40–70 / ≥70: 0 mismatches; 53.1% low, 42.5% moderate, 4.5% high.
- crit_rank by class is correct:

  | crit_rank | label | blocks |
  |---|---|---|
  | 1 | Residential (residential/service/unclassified/unknown) | 11,123 |
  | 2 | Tertiary | 953 |
  | 2 | Boulevard | 37 |
  | 3 | Secondary | 2,689 |
  | 4 | Primary | 2 |
  | 5 | Freeway access (motorway 290 + 550 frontage blocks of secondary/tertiary/unclassified) | 840 |

- Routing cost is length/speed by class only. It reads `blocks.parquet`, not the scores, and the override test showed crit changes do not move routes. No gold file contains "closed" or "impassable".
- MAAPNext is one smoothed GeoParquet. It feeds analysis (through a priority-differenced copy, `flood_exclusive.parquet`, which is the same polygons made disjoint) and display (`flood.pmtiles` is built straight from it).
- Git history: no `web/private`, flood or `data/` object. No token, key or secret pattern outside vendored JS; the Mapillary token comes only from the environment. The largest blob ever is 9.2 MB, and the largest current file is `buildings.pmtiles` at 9.2 MB (`web/data` is 17 MB).
- Contract fields and types:
  - roads: 18 fields, ints and floats as specified.
  - routes: `first_block`, `first_leg`, `blocks`, `exit`, `exit_id`, `exit_lonlat`, `length_ft` (int), and `counts` {trees, poles, flood_ft with 4 zones, flood_worst}.
  - addresses: `nearest` has gas, grocery and onramp for all 851.
  - areas: `area_id`, `name`, `kind`, `bbox`, `built` (bool).
  - poles: `pole_id`, `source`, `corner`.
  - places: `place_id`, `name`, `kind`, `address` (80 gas, 58 grocery).
  - onramps: `exit_id`, `name`, `highway` (5 points).

### Renders
- `review_m1r3_crit.png`: inside the dashed club outline every E-W street, Avenue of Oaks included, is gray (1). English St is light purple (2). Fulton (west edge) and Irvington (east edge) are mid purple (3). I-610 along the north edge and I-45 to the west are dark (5). The cyan route leaves 101 Avenue of Oaks, goes a few feet west to Fulton, then north to the 610 feeder. The magenta route runs east along Fairbanks from the house to Irvington, then north to the feeder. Neither route draws road behind the house. The ordering reads side streets < tertiary < main roads < freeway, with no boulevard tier.
- `review_m1r3_level.png`: the club's E-W streets are almost all moderate. Fulton and the freeway lanes are low, Irvington is moderate, and a few high blocks lie west of Fulton and outside the club. This is plausible.

### New findings
1. **minor: stale numbers and text after the revision.**
   - meta.json `distances.onramp` says "full length of each block on the route", but the route now starts at the home's snapped point. The app shows this string (D67).
   - DECISIONS D4 still says "All 20,678 drivable blocks" (now 15,644), and D6 says "56% low / 39% moderate / 5% high" (now 53/42.5/4.5).
   - pipeline/README.md says "D4–D32" (D33 exists).
2. **minor: the route and on-ramp distance include the whole target feeder block past `exit_lonlat`.** `exit_lonlat` is the entry end of the target block, but `length_ft` (= on-ramp `dist_ft`) and the counts include that block's full length: median 99 ft, max 128 ft, 4.2% of total route length. This is small. Either trim at the entry point or document it.
3. **minor: the divided-roadway rule has no minimum length**, so it also labels cul-de-sac bulbs and entrance medians as "Boulevard". Examples: Strawberry Pines Court 4 blocks / 197 ft (21–80 ft pieces), Norview Drive pieces of 9–10 ft, Linder St 2 × 41 ft. None are near Lindale Park, so the check by eye is unaffected. Consider a minimum paired length (e.g. ≥ 300 ft) before calling a street a boulevard.
4. **minor (housekeeping, not a producer bug):** the round-1 reviewer's `flood_fixed.parquet` in the session scratchpad holds MAAPNext polygons outside `web/private`. Delete it. My own temporary flood pickle was deleted.

### Still differs from spec (and whether acceptable)
- Boulevards (Avenue of Oaks; Lindale St is in North Lindale) are still rank 1. This is an **open item for Thomas**: the override CSV works and is documented, and the automatic rule cannot see them in Overture. Acceptable for M1.
- Pole factor effectively zero (481 Overture poles, none within reach of any route; Overpass blocked). Environment limit, acceptable.
- Percentiles within the bbox, not City-wide. Stated in meta.json, acceptable for M1.
- All exits are feeders, none are ramps. Allowed by "on-ramp or feeder".
- Homes include all Overture addresses (no residential filter). Acceptable for M1.
- `on_route` = 1 for the whole `first_block` although only the first leg is driven. Cosmetic, acceptable (the app draws `first_leg`).

### Verdict: **PASS**
No blockers or majors. All four round-1 majors are resolved (items 1–3 fixed and verified with fresh numbers; item 4's mechanism works and the by-eye boulevard tier is an open item for Thomas to fill in `pipeline/config/boulevards.csv`). The four new findings are minor.

## Round 4 — Milestone 2 (web app) re-review — 2026-12-12

Reviewer: independent agent (did not see the producer's reasoning). Scope: `web/`, checked against `docs/ux-addendum.md` > `docs/brief.md` and `docs/contract.md` (including "Additions" and "Round-1 pipeline changes"). Screenshots: `/tmp/claude-0/s/261542117081/scratchpad/review_m2r4/` (desktop 1366×860, iPhone 13 390×664, deviceScaleFactor 1).

### What was checked
- Started the app as `web/README.md` says (`uv run python web/serve.py`, port 8000) and stopped it at the end.
- Playwright walk on REAL `web/data/` for two homes, starting each from the landing with keyboard search + Enter: **101 Avenue of Oaks Street** (route r387eaa0462) and **511 Fairbanks Street** (re8be6b837a). Each went through intro, roads, buildings, flood, poles, trees, total, finale and end, then Explore → free map (Criticality/Exposure toggle), then PDF (`__prepareExport()` + `emulateMedia('print')` + `page.pdf()`, rendered with pdftoppm) and the real Export button clicked twice with `window.print` stubbed (2/2 printed). Files `A_*`, `B_*`.
- Neighborhood entry (landing → browse → Lindale Park chip → area story, `N_*`). Skip from the landing with no address → free map, popup, info dialog, no-address PDF (`S_*`). Skip from a story intro (`K_35`). iPhone 13 run (`M_*`, with a per-step check of the home's screen position against the card). Basemap blocked (`X_*`). `?flood=1` run (`F_*`).
- Keyboard: Tab ×12 in the story and ×10 in the free map, logging `document.activeElement`. Network log for every run. `bash web/build_site.sh`. `git rev-list --all --objects`, `git log --all --name-only` and `git log -p` grep for private files and secrets. Grep of the UI text for closed/impassable/reroute/avoid/danger/detour.

### Card numbers vs data (all match)
- 101 Avenue of Oaks: way out 0.2 mi (1,064 ft) to North Loop East Frontage Road (I-610 feeder); flood 0.2 mi, worst High ~580 ft (583) → "If water is on the road, find another way."; poles 0; trees 1; finale: freeway 0.2 mi north, Shell 0.5 mi east (2,519 ft), L.a.t. Produce 0.6 mi west (3,252 ft). The nearest on-ramp equals the route exit, so it is merged into the Freeway line.
- 511 Fairbanks: 0.4 mi (2,350 ft) to the I-610 feeder; flood 0.4 mi (Moderate 2,024 + Community 325), worst Moderate → "Check conditions first."; poles 0; trees 23; Valero 990 ft NE (992), Chapman Food Market 0.6 mi E (3,106).
- The route is drawn from `first_leg`, then the `blocks`, to the exit, and the whole `first_block` is not highlighted. 101 Avenue of Oaks now heads west, then north up Fulton to the feeder (`A_04_roads.png`). 511 Fairbanks heads east along Fairbanks, then north on Irvington (`B_04_roads.png`). The leg starts at the snapped point, about 19 m (≈25 px at z16.5) south of the home marker.

### Earlier round-2 items
1. **Resolved** (was major). Labels collide and no longer overprint. In the free map without an address and in the area finale, every label is separate and legible (`S_30_skip_free_noaddr.png`, `N_28_area_finale.png`). Same-name on-ramps are merged.
2. **Resolved.** The attribution is folded to the bottom-right (i). Skip is clear of it in every desktop shot.
3. **Resolved on desktop** (padding follows the card; no label under a card in `A_10`, `B_10`, `A_12`). **Still present on phone and in the no-address PDF**: "ocery: L.a.t. Produce" is cut at the left screen edge (`M_45_end.png`), and "r 68" / "Freeway Frontage" are cut at the map edge (`S_pdf-1.png`). Minor, see new item 5.
4. **Mostly resolved.** Home is now a white ringed dot with halo, an always-on "Your home" label and a legend entry. The route reads well in roads, buildings, trees and total. In the flood step it is distinguishable but weak (teal band with blue inside, next to blue streets: `A_06_flood.png`, `B_06_flood.png`). The response says the route has a "dark casing in every step", but the code uses a white casing (`route-casing` `#ffffff`). The first leg stays solid teal in hazard steps while the blocks switch to the band style, so one route has two styles. Minor, see new items 3 and 4.
5. **Resolved.** Dates are readable ("Built December 12, 2026 at 2:32 PM CST", "Date: November 6, 2019", …), nulls are omitted, and there are no raw epochs (`S_33_info.png`, `S_34_info_bottom.png`).
6. **Resolved.** "Lindale Park" in sentences; the picker keeps "Lindale Park Civic Club".
7. **Mostly resolved.** Area counts use the polygon (93 blocks; 91 touch a flood zone; 1 high). The 0-poles card is honest ("No power poles are mapped in Lindale Park yet…"). A "Search your address" link is present. Leftovers: the area roads card is still headed "Your way out" and the buildings card says "around you" with no home. The area finale promises grocery stores, but no grocery lies in the shown box (none is drawn, while the legend lists Grocery). Minor, see new item 6.
8. **Resolved.** The landing is `inert`: neither `#search` nor `#browse-btn` ever took focus in 22 Tab presses. Story order: info → Skip → map canvas → zoom +/− → attribution. Free order: find-a-home/neighborhood/mode inputs → Replay → info → Export → map. Leftover: after choosing an address (the input is blurred), the first Tab lands on the "Explore the map" button of the dimmed end card. Minor.
9. **Partly resolved.** Labels in the PDF are now legible (about 9 pt; `A_pdfpage-1.png`) and the punctuation is fixed. There is still no sources panel (pdftotext: 0 hits for source/Overture/license), and the private flood polygons are stripped even with `?flood=1` (`F_pdf-1.png`). But the bigger snapshot **pushes the PDF onto two pages**. See new item 2.

### New failures
1. **major: on a phone, the roads step ("Your way out", the main route step) hides the house and most of the route under the card.** The roads card grew by two legend rows ("Your home", "Your way out") and is now 68 % of the screen height. The phone camera padding is a fixed 45 % at the bottom, so the home lands at y = 316/323 px under a card that starts at y = 212 px. Both homes show this (measured). Only the exit is visible: `M_42_roads.png`. The flood step is marginal too: the home is at 316 px with the card at 337 px, so the "Your home" label goes under the card (`M_43_flood.png`). Fix: base phone padding on the active card's real top, or collapse the mini-legend on small screens.
2. **major (regression): the exported field map is now two Letter pages.** The map alone is on page 1, with about 30 % of it blank. Directions, the watch-for line, the legend and the safety footer are on page 2. This holds for both homes and for `?flood=1` (round 2 produced one page). The cause is the 880×760 snapshot at `max-height:160mm`, plus `#print-notes { break-inside: avoid }`. A field map whose legend and directions are separated from the map is not "clean and minimal". Evidence: `A_field_map.pdf` → `A_pdfpage-1.png`, `A_pdfpage-2.png`; `B_field_map.pdf`; `pdf_css.pdf` / `pdf_default.pdf` (2 pages with and without `preferCSSPageSize`). Fix: cap the map at about 130 mm or use a shorter snapshot aspect, so everything fits on one page.
3. **minor:** The route does not visibly start at the house. The first leg starts about 25 px below the home marker, and the always-on "Your home" label (text-anchor top, allow-overlap) is drawn right on top of the leg's start in every step (`A_04_roads.png`, `B_04_roads.png`, `B_06_flood.png`). Draw a short connector from the home to `first_leg[0]`, or anchor the label above or to the side.
4. **minor:** The route has two styles in hazard steps. The first leg stays a solid teal line, while the blocks become a wide teal band with the hazard color inside (`B_06_flood.png`, `B_08_trees.png`: Fairbanks vs Irvington). In the flood step the teal band next to blue streets separates weakly. A dark casing (as D70 claims) would fix both.
5. **minor:** Labels are clipped at the viewport or snapshot edge on the phone end step (`M_45_end.png`: "ocery: L.a.t. Produce") and in the no-address PDF (`S_pdf-1.png`). The no-address PDF legend also lists "Your home", but there is no home.
6. **minor:** The neighborhood (no-home) story has wording leftovers. "Your way out" is the roads heading, the buildings card says "around you", and the finale promises grocery stores where none are drawn (`N_22_area_roads.png`, `N_28_area_finale.png`). The free map with no address also offers a "Your way out" layer checkbox although there is no route.
7. **minor (wording):** For 511 Fairbanks the flood card says "0.4 mi of your way out runs through mapped flood zones. The highest-risk part, about 0.4 mi, …". Rounding makes the part equal the whole, which reads oddly. Show feet, or say "most of it". The exposure legend hint "every road stays open on this map" can read as a promise that roads are open. "No road is shown as closed" (used elsewhere) is safer.
8. **minor:** The total step's "Your way out has no high-exposure blocks" uses only `r.blocks` and ignores the `first_block` leg. The route card's "(7 blocks)" excludes the first leg as well. `meta.json` `distances.onramp` still says "full length of each block on the route", which is stale since routes start at the home. That last one is pipeline wording.

### Tone, privacy, console
- Tone passes. The tree card uses the addendum sentence plus "Neighbors with the right tools can often clear these quickly." The pole card says "Downed lines may be live. Stay well back and report them to CenterPoint." Flood advice is Extreme "Turn Around, Don't Drown." / High "find another way" / Moderate+Community "Check conditions first." "Closed/impassable" appear only in negations. There is no rerouting, and nothing encourages water or lines. The info panel has "exposure, not a prediction", "The layers come from different years", the scoring extent, readable dates, providers and licenses.
- Privacy passes. Without `?flood=1` there are 0 requests to `private/` or `fixtures/` in every run; with it the private tiles load (23 requests). `site/` is 19,404,509 bytes, the largest file is 9.2 MB, and it holds `.nojekyll` but no flood file, no `private/` and no fixtures. Git history has no `web/private`, `site/`, `data/` or `.env` objects. Secret-like strings are only the `MLY|...` placeholders in docs.
- Console: 0 errors in every state (only basemap-style filter warnings and GPU ReadPixels notes). With the basemap blocked, the only error is the expected aborted `openfreemap` fetch. The app falls back to a plain background with HTML label chips and stays usable (`X_50`–`X_53`).

### Still differs from spec (and whether acceptable)
- Cards dim to 18 % instead of fully fading. Acceptable.
- Flood and trees are shown as street coloring (no public polygons or tree points). Acceptable.
- Poles step is empty (0 within reach on every route; upstream Overpass limit). Acceptable; the wording is honest.
- Avenue of Oaks and Lindale St are drawn as side streets (pending Thomas's boulevard list). This is a data matter and acceptable.
- The PDF uses `window.print()` ("Save as PDF"). Acceptable.

### Verdict: **FAIL**
There are two majors. New item 1: on a phone the roads step hides the house and route. New item 2: the PDF regressed to two pages, with the map separated from its legend and directions. All round-2 items are resolved or reduced to minors. Card numbers, finale distances, Skip→Export, tone, info panel, privacy, site build, git history, console and the basemap fallback pass. Fixing the two majors (phone padding from the real card height; a map height that fits one page) should be enough for a PASS.

### Producer response to round 3 (2026-12-12)
Ran `bash pipeline/run.sh --skip-bronze` (exit 0). All route checks pass: 0 routes end off a target; 0 driven blocks are targets; the last listed block equals `exit_id` in 851/851; 0 blocks and 0 routes have flood feet > length.
1. **Stale text: fixed.**
   - meta.json `distances.onramp` now reads "from the home's snapped point … to the point where the route reaches the on-ramp/feeder (exit_lonlat)".
   - D4 and D6 carry "Updated" notes with the current figures (15,644 blocks; 53.1/42.5/4.5%).
   - pipeline/README now says D4–D35.
2. **Route end: fixed (D35).** `length_ft`, on-ramp `dist_ft` and counts stop at `exit_lonlat` and exclude the exit block. Route length median is 2,180 ft (was 2,270), max 3,750. 101 Avenue of Oaks is now 998 ft (was 1,064), High 518 + Moderate 481.
   - `blocks` keeps the exit block last for compatibility. docs/contract.md "Round-3 pipeline changes" tells the app to draw `first_leg` + `blocks[0..n-2]`. No `last_leg` is needed, because no part of the exit block is driven.
   - `on_route` now marks only driven blocks.
3. **Boulevard minimum length: fixed (D34).** Both carriageways must run alongside each other for ≥ 150 ft. Boulevard blocks dropped from 37 to 15 (3,779 ft): Collingsworth 7, Winter 4, West 25th 2, Maury 2.
4. **Scratchpad cleanup: done.** The round-1 reviewer's `flood_fixed.parquet` is deleted.

### Producer response to round 4 (web, 2026-12-12)
Re-verified with Playwright on the real data (pipeline round 3, commit 4f8cf19). I used the reviewer's walk.js, walk2.js, mob.js and pdfcheck.js unchanged, writing to `scratchpad/r5/`, plus a per-step phone check of every route point. Console: 0 errors (the only warnings are basemap shield filters). Private requests: 0 without `?flood=1`, 23 with it.
1. **Fixed (major).** On a phone the story camera's bottom padding is the active card's measured height plus the step's bottom padding. It refits when the card or window resizes (ResizeObserver). Map keys fold behind "Map key" on phones, zoom buttons are hidden in the phone story, and every step frames home + the whole driven route + exit. iPhone 13 check, both homes, all 9 steps: home, every leg/route vertex and the exit are on screen and above the card (0 outside). D79.
2. **Fixed (major).** The PDF is one Letter page again: map (960x640 snapshot at 3x, ~128 mm high), directions, legend and footer. Checked with `page.pdf()` using `pdfinfo`: 101 Avenue of Oaks, 511 Fairbanks, `?flood=1` and no-address all give 1 page. D80.
3. **Fixed.** A connector line runs from the home to `first_leg[0]`. "Your home" is placed on the side away from the route's start. D78.
4. **Fixed.** One route style in all steps for blocks and legs: a dark `#1f2933` casing around a teal core, with an orange core in the flood step (its map key says so). The band style is removed. README and DECISIONS (D77, D70 marked superseded) match the code.
5. **Fixed.** Phone labels prefer above/below their point, use narrower text and get wider side padding; the export pads 175 px left/right and fits the drawn places box when there is no home. No clipped labels in the phone end/finale shots or the no-address PDF. Legends (screen and PDF) list only what is drawn: no "Your home" without a home, and only the place kinds present.
6. **Fixed.** With no home: the roads card is "How the streets connect", the buildings card names the area, and the finale names only the place kinds drawn (Lindale Park: gas stations and on-ramps; it says no grocery store is mapped that close). The "Your way out" checkbox and legend entry are hidden when there is no route.
7. **Fixed.** Flood card: the worst part is in feet, or "Most of it (about 1,920 ft) is in…" when it is 75 %+ of the total. The legend hint now says "This map never marks roads closed; it shows where to watch for hazards." D82.
8. **Fixed.** The total step and the route card count the driven blocks plus the partial first block, matching `length_ft`/`counts` (e.g. 101 Avenue of Oaks: 7 = first block + 6 whole blocks; the exit block is not counted). D81.
- **Round-3 route contract:** the app draws `first_leg` + `blocks[0..n-2]`, treats `blocks[-1]` (== `exit_id`) as the destination, and marks the exit at `exit_lonlat`. There is no `last_leg`. Legacy routes without `exit_id` draw all blocks. Fixtures were regenerated to the same rule.
- Also: after choosing an address, keyboard focus starts at the story's first heading (not the end card's button). On phones the end card sits clear of the Export button.

## Round 5 — Milestone 2 (web app) re-review — 2026-12-12

Reviewer: independent agent (did not see the producer's reasoning). Scope: `web/`, checked against `docs/ux-addendum.md` > `docs/brief.md` (no design.md / ux-spec.md) and `docs/contract.md`, including "Additions", "Round-1 pipeline changes" and "Round-3 pipeline changes". Screenshots, logs and PDFs: `/tmp/claude-0/s/261542117081/scratchpad/review_m2r5/` (desktop 1366×860, iPhone 13 390×664, deviceScaleFactor 1). Scripts: `r5rev.js`, `r5extra.js`, `r5edge.js`, `r5kel.js` in the scratchpad (built from the round-4 walk.js / walk2.js / mob.js / pdfcheck.js).

### What was checked
- Started the app as `web/README.md` says (`uv run python web/serve.py`, port 8000), in the background, and stopped it at the end. Real `web/data/` (no fixture banner).
- Full flow from the landing (typed search + Enter) through intro, roads, buildings, flood, poles, trees, total, finale and end, then Explore → free map → PDF (`__prepareExport()` + print media + `page.pdf()`) and the real Export button (print stubbed, 1/1 fired). Done on desktop and on iPhone 13 for **101 Avenue of Oaks Street** (route r387eaa0462; files `A_*`, `MA_*`) and for a randomly drawn third Lindale Park address, **302 Woodard Street** (rfbe0b55997; `C_*`, `MC_*`). Edge routes by deep link: 107 Kelley St (only high block is the partial first block; `E1_*`), 718 North Loop East (the only empty-`blocks` route, length 0; `E2_*`), 612 Canadian St (the longest route, 3,750 ft, 15 driven blocks; phone `E3_*`, desktop `E4_*`).
- **Per-step geometry check:** at every step I took the home, the exit (`exit_lonlat`), the connector, every `first_leg` vertex and every vertex of the driven blocks `blocks[0..n-2]` (read from the road tiles, densified 5× per segment). I projected them with `map.project` and tested each against the viewport and the active card's bounding rect (desktop: not inside the card or the Skip/info buttons; phone: above `card.top`). I also listed the block ids the `route` layer actually renders.
- Card numbers vs `routes.json` / `addresses.json`, and block counts vs the round-3 rule. Then the PDF page count (`pdfinfo`), its text (`pdftotext`) and a render (`pdftoppm`) for 12 exports. Neighborhood entry (landing → browse → Lindale Park → area story → free map → PDF) on desktop and phone (`N_*`, `MN_*`). Skip from the landing with no address (`S_*`, phone `MS_*`), and Skip from a story intro (`K_35`). Basemap blocked (`X_*`), `?flood=1` (`F_*`), and phone "Map key" opened (`MK_*`).
- Regression sweep: tone grep, info panel, network log for `private/` / `fixtures/` in every run, `bash web/build_site.sh`, sizes, `git rev-list --all --objects` / `git log -p` for private files and secrets, console errors in every state, landing inert after search, and the Tab order.

### Card numbers vs data (all match)
| Home | Way out | Blocks on card (rule) | Flood | Trees / poles | Finale |
|---|---|---|---|---|---|
| 101 Avenue of Oaks | 1,000 ft (998) to N Loop E Frontage Rd (I-610 feeder) | 7 = first block + 6 driven; exit block not counted ✓ | 1,000 ft; worst High ≈520 ft (518) → "find another way" ✓ | 1 / 0 ✓ | Shell 0.5 mi E (2,519), L.a.t. Produce 0.6 mi W (3,252), freeway 1,000 ft N ✓ |
| 302 Woodard | 0.3 mi (1,821) to same feeder | 8 = first block + 7 driven ✓ | 0.3 mi (High 518 + Mod 1,303); worst High ≈520 ft ✓ | 8 / 0 ✓ | Valero 0.4 mi E (2,039), Snap Grocery 0.6 mi SW (3,374), freeway NW ✓ |
| 612 Canadian | 0.7 mi (3,750) | 16 = 1 + 15 ✓ | worst Moderate ≈1,170 ft → "Check conditions first." ✓ | 21 / 0 ✓ | Valero 0.5 mi N, Jimmy Supermarket 0.5 mi E ✓ |
| 107 Kelley | 560 ft | 4 ✓ | High | 0 / 0 | total step (from landing): "1 block of your way out has high exposure" = the partial first block (silver `blocks_scored`: Avenue/Kelley first block high, others not) ✓ |

"No high-exposure blocks" for 101 Avenue of Oaks and 302 Woodard was checked against `data/silver/blocks_scored.parquet`: the first block is moderate and all Fulton St blocks are low ✓. In every step the `route` layer renders exactly the driven blocks (6/6, 7/7, 15/15), and **the exit block (`== exit_id`) is never drawn as driven road** ✓. The exit is marked at `exit_lonlat`.

### Per-step framing (home + whole driven route + exit visible beside/above the card)
0 hidden points at every step on desktop and on iPhone 13, for both homes and for the longest route (`A.log`, `C.log`, `MA.log`, `MC.log`, `edge.log`). Examples: phone roads, 101 Avenue of Oaks, home y=292 with card top 357 (`MA_04_roads.png`); phone flood, 302 Woodard, home y=251 with card top 288 (`MC_06_flood.png`).

### Round 4 items
1. **Resolved** (was major: phone roads step hid the house). Every phone step frames home, route and exit above the card (see above). Map keys fold behind "Map key". Leftover: if the user opens "Map key" on the phone flood step, the 140 px minimum map height wins and the home ring sits on the card edge with its label underneath (new item 1).
2. **Resolved** (was major: two-page PDF). All 12 exports are exactly one Letter page (612×792): A, C, MA, MC, `?flood=1` (F), no address (S, MS), area story (N, MN), basemap blocked (X), and the E1–E4 edge routes. Each has the house, exposure-colored roads, the route, and directions to the freeway, gas and grocery plus the watch-for line, legend and safety footer. There is no sources panel (`pdftotext`: 0 hits for source/Overture/license), and no private flood polygons with `?flood=1` (`F_flood1_pdfpage-1.png`).
3. **Resolved.** A connector runs from the home marker to `first_leg[0]`, so the route visibly starts at the house (`A_04_roads.png`, `C_04_roads.png`). "Your home" sits on the side away from the route. Leftover on phones: when that side faces the card, the label can be clipped (new item 1).
4. **Resolved.** One route style: a dark `#1f2933` casing with a teal core for blocks, leg and connector in every step, and an orange core in the flood step. The orange stands out clearly from the blue flood streets and the `?flood=1` polygons (`A_06_flood.png`, `F_60_flood1.png`). Code, README, D77 and the card text ("drawn in orange here") agree.
5. **Resolved.** No clipped labels on the phone end/finale (`MA_10_finale.png`, `MA_11_end.png`) or in the no-address PDF (`S_noaddr_pdfpage-1.png`). Without a home, the legend lists no "Your home" (S, N legends: Gas + Freeway on-ramp only).
6. **Resolved.** The area story reads "How the streets connect", "Neighbors … in Lindale Park", and the finale says "Gas stations and freeway on-ramps in and around Lindale Park. No grocery stores are mapped this close…". The free map with no route has no "Your way out" checkbox (`N.log`, `S.log`).
7. **Resolved.** The flood card gives the worst part in feet ("about 520 ft"; "about 1,170 ft"), and the code has a "Most of it (about N ft)" branch for ≥75 %. The exposure hint now reads "This map never marks roads closed; it shows where to watch for hazards."
8. **Resolved, with a caveat.** The total step and the route card count the partial first block (107 Kelley: 1 high block found, and it is the first block). Block counts follow the round-3 rule (table above). Caveat: the sentence is built once, when the story starts, from whatever road tiles are loaded. On an `?addr=` deep link they are not loaded yet, so the sentence is silently missing (`E1_total.png`; new item 2).
- Round-4 leftover (keyboard): **still present.** The producer response says focus now starts at the story's first heading. It does (`activeElement` = `s-intro-title`), but the next Tab goes straight to the end card's "Explore the map" button on desktop (after the three folded "Map key" summaries on phones), and that scrolls the story to the end (`A.log` "tab order"). Minor.

### New failures
1. **minor: on phones the "Your home" label can sit under the card.** When the route leaves the home upward, the label goes below the marker, toward the card. The camera padding covers the home point, not its label. For 612 Canadian (roads step) the label's lower half is cut by the card top (`E3_roads.png`, crop `crop_E3_roads.png`). With "Map key" opened on the flood step, the home ring itself sits on the card edge and the label is hidden (`MK_flood_key_open.png`; padding capped by the 140 px minimum map height). The default (folded) state passes the point check on every route I tried.
2. **minor: the total-step sentence depends on tile state.** `fillStoryText()` runs once at story start and counts route blocks with `querySourceFeatures`. Opened from the landing this works (the z10 tiles are loaded). Opened via `?addr=…` (the README's documented deep link), no tiles are loaded, so "N blocks of your way out have high exposure" / "no high-exposure blocks" is omitted, including for 107 Kelley, whose first block is high (`E1_total.png`). The same mechanism makes the area counts vary by viewport: "91 of 93 touch a flood zone" on desktop, "90 of 92" on the phone (`N.log`, `MN.log`). Recompute on the step's `idle`, or take the counts from routes.json / a precomputed area summary.
3. **minor: on phones the exit label covers part of a short route.** "Way out: North Loop East Frontage Road (I-610 feeder)" is a three-line label with a white halo drawn over the route core. For 101 Avenue of Oaks, about a third of the visible route runs under it (`MA_04_roads.png`, `MA_06_flood.png`, `MC_06_flood.png`). Symbol collision does not avoid lines. A side anchor or a shorter label ("Way out: I-610 feeder") would keep the route clear.
4. **minor (edge case, 1 of 851 homes): the zero-length route reads oddly.** 718 North Loop East (empty `blocks`, `length_ft` 0): "Your way out runs **0 ft** to North Loop East Frontage Road…, shown in teal", "(0 blocks)", "0 ft along your way out (highlighted)", and in the flood step "Your way out is drawn in orange here", although nothing is drawn (`E2_roads.png`). Say "Your home is on the I-610 feeder" instead.
5. **minor (docs): stale entries in DECISIONS.** D56 still says "Route drawn as a soft teal halo under the hazard colors", D69 says "PDF fit pads 170 px on the right" and D75 says "880x760". D77/D80 supersede them, but only D70 is marked "superseded".

### Regression sweep
- **Tone:** passes. The trees card uses the addendum sentence plus "Neighbors with the right tools can often clear these quickly." Poles: "Downed lines may be live. Stay well back and report them to CenterPoint." Flood advice by worst zone is correct (High → "find another way", Moderate → "Check conditions first", area: all three incl. "Turn Around, Don't Drown"). "closed"/"impassable" occur only in negations. There is no rerouting, and nothing encourages driving through water or going near lines. The intro has "Most storms leave most streets open".
- **Info panel:** passes (`S_33_info.png`, `S_34_info_bottom.png`). "These scores describe exposure, not a prediction", "The layers come from different years…", readable dates ("Built December 12, 2026 at …", "Date: November 18, 2026", "Date: November 6, 2019"), providers, licenses and the scoring extent. Free-text notes still contain raw ISO dates ("acquired 2019-11-06"), which is acceptable.
- **Privacy:** passes. 0 requests to `private/` or `fixtures/` in every run without `?flood=1`, and 43 private tile requests with it. `build_site.sh` builds `site/` at 19,413,108 bytes; the largest file is `buildings.pmtiles` at 9.2 MB. It has `.nojekyll`, no flood file, no `private/` and no fixtures. `git status` is clean. Git history has no `web/private`, `site/`, `data/` or `.env` objects. The only secret-like strings are the `MLY|...` placeholders in the docs.
- **Console:** 0 errors in every state (landing, browse, both stories, area story, free map, popup, info, export, phone, `?flood=1`). Warnings are only the basemap shield-filter warnings and GPU notes. With the basemap blocked, the only error is the expected aborted OpenFreeMap fetch; a toast says "Basemap unavailable…", and the app works on a plain background with HTML chips (`X_50`–`X_54`).
- **Landing inert after search:** passes. `#landing` has `inert=true` and `aria-hidden=true` and sits off-screen. Clicking where the search box was and typing changes nothing (the element there is the map canvas).
- **Neighborhood entry and Skip with no address:** pass. Browse → "Lindale Park Civic Club" chip → area story with honest counts and the empty-poles wording ("No power poles are mapped in Lindale Park yet…") → free map → PDF. Skip from the landing goes to the free map framed on Lindale Park places with separate, legible labels (`S_30`, `MS_41`). Skip from a story intro goes to the free map with the route card. Skip becomes "Export your field map as PDF" at the end step and in the free map.
- **Looked at by eye:** calm, clean and legible; one route style; the route reads clearly against criticality purples, flood blues, tree greens and exposure oranges. Nothing overlaps apart from items 1 and 3. The PDF is clean and minimal (`A_pdfpage-1.png`, `C_pdfpage-1.png`, `MA_pdfpage-1.png`).

### Still differs from spec (and whether acceptable)
- Cards dim instead of fully fading out. Acceptable.
- Flood and trees are shown as street coloring (no public polygons or tree points). In hazard steps the route core covers the hazard color of its own blocks; the count card gives those numbers. Acceptable.
- The poles step is empty (0 within reach on every route; upstream source unreachable). The wording is honest. Acceptable (known limit).
- Avenue of Oaks and Lindale St rank as residential pending Thomas's boulevard list. Acceptable (known limit).
- The phone finale/end zooms out to about z12.8 to fit gas and grocery, so a short route is a small stub next to the home. Acceptable, since that step is about the places.
- The PDF uses `window.print()` ("Save as PDF"). Acceptable.

### Verdict: **PASS**
No blocker or major. Both round-4 majors are fixed and verified independently: the phone framing passes a per-point check on every step for three routes, and all 12 PDF variants are one Letter page. Round-4 items 3–8 are resolved; item 8 has a tile-timing caveat. The five new findings and the keyboard leftover are minor and can go to the next polish pass.

### Producer response to round 5 (web, 2026-12-12)
Verified with the reviewer's scripts (r5rev.js, r5extra.js, r5edge.js, r5kel.js; output to `scratchpad/r6/`) on real data, desktop and iPhone 13. Every step for A, C, MA, MC and E1–E4 reports OK (0 hidden points). All 8 PDFs are 1 page. Console errors: 0. Private requests: 0 without the flag.
- **(a) Fixed.** Story cards are focusable. After the address is chosen, focus is on the intro card, and Tab walks the cards in order (desktop: card ×8; phone: card, Map key, card, …). Focusing a card brings its step in. The active step is now the one at the middle of the screen, so a batched or stale observer entry after a jump no longer leaves the wrong step active.
- **(b) Fixed.** Phone cards are capped at 46 vh and scroll inside. The bottom padding also covers the home ring and, when it sits below the marker, the "Your home" label. Opening "Map key" re-fits (MK_* shots: home at y 225 above a card top of 289, label clear). 612 Canadian roads: label clear (E3_roads.png).
- **(c) Fixed.** The route's total-step sentence is refreshed on each step's `idle` and only shown when all its blocks are loaded. 107 Kelley shows "1 block … has high exposure" both at story start and via `?addr=` (r5kel, E1). Area counts come from the intro view's first `idle`, using one tiling-independent point per block. Desktop and phone now agree: "91 street blocks of 93", "1 block of 93 … high". There is no precomputed per-area summary in web/data, so this is computed in the browser.
- **(d) Fixed.** The exit label has its own layer, placed on the side away from the route near the exit. On phones it reads "Way out: I-610 feeder" (one line).
- **(e) Fixed.** 718 North Loop East: "On the I-610 feeder" / "Your home is right on North Loop East Frontage Road, the I-610 feeder, so you are already at freeway access." No route is drawn, and there is no 0 ft / 0 blocks / "drawn in orange", no route legend or checkbox, and no watch-for line in the PDF. The finale says "your home is right on it".
- **(f) Done.** D56, D69 and D75 are marked superseded; D83 records the round-5 changes.

## Round 6 — Final check (fresh clone + round 5 fixes) — 2026-12-13

Reviewer: independent agent (did not see the producers' reasoning). Spec order: `docs/ux-addendum.md` > `docs/brief.md`; data contract `docs/contract.md`. Outputs: `/tmp/claude-0/s/261542117081/scratchpad/review_final/` (scripts in `scratchpad/rf/`: copies of r5rev/r5extra/r5edge/r5kel with output redirected, plus `cmp.py`, `blocks.py`, `b6.js`, `kel2.js`, `mk2.js`, `fresh.js`).

### Part A — Reproducibility from a fresh clone
- `git clone` of HEAD `5730396`: the clone had **no `data/` and no `web/private/`** (only the committed `web/data/`). `uv sync --locked` succeeded from `uv.lock` (0.7 s). tippecanoe v2.82.0 on PATH.
- Ran `bash pipeline/run.sh` exactly as README.md says, with an empty `data/`, so every source was freshly downloaded: Overture 2026-11-18.0 (segments 16,369, connectors 22,071, addresses 52,621, poles 489, buildings 52,894, places 171), COH civic clubs 470 / super neighborhoods 88, canopy (2 z10 tiles, 2019-11-06), MAAPNext level 9 (1,368 tiles → 4,481 flood polygons). Overpass failed with a connection reset (known environment limit); the run warned and continued on Overture poles.
- **Exit code 0. Runtime 274 s (4 min 34 s)**: bronze 220 s (MAAPNext ~2 min), silver + gold + tiles ~50 s. The self-check ran (R3 check: 0 routes whose last block != exit_id).
- **Output comparison, clone `web/data/` vs the committed `web/data/`:**
  - Byte-identical: `roads.pmtiles`, `buildings.pmtiles`, `routes.json`, `areas.geojson`, `all_areas.geojson`, `poles.geojson`, `onramps.geojson`.
  - `roads.pmtiles` (z14 decode): 15,644 blocks in both; levels low 8,301 / moderate 6,645 / high 698; crit ranks 1: 11,145, 2: 968, 3: 2,689, 4: 2, 5: 840; `total_pct` p10/p50/p90/max 10.81 / 37.98 / 62.77 / 89.03, the same in both.
  - routes 851 = 851 (one per home); length median 2,180 ft, max 3,750 ft, sum 1,831,857 ft in both. Sampled routes (e.g. r003a2c21d8 2,513 ft, 8 blocks, 17 trees, Moderate 1,913 ft) are identical.
  - addresses 851 = 851, areas 41 = 41, all_areas 557 = 557, poles 481 = 481, places 138 = 138, onramps 5 = 5.
  - Byte differences only in `addresses.json` (the key order inside `nearest`: `gas`/`grocery` swapped), `places.geojson` (feature order) and `meta.json` (`built_at` only). Compared after sorting, addresses and places are identical. Upstream data had not changed, so no data differences to explain.
- Clone app: `uv run python web/serve.py 8081` (README allows a port argument). In Playwright: landing → typed "302 woodard" → 1 suggestion → story. Real data (no fixture banner), roads card "0.3 mi to North Loop East Frontage Road (I-610 feeder)", 0 console errors, 0 private/fixture requests (`FRESH_01_landing.png`, `FRESH_02_story.png`, `FRESH_03_roads.png`; looked at by eye: route, home and exit are correct). Then I stopped the server and **deleted the clone's `data/` and `web/private/` and the clone itself**; no MAAPNext file remains outside the original repo's gitignored `data/`.

### Part B — Round 5 fixes (original repo, `uv run python web/serve.py` on 8000; stopped afterwards)
- **(a) Tab order: PASS.** Focus starts on the intro card. Desktop: Tab walks intro → roads → buildings → flood → poles → trees → total → finale → end → "Explore the map", and the active step follows each Tab. Phone: the same, with each "Map key" summary after its card. Shift+Tab goes back (`tab.log`).
- **(b) Phone "Your home" and ring clear of the card: PASS.** I checked 12 homes (A, C, 107 Kelley, 612 Canadian plus 8 drawn at random) on iPhone 13 at intro, roads, flood, trees and total, with "Map key" closed and open: **96/96 checks** found the ring bottom and the estimated "Your home" label box above `card.top` and on screen, and the exit on screen (`b6_phone.log`). r5extra MK: home at y 225 with the card top at 289 for roads and flood, with the key open. E3 (612 Canadian roads) label clear (`E3_roads.png`). r5rev: 0 hidden points in all 36 steps (A, C, MA, MC); r5edge: 0 hidden points for E1–E4.
- **(c) Total-step sentence and counts: PASS.** 107 Kelley via `?addr=` and `?addr=…&step=total`, on desktop and phone: "1 block of your way out has high exposure" (`kel2.log`, `E1_total.png`). On desktop the sentence appears once the total step's tiles are idle, not at load, which is by design. From the landing it is right at start and at the step (`kel.log`). Area story counts are the same on desktop and phone: "91 street blocks of 93 touch a flood zone", "1 block of 93 … high", "33 street blocks with many tall trees" (`extra.log` N/MN).
- **(d) Phone exit label: PASS.** It is one line, "Way out: I-610 feeder", placed beside or above the exit point and off the route (`MA_04_roads.png`, `MC_06_flood.png`, `MK_flood_key_open.png`).
- **(e) 718 North Loop East: PASS.** "On the I-610 feeder" / "Your home is right on North Loop East Frontage Road, the I-610 feeder, so you are already at freeway access." The flood card reads "No street to drive before the freeway … check conditions on the feeder first". The finale and PDF say "your home is right on it". There is no "0 ft", "0 blocks" or "drawn in orange", and no watch-for line or route legend in the PDF (`E2_*.png`, `E2.pdf`).
- **(f) DECISIONS: PASS.** D56 ("route drawing superseded by D77"), D69 ("phone story padding superseded by D79/D83; PDF padding by D80"), D70 and D75 ("size superseded by D80") are marked. D83 records round 5.

### Regression
- **PDF:** all 14 exports are 1 Letter page (612×792): A, C, MA, MC, E1–E4, `?flood=1`, N, MN, S, MS, X (`pdfinfo`). Looked at `C_pdf-1.png`: map, directions, legend and footer are clean.
- **Privacy:** 0 `private/` or `fixtures/` requests in every run without `?flood=1`; 39 with it. `web/data/*.pmtiles` contain only the `blocks` layer (roads); there is no flood layer.
- **Console:** 0 errors in every state (A, C, MA, MC, E1–E4, N, MN, S, K, F, MK, MS, fresh clone). The only error is the expected aborted basemap fetch in the deliberately blocked-basemap run (X).
- **`bash web/build_site.sh`:** `site/` is 19,421,709 bytes (< 1 GB). The largest file is `buildings.pmtiles` at 9.2 MB (< 100 MB). It has `.nojekyll`, and no flood file, `private/` or `fixtures/`.
- **Git history** (21 commits, `rev-list --all --objects`, `log --all -p`): no `web/private`, `data/`, `site/`, `.env`, parquet or tif objects. The largest blobs are the pmtiles (≤ 9.2 MB). The only secret-like string is the `MLY|...` placeholder.
- **`git status`:** clean before this append.

### Findings
1. **nit (reproducibility):** a fresh run rewrites three committed files with no data change. `addresses.json` changes the key order of `nearest` (gas/grocery), `places.geojson` changes feature order, and `meta.json` changes `built_at`. A rerun leaves `git status` dirty with diffs that look like changes. Sorting keys and features (e.g. `sort_keys`, sort by `place_id`) would make reruns byte-stable apart from `built_at`.
2. **nit (phone):** opening "Map key" on a phone puts the key below the fold of the card, which is capped at 46 vh and scrolls inside. The user sees only the first row (cut off) until they scroll the card (`MK2_flood_key_open.png` vs `MK2_flood_key_scrolled.png`). Scrolling the opened key into view inside the card would help. This does not affect the home/route framing.

There is no blocker, major or minor finding.

### Verdict: **PASS**
The pipeline reproduces from a fresh clone with fresh downloads in 4.6 min, exit 0, with identical data outputs (tiles and routes byte-identical). All six round-5 fixes are verified, and the regression sweep is clean. Two nits only.

## Round 7 — Poles from PR #1 (orchestrator check, not an independent review) — 2026-12-13
Small data change, checked by the orchestrator rather than a separate reviewer agent.
- Merged PR #1 (citywide Mapillary utility poles). Pipeline now reads `datasets/houston_utility_poles_15m.parquet`, clipped to the scoring bbox (D84). Fixed a CRS-tag mismatch that made the Mapillary path fail (EPSG:4326 vs OGC:CRS84).
- `bash pipeline/run.sh --skip-bronze`: exit 0. 29,539 Mapillary detections in bbox → 29,480 after dedupe with 481 Overture poles; 75% of blocks have pole exposure (was 3%).
- Routes: 851/851 identical block sequences and first legs to the previous build (poles never change routes). Route-end check PASS; flood checks 0 excess.
- Route poles: median 23, max 51 (was 0). 101 Avenue of Oaks: 14. Levels 42.4% low / 50.4% moderate / 7.3% high.
- App, poles step for 101 Avenue of Oaks: card "14 power poles within reach", dots drawn, 0 console errors. meta.json lists Mapillary's last-seen range and caveats; the "different years" note now includes the poles.
- Open: the card says "power poles" but Mapillary does not separate power from phone/cable poles (wording change queued for the UX plan).

## Round 8 — Redesign batch — 2026-12-13
Independent review of commits 08e2ffd, a179e96 (pipeline + gold) and 226bf50 (web) against `docs/redesign-plan.md` (incl. "Thomas's choices"), `docs/ux-addendum.md` (tone) and `docs/contract.md` "Redesign changes". Public MAAPNext flood polygons are Thomas's decision and are not a finding. Evidence is in `/tmp/claude-0/s/261542117081/scratchpad/review_r8/` (named below without the folder).

### What was checked
- **Pipeline.** `bash pipeline/run.sh --skip-bronze` was run twice; afterwards `git checkout -- web/data`. I compared `routes.json` with commit 295e2e6. I decoded and checked flood_pieces, canopy tiles, route_trees, places/addresses `nearest` and buildings `height_m`, and grepped for the naming.
- **App.** `uv run python web/serve.py 8765` ran in the background and was stopped at the end. With Playwright I ran a desktop (1366×860) and an iPhone 13 walk for 101 Avenue of Oaks, two random homes (seeded draw: 516 Fairbanks St, 413 Gale St) and 718 North Loop East. Each walk went landing → search → every story step → free map. For 101 Avenue of Oaks it also covered all 5 modes, scale-aware legends at z13/z15.5, the PDF, Start over and the info panel. I also tested:
  - browse → click a home;
  - the real Export button, with print stubbed;
  - reduced motion;
  - phone framing (48 checks, map key closed and open);
  - a blocked OpenFreeMap host and a blocked sprite only;
  - card counts against the data for 10 homes;
  - 3 PDFs.
- **Visual.** I read the palette (CSS variables, getComputedStyle), `document.fonts`, the map text fonts and all hex colors in css/js/style/icons, and ran `web/tools/check_colors.py`. I looked at the screenshots by eye.
- **Publishing.** I ran `bash web/build_site.sh`, built the preview into a scratch folder, served it with `python3 -m http.server` and loaded it once. I scanned the git history for secrets.

### Results (passing)
- **Pipeline: PASS.** Both runs exit 0. The rerun is byte-stable: md5 differs only for `meta.json` (`built_at`). `routes.json` is byte-identical to 295e2e6. The route-end check passes.
- **flood_pieces: PASS.**
  - 14,201 pieces; every `block_id` is in `blocks_scored`.
  - No piece and no per-block sum is longer than its block (max ratio 1.0000).
  - No duplicate block×zone; the shortest piece is 0.50 ft.
  - Lengths match `block_flood_zone` within 0.27 ft. The only extra rows there are 24 pieces under 0.5 ft, dropped by rule.
  - The tiles have `block_id`, `zone`, `on_route` at z10–16.
- **canopy.pmtiles: PASS.**
  - 342 PNG tiles, z12–16, bounds = BBOX, CC BY 4.0 attribution.
  - Decoded 4 tiles (z12/14/16): every non-transparent pixel is (79,122,58), alpha ∈ {0, 70…210 step 10}.
  - 0 pixels below 3 m with alpha, and 0 pixels at or above 3 m transparent (checked against an independent read of the EPSG:3857 CHM).
- **route_trees: PASS.** 493 unique crowns. For each of the 851 routes, the features listing it equal `counts.trees` (0 mismatches; sum 11,748 = 11,748).
- **Places: PASS on structure.**
  - Every home has 3 gas and 2 supermarkets, sorted. Straight-line `dist_ft` is within 30 ft of an independent haversine and is truly the nearest.
  - The 40 supermarkets are all real big-format brands (Aldi, Fiesta Mart, Food Town, H-E-B, Kroger, Randalls, Sellers Bros, Sprouts, Target, Trader Joe's, Walmart, Whole Foods Market). None is a corner store.
  - Lindale homes use only Fiesta Mart (4114 Fulton St; 1020 Quitman St) and Walmart (4412 North Fwy). The farthest nearest supermarket is 6,081 ft.
  - See finding 1 for gas.
- **buildings `height_m`: PASS.** The field is present at z13–16 (0–42.6 m). 92.3% come from Overture height, 34 from floors, 4,020 default to 6 m.
- **Naming: PASS** in the pipeline log ("road hierarchy") and in the web UI. `grep -ri criticality web/` finds only a code comment in `tools/make_fixtures.py`.
- **Landing copy: PASS (exact).** "HOUSTON POST-STORM ROUTE PLANNER" / "What's between you and your route out after a storm?" / "Enter a home address to find your route out of a neighborhood and what hazards to be aware of." / "Or browse the map and select a home" (`desk_00_landing.png`).
- **Browse: PASS.** It opens the free map at Lindale Park (z15.3) with "Click a home to plan its route out." and clickable home dots. Clicking 320 Kelley St starts that home's story at "Starting point", pitch 60 (`desk_browse_1_zoomed.png`, `desk_browse_2_clicked.png`). There is no neighborhood picker.
- **Story order: PASS.** Starting point (exact copy, title = address) → Your route out → Flood → Utility poles → Trees → Total exposure → Fuel and food → Explore. There is no buildings card.
- **Camera: PASS.** Pitch 60 at the start (bearing home → route end), a fly-along that ends at pitch 40, pitch 10 at the hazard steps, then flat. With reduced motion every step is pitch 0 / bearing 0 (`desk_reduced_*.png`).
- **Flood: PASS.** Street pieces are colored by zone over soft zone fills (`desk_aoaks_2_flood.png`).
- **Poles: PASS** on wording ("utility poles") and the CenterPoint line.
- **Trees: PASS.** Canopy raster plus counted-tree dots (`desk_aoaks_4_trees.png`).
- **Finale: PASS.** 3 pumps (coffee square) and 2 baskets (green circle), with distinct icons. The on-ramp symbol is replaced by the route-end arrow "To I-610".
- **Route look: PASS.** House icon. The route is a 3 px coffee line with an amber glow below the street colors, and the exposure color stays visible.
- **Legends: PASS.** Poles at z13 show "Zoom in to see all utility poles"; at z15.5 they show "Other utility pole" and "Home: click…".
- **Free map: PASS.**
  - The segmented control has Total exposure checked by default and Road hierarchy last.
  - The Start over and Export bubbles work: Start over goes back to the landing with the home cleared, and Export fires print once with a map snapshot.
  - There is no replay link.
- **Info panel: PASS.** It credits HCFCD MAAPNext "terms pending", Mapillary (CC BY-SA 4.0) and Meta/WRI (CC BY 4.0). It keeps "exposure, not a prediction", the different-years note and the road hierarchy explanation.
- **PDF: PASS on format.** It is 1 Letter page (612×792) for all 3 homes, with Fraunces and Work Sans embedded and no sources panel. It contains the palette, exposure streets, flood areas, canopy tint, house, 3 gas + 2 supermarkets, directions, legend and safety footer.
- **Card numbers: PASS** against routes.json/addresses.json for all 4 homes:
  - 101 AoO: 1,000 ft, 14 poles, 1 tree, "about 520 ft" High; Shell/Valero/Chevron 0.5 mi; Fiesta 1.0 mi; Walmart 1.3 mi.
  - Gale: 0.6 mi, 35 poles, 27 trees, 890 ft High, "3 blocks … high exposure" (verified against blocks_scored).
  - Fairbanks: 23 / 23 / 1,880 ft Moderate.
- **Console: 0 errors** in every normal run (8 walks, browse, reduced motion, PDFs, preview). The only errors are the expected `ERR_FAILED` when OpenFreeMap is deliberately blocked.
- **Palette and fonts: PASS.** CSS vars --paper #F4ECDD, --coffee #3B2A20, --ochre #D9A62E, --pencil #8A8175. Body bg rgb(244,236,221), text rgb(59,42,32). Fonts loaded: "Fraunces 600", "Work Sans 400" and "Work Sans 600". All map text uses Work Sans Regular/SemiBold. There are no purple or orange hexes left; #E8B04A is the specified glow.
- **Look by eye: mostly calm and coherent.** The 3D start is attractive and labels read well. The weak spots are the clutter where gas, route end and home meet, and the PDF (findings 1, 2, 10).
- **Colorblind check:** within-ramp separation is fine (exposure ≥ 15.9, flood ≥ 10.7). See finding 5 for across-ramp separation and contrast.
- **Publishing: PASS.**
  - `site/` is 37.5 MB (< 1 GB); the largest file is buildings.pmtiles at 9.3 MB; 0 fixtures and 0 `private/`.
  - The preview builder works (78.4 MB, 0 `.pmtiles`, `TILE_PROBE_EXT = '.tiles.json'`). Served with `http.server`, the trees step renders canopy, flood, buildings and roads with 0 errors and 0 4xx (`preview_trees.png`).
  - Git history (35 commits): no secrets or tokens. The only parquet files are `datasets/` public data.
- **Basemap blocked: PASS.** The app is ready in 0.5 s on a paper background with a toast, and all our layers draw (`desk_blocked_basemap_flood.png`). With only the sprite blocked, the map is fine (`desk_blocked_sprite.png`).
- **Phone framing: PASS (tight at the route step).**
  - In 42/48 checks the home and exit are well above the card top.
  - In the other 6 (route summary step), the home point is 8–18 px above the card and the route's lowest point is 3–12 px above it, so it is visible but tight.
  - Map key open/closed does not hide the home.
- **Privacy:** 0 requests to `private/` or `fixtures/`. The only external host is `tiles.openfreemap.org`. See finding 7.

### Failures
1. **major: the "3 nearest gas stations" are often 2 stations.** Exxon and "STAR STOP # 68" are the same station at 102 Cavalcade St (identical point). This affects **314 of 851 homes (37%)**, including random home 413 Gale. Its card reads "Gas: Exxon 0.4 mi west / Gas: STAR STOP # 68 0.4 mi west". On the map the two pumps are stacked, one label is dropped and they cover the "To I-45" route end (`crop_gale_finale.png`, `desk_gale_6_finale.png`, `pdf_gale-1.png`).
   - The gas pool has 138 pairs within 40 m (e.g. Exxon/Honey Farms, Chevron/Exxon at 5505 Lockwood).
   - It also has non-stations: "Airline and Gulf Bank", "Electric Charging Station", "Charge Up 35".
   - Supermarkets are deduped within 650 ft (D89), but gas is not. Plan §4 is not met for those homes.
2. **major: the PDF field map does not show the home and route legibly.**
   - **413 Gale St:** the "Your home" label is clipped at the top edge of the map image (`pdfzoom_gale_top2-1.png`). The route line is hidden under the 35 pole dots, and the gas pumps overlap the "To I-45" arrow.
   - **101 Avenue of Oaks:** the house icon and the route-end arrow cover the whole 1,000 ft route, and "Your home" overlaps the Shell pump (`pdfzoom-1.png`).
   - The plan (§5) asks for the route as a glow under the hazard coloring, pole dots along the route and a highlighted house. The framing (`fitBounds` on the places box, padding 50 px) leaves no room for the home label and does not keep the route readable.
3. **major: STATUS.md was not updated, and its privacy text is now false.** The plan ("Thomas's choices": "README/STATUS privacy text rewritten"; Files list) requires the rewrite. STATUS.md still says:
   - "The polygons are never committed or published";
   - "add ?flood=1 to see the private MAAPNext polygons";
   - "The Pages build is 19 MB, with no flood polygons";
   - "criticality/exposure toggle";
   - a story with a buildings step and an on-ramp finale.
   This handoff document now contradicts what is published.
4. **minor: highlighted pole dots do not match the card count.** In 10 of 10 homes checked there are more dots than the card says: 14 vs 18 (101 AoO), 23 vs 25, 35 vs 36, 31 vs 35… The card says "14 utility poles within reach" and the legend calls every highlighted dot "within reach of your route". D100 accepts this, but the reason is weak: the pipeline already ships `route_trees.geojson` for the same purpose, and trees match exactly.
5. **minor: the color check skips what the plan asks.**
   - The plan wants flood colors that "differ from the exposure ramp", but `check_colors.py` never compares the two. The pairs are dE00 6.8 (100-yr #C0503D vs high #A6432D) and 8.0 (500-yr #E8C35A vs moderate #D9A62E), below the producers' own rejection level (tritan 6.5 was rejected).
   - The glow #E8B04A vs moderate #D9A62E is dE00 4.1 (3.3 tritan), so under moderate streets the glow merges with them.
   - Contrast on paper is low for the 500-yr zone (1.44:1), ochre (1.89:1) and sage (1.93:1), but "contrast on paper" is claimed as checked.
6. **minor: legend rows for things that are not drawn (718 North Loop East).** The poles and trees story legends and the PDF legend list "Utility pole within reach of your route" and "Tree counted along your route", but there is no route (`fieldmap_nloop718.pdf`). Round 6 had a clean 718 PDF legend, so this is a small regression.
7. **minor: the public info panel and meta.json name the owner.** The text is "Zone polygons published on this site by Thomas's decision (2026-12-13)…" (`desk_11_info.png`). The same list also has a "Power poles — OpenStreetMap (via Overpass) … (date null)" row, which contradicts the "utility poles" wording and leaks a raw null.
8. **minor: README.md is not renamed.** Its title is still "Storm access map (Houston GIS capstone)"; plan §1 puts the name in the README.
9. **minor: no canopy in the 3D scene.** The plan ("tilted view with extruded buildings and canopy"; §6 "canopy as soft green drape") is not met: canopy appears only in the trees step and Trees mode, never in the pitched start or route views (`desk_aoaks_0_start.png`, `desk_aoaks_1_route.png`). D98 does not record this.
10. **minor: label and icon collisions.**
   - "To I-610"/"To I-45" text is crossed by hazard lines (`phone_aoaks_key_open_flood.png`).
   - The 718 house sits on the Shell pump: that "home" is the Shell station's own address, 40 ft away (`desk_nloop718_6_finale.png`).
   - Stacked pumps (finding 1).
11. **nit:**
   - `build_artifact_preview.py` treats any argument as the output folder and `rmtree`s it if it exists (`--help` created `./--help` in the repo; I deleted it).
   - `route_trees` `tree_id` is an int, but the contract says string.
   - 1 building has `height_m` 0 (Overture height 0 is kept).
   - Unused supermarket rows look wrong: Walmart at 1001 Avenida de las Americas (the convention center), and two Food Towns with the same address 2.5 km apart.
   - The flood card repeats its count in the first sentence.
   - On phones the route summary view is small (route about 90 px tall).

### Plan items not met
- §4 gas: 3 distinct nearest stations (finding 1).
- §5 PDF: route glow and pole dots legible, house highlighted (finding 2).
- "Thomas's choices": STATUS privacy text rewritten (finding 3).
- §1 name in README (finding 8).
- "Thomas's choices" / §6 canopy in the 3D view (finding 9).
- Flood colors checked against the exposure ramp (finding 5).

### Verdict: **FAIL**
3 major findings (1–3). Everything else in the batch matches the plan, with 0 console errors, byte-stable gold and unchanged routes. The fixes needed are small: dedupe gas stations (and filter out non-stations), reframe the PDF so the house label and the route are clear, and rewrite STATUS.md (and the README title).

## Round 9 — Redesign batch re-review — 2026-12-13
Independent re-review of f3f4ace, daf155a, 6867242 and 7caa6fb against `docs/redesign-plan.md`, `docs/ux-addendum.md` and `docs/contract.md` ("Redesign changes", "Round-8 fixes"). There were no producer notes under Round 8 in this file, so I checked against DECISIONS D107–D118 and the code. Public MAAPNext flood areas are a project decision and are not a finding. Evidence is in `/tmp/claude-0/s/261542117081/scratchpad/review_r9/` (named below without the folder); scripts are in `scratchpad/r9/`.

### What was run
- `bash pipeline/run.sh --skip-bronze`: exit 0 (`pipeline.log`). Self-check: "3 distinct points 851/851", "gas pairs within 40 m: 0", route-end check PASS. Only `meta.json` (`built_at`) changed. `routes.json` md5 is `aa418a52…`, the same as at 295e2e6. I then ran `git checkout -- web/data`.
- App: `uv run python web/serve.py 8765`, stopped at the end. With Playwright I ran full walks on desktop 1366×860 and iPhone 13 for 101 Avenue of Oaks, 413 Gale St and a seeded random home, 4819 Irvington Blvd (seed 9). Each walk covered landing → search → all 8 steps → Open the map → all 5 segmented modes → PDF (desktop) → Start over.
  - PDF plus story legends for 612 Canadian and 718 North Loop East.
  - Browse → click a home; reduced motion; OpenFreeMap blocked; info panel, fonts and palette; the initial phone free map.
- `bash web/build_site.sh`; the preview build into scratch, served with `python3 -m http.server` and loaded once; a git history scan.

### Round 8 findings
1. **Gas: RESOLVED.**
   - 278 stations. My own haversine pass finds the closest pair at 134 ft (Exxon/Citgo, i.e. 2 corners). 0 homes have fewer than 3 distinct stations or 2 within 131 ft. 0 homes have a listed station that is not one of the true 3 nearest. The largest `dist_ft` error is 10.5 ft.
   - Names are brand labels (Shell 66, Chevron 45, Valero 41, Exxon 32, …). Name regex hits for charger, bank, office, terminal or ATM: 0.
   - Spot checks match the cards and the data. 413 Gale: Exxon 0.4 / Shell 0.4 / Valero 0.5 mi (2,029 / 2,053 / 2,455 ft). 101 AoO: Shell, Valero, Chevron 0.5 mi. 612 Canadian: Valero 0.5, Shell 0.5, Exxon 0.5. 4819 Irvington: Valero 0.5, Shell 0.6, Shell 0.6.
   - Supermarkets: the convention-center Walmart is gone, and Food Town has 2 distinct addresses.
2. **PDF: MOSTLY RESOLVED.** All 4 PDFs are 1 Letter page with Fraunces and Work Sans embedded (`*_fieldmap.pdf`, `pdf_*-1.png`, crops from the 2880×1800 snapshot).
   - 101 AoO: house, "Your home", the 1,000 ft route and the arrow are all readable (`crop_aoaks_pdf_home.png`).
   - 612 Canadian (`crop_canadian_route.png`) and 718 (`crop_718_home.png`, "Your home (Shell next door)") are clear.
   - 413 Gale: the home label is no longer clipped and the route with its pole dots reads well. But the route end is still cluttered: the "To I-45" label sits on top of the Exxon pump (`crop_gale_pdf2.png`). See item 10.
   - New: only the nearest supermarket is drawn (finding N2).
3. **STATUS.md: RESOLVED.** It is rewritten:
   - the public flood decision, the redesign story order, 278 gas / 38 supermarkets, D1–D118;
   - medians of 23 poles and 13 trees, which match `routes.json`;
   - site 38 MB (measured 37.8 MB).
   - No `?flood=1`, "never committed" or "criticality" is left.
4. **Pole dots: RESOLVED.** `route_poles.geojson` features per route = `counts.poles` for 851/851 (`route_trees` also 851/851). Rendered `poles-route` dots = card count in all 6 walks (14, 35, 29).
5. **Color check: RESOLVED as asked, with residue (N1).**
   - `check_colors.py` now tests flood vs exposure (min 17.9 normal) and glow vs both. An independent CIEDE2000 (colour-science) reproduces 17.9 for #E53C5E vs #A6432D.
   - It still does not test the route line vs the flood colors, or the glow vs paper (N1, N5).
6. **718 legends: RESOLVED.** The story legends hold only "Your home" plus layer rows, and the PDF legend has no route, pole or tree rows (`nloop718_*.png`, `pdf_nloop718-1.png`).
7. **Names on the site: RESOLVED in visible text, with residue (N4).** No "Thomas" in the info panel, meta.json or index.html. The info panel has no null-date "Power poles" row. `grep -ri thomas site/` still hits `site/app.js` (a regex in `publicText`).
8. **README: RESOLVED.** The title is "Houston Post-Storm Route Planner (GIS capstone)" and the privacy text is current.
9. **Canopy drape: RESOLVED.** Canopy is visible at 0.32 at Starting point (pitch 60) and route summary (pitch 40 desktop, 25 phone), and at 0.6 in the trees step, in all 6 walks (`desk_*_1_start.png`, `desk_aoaks_2_route.png`).
10. **Label collisions: PARTLY UNRESOLVED (minor).**
    - Fixed: 718's house no longer sits on the Shell pump ("Shell next door").
    - Still there: for 413 Gale (the home named in round 8), the route-end arrow layer now draws over the nearest station. In the desktop finale the Exxon pump is under the "To I-45" label and its own label is dropped (`crop_gale_finale.png`). The PDF does the same (`crop_gale_pdf2.png`).
    - 414 of 850 homes with a route have a listed place within 250 ft of their route end, so this spot is common.
    - "To I-610"/"To I-45" are still split by a street line between "To" and the number (`crop_aoaks_flood_exit.png`, `desk_blocked_basemap.png`, `phone_gale_7_finale.png`).
11. **Nits: RESOLVED.**
    - The preview builder uses argparse. `--help` prints usage and creates nothing. It refuses `web/x` ("inside the repository") and a non-preview folder ("no .artifact-preview file", contents kept), and rebuilds over its own marker.
    - `tree_id` and `pole_id` are strings.
    - Buildings z16 minimum `height_m` is 3 (59,790 features).
    - The flood card no longer repeats its count.
    - The phone route summary is larger (`phone_aoaks_2_route.png`).

### Regression sweep (passing)
- **Card numbers match the data** for all 5 homes walked.
  - AoO: 1,000 ft / 7 blocks, 14 poles, 1 tree, "about 520 ft" High.
  - Gale: 0.4 mi flood (2,168 ft), 890 ft High, 35 poles, 27 trees, 3 high blocks.
  - Irvington: 0.7 mi, 1,320 ft Moderate, 29 poles, 21 trees, Fiesta 0.6 / 1.6 mi.
  - Canadian: 0.7 mi, 32 poles, 21 trees.
  - 718: on the feeder, Shell 40 ft.
- **Console:** 0 errors and 0 HTTP ≥ 400 in all 6 walks, the browse run, reduced motion, the PDFs and the preview. The only external host is tiles.openfreemap.org. There are 0 requests to `private/` or `fixtures/`.
- **Story and camera:**
  - Pitch is 60 → 40 (phone 25) → 10 → 0.
  - Start over returns to the landing with the search cleared.
  - Both bubbles are present.
  - Browse opens with "Click a home to plan its route out." Clicking a home dot started its story at pitch 60.
  - Reduced motion is pitch 0 / bearing 0 at every step.
  - The phone free map opens with the panel folded and the home visible (`phone_gale_free_initial.png`).
- **Basemap blocked:** ready in 0.55 s, with the toast "Basemap unavailable…" and all our layers drawn. The only console error is the expected `ERR_FAILED`.
- **Fonts and palette:** Fraunces 600, Work Sans 400/600 loaded. Map text uses only Work Sans Regular/SemiBold. CSS vars are #F4ECDD / #3B2A20 / #D9A62E / #8A8175. The landing, story cards, exposure map and finale look calm and coherent. The flood view does not (N1).
- **Site:** 37,807,391 bytes. The largest file is buildings.pmtiles at 9.3 MB, nothing is over 100 MB, and there are 0 fixtures or `private/`.
- **Preview:** 78.7 MB, 0 `.pmtiles`, `TILE_PROBE_EXT = '.tiles.json'`. Loaded via http.server at the trees step: canopy, route, dots and roads render with 0 errors and 0 4xx (`preview_trees.png`).
- **Git history (40 commits):** no tokens or keys. The only hits are env-only `MAPILLARY_TOKEN` code and the anonymous DuckDB `SECRET ''`. `git status` is clean apart from this append.

### New findings
- **N1 — major: the flood colors leave the Drafting table palette, and floodway streets look like the route.**
  - D111 picked #E53C5E (raspberry), #F3EA78 (lemon) and #3A1424 to clear the 15 dE00 bar. On screen the flood step and Flood mode read as hot pink and highlighter yellow over pink fills, not "deep oxblood / red-brick / gold / pale ochre" that "sit in this palette" (plan, Look). See `desk_aoaks_3_flood.png`, `desk_irv_3_flood.png`, `desk_irv_free_flood.png` and `phone_aoaks_free_flood.png`. This is the one screen that breaks the calm, refined look the plan's visual sign-off asks for.
  - The floodway street color #3A1424 is close to the route line #3B2A20: dE00 15.9 normal, 8.8 deutan, 8.4 tritan. `check_colors.py` never tests route vs flood. In Flood mode the dark floodway segments along the bayou look like route lines, and the two legend chips look almost the same.
  - Smaller point: Community #958378 vs pencil #8A8175 is dE00 5.0.
  - Fix: pick flood colors from the warm palette (e.g. a brick/oxblood family plus a muted gold), separated by value and hatch or width if needed. Add route line and paper to the cross checks.
- **N2 — minor: the PDF maps only the nearest supermarket.** `nearestBbox({print:true})` slices groceries to 1. The directions list both, so "Supermarket: Walmart 1.3 mi" (AoO) and "Fiesta Mart 1.6–1.7 mi" (Canadian, Irvington, Gale) have no icon on the map. Round 8 PDFs had both, and D104/D113 do not record this change.
- **N3 — minor: route-end collisions (item 10 above).** The arrow and label cover the nearest gas pump for Gale in the finale and the PDF, and street lines split the "To I-…" labels.
- **N4 — minor: the owner's name still ships in the public site.** `site/app.js` `publicText()` contains `/…by Thomas['’]s decision/` and `/Thomas['’]s (decision|call)/`. meta.json no longer needs it, so this is dead code that publishes the name. Remove it.
- **N5 — minor: the route glow is no longer the plan's "soft amber glow".**
  - D111 changed it to cream #FFFCF2, which is dE00 4.1 from the paper (#F4ECDD), so on plain paper the glow nearly disappears. It only shows over buildings and colored streets.
  - The README still says the glow is "drawn below the street colors as a light cream halo", which is accurate. But the plan's Drafting table spec names amber, so this needs the owner's OK or a warmer halo that still clears the exposure ramp.

### Verdict: **FAIL**
1 major (N1) plus minors N2–N5. The round 8 majors are fixed:
- gas is deduped and correct;
- the PDF home, label and route are legible;
- STATUS and README are rewritten.

The pipeline is byte-stable, routes are unchanged, there are 0 console errors and publishing is clean. What blocks a PASS is the new flood palette: it is off-brand and its floodway color is too close to the route line under color-vision deficiency. Re-pick the flood colors inside the warm palette and add route line vs flood and glow vs paper to `check_colors.py`. The minors are small: map the second supermarket in the PDF, keep the route-end label off the pumps, and drop the name regex from app.js.

## Round 10 — Redesign batch re-review — 2026-12-13
Independent re-review of 02cdcd9 ("Web round 9") against `docs/redesign-plan.md` (Drafting table), `docs/ux-addendum.md`, `docs/contract.md`, DECISIONS D119–D121 and the orchestrator's color ruling (flood vs exposure needs only 8 dE00 in normal vision; zones ≥ 12 from each other under every CVD simulation; every zone ≥ 15 from the route line; glow ≥ 10 from paper and from exposure; colors must look like the warm palette). Evidence is in `/tmp/claude-0/s/261542117081/scratchpad/review_r10/` (named below without the folder); scripts are in `scratchpad/r10/`.

### What was run
- `web/tools/check_colors.py`: exit 0, "cross checks: PASS". I recomputed every pair independently with colour-science 0.4.7 (CIEDE2000 + Machado 2009 matrices, severity 1.0, in linear RGB; `r10/cols.py`). Every number matches the tool to 0.1.
- App: `uv run python web/serve.py 8765`, stopped at the end. With Playwright I ran full walks on desktop 1366×860 and iPhone 13 for 101 Avenue of Oaks, 718 North Loop East and a seeded random home, 412 Kelley St (`random.seed(10)` over `addresses.json`). Each walk covered landing → search → all 8 steps → Open the map → all 5 segmented modes → PDF (desktop) → Start over. I also ran:
  - the 413 Gale PDF and finale;
  - browse → click a home, reduced motion, basemap blocked, info panel and fonts;
  - an N3 sample of 10 random homes (seed 2026) out of the 414 homes with a listed place within 250 ft of their route end, plus Gale. Desktop finale (deep link `?step=finale`), iPhone finale (deep link), and the iPhone scroll path for Gale and 710 English.
- `bash web/build_site.sh`, the preview build in scratch (served with `python3 -m http.server` and loaded once), `bash pipeline/run.sh --skip-bronze`, and a git history scan.

### Open items
1. **N1 (flood colors): RESOLVED (residue in N6).**
   - Numbers, reproduced independently:

     | Check | normal | protan | deutan | tritan | Need |
     |---|---|---|---|---|---|
     | Zones vs each other | 22.6 | 22.6 | 17.7 | 17.5 | ≥ 12 |
     | Zones vs route line #3B2A20 | 24.9 | 20.0 | 19.5 | 15.1 (floodway) | ≥ 15 |
     | Flood vs exposure | 8.7 (#D43125 vs brick) | — | — | — | ≥ 8 normal |

     The old 8.4–8.8 floodway-vs-route problem is gone.
   - Look: the flood step and Flood mode now read as warm brick-red / mustard / taupe over salmon and cream shading, not hot pink and highlighter (`desk_aoaks_3_flood.png`, `desk_kelley_free_flood.png`, `phone_aoaks_3_flood.png`). The coffee route stays clearly separate on red streets with its honey halo.
   - Shared view: I verified the producer's claim. All 4 PDFs show flood only as soft area fills under exposure-colored streets, and the PDF legend says "Flood area: …" (`pdf_desk_aoaks-1.png`, `pdf_gale-1.png`). In the app, flood-colored streets appear only in the flood step and Flood mode.
2. **N2 (PDF supermarkets): RESOLVED.** Every supermarket listed is drawn in all 4 PDFs.
   - The second one is off-frame in each case and gets an edge arrow with its name and distance, which match the data: "Walmart 1.3 mi" (AoO, 7,100 ft), "Walmart 1.4 mi" (Kelley, 7,210), "Walmart 1.5 mi" (718, 7,830) and "Fiesta Mart 1.7 mi" (Gale, 9,122).
   - The list line says "off this map, the arrow at its edge points to it" (`crop_aoaks_pdf_top.png`, `crop_gale_pdf_edge.png`).
   - All PDFs are 1 Letter page with Fraunces and Work Sans embedded. See N8 for a small legend problem.
3. **N3 (route-end labels): PARTLY UNRESOLVED (minor).**
   - 413 Gale desktop finale: "To I-45" sits under the arrow, clear of the Exxon and Shell pumps (`desk_n3_gale_crop.png`).
   - 413 Gale PDF: "To I-45" sits left of the arrow, clear of both pumps (`crop_gale_pdf_end.png`).
   - 10-home sample, desktop finale: the label is clear of every pump and basket in 10/10 (`n3_montage.png`).
   - iPhone deep link (`?step=finale`, a documented URL option): the house icon covers "To I-45" in 5 of 11 (Gale, 511 Gale, 606 and 512 Canadian, 317 Moody: "T[house]5", "To [house]"). Pumps also overlap the arrow or house in 3 (710 English, 614/712 Milwaukee). See `phone_n3_gale_full.png`, `n3_phone_montage.png` and `phone_n3_s6_crop.png`.
   - iPhone scroll path: Gale's "To I-45" is clear, but the house covers the "Shell" label ("She[house]", `phone_scroll_413_Gale_finale.png`). 710 English is clean (`phone_scroll_710_English_finale.png`).
   - Street lines still split the label between "To" and "I-…" in the flood step: AoO desktop and phone, and Gale desktop (`crop_aoaks_flood_exit.png`, `crop_gale_flood_exit.png`, `phone_aoaks_3_flood.png`). A red street shows through the word gap. The 5 px halo does not cover it, most likely because MapLibre caps the SDF halo. A non-breaking space, or a paper text box (`icon-text-fit`), would fix it.
   - The house icon is anchored at the bottom and drawn above its point, but declutter/placeEndLabel treat it as a circle at the point. That is the likely cause of both phone overlaps.
4. **N4 (names on the site): RESOLVED.**
   - `publicText` is now the identity function.
   - After `build_site.sh`, `grep -ri thomas site/` hits only "UNIVERSITY OF ST THOMAS" in `all_areas.geojson` (a place).
   - The site has 0 hits for the owner's surname, GitHub handle or e-mail, and 0 e-mail addresses at all.
5. **N5 (route glow): RESOLVED.** Pale honey #F5D9A0 at 0.9 is 12.9 / 13.2 / 12.8 / 10.8 dE00 from the paper and ≥ 12.0 from every exposure color (independent recompute). On screen it reads as the plan's soft amber halo on plain paper and under colored streets (`desk_kelley_2_route.png`, `desk_aoaks_3_flood.png`). The README matches it.
6. **Round 8 item 10 leftovers:**
   - The Gale pump collision is fixed on desktop and in the PDF, but on the phone the house covers a label (see N3).
   - The "To | I-…" split by street lines is NOT fixed (see N3).

### Regression sweep (passing)
- **Card numbers match the data** (`routes.json`, `addresses.json`):
  - AoO: 1,000 ft (998) / 7 blocks, flood 1,000 ft (518 High + 481 Moderate), "about 520 ft" High, 14 poles, 1 tree, no high blocks. Shell / Valero / Chevron 0.5 mi, Fiesta 1.0, Walmart 1.3.
  - Kelley: 0.3 mi (1,582 ft) / 4 blocks, 0.3 mi flood, "about 1,000 ft" High (997), 14 poles, 11 trees, 1 high block. Shell / Chevron / Valero 0.3 mi, Fiesta 1.1, Walmart 1.4.
  - 718: on the feeder, Shell 40 ft (37), Chevron 430 (432), Valero 690 (694), Fiesta 1.2, Walmart 1.5.
  - Gale: 0.6 mi / 14 blocks, 0.4 mi flood, 890 ft High, 35 poles, 27 trees, 3 high blocks.
  - Rendered `poles-route` dots equal the card count (14 / 0 / 14).
- **Console:** 0 errors and 0 HTTP ≥ 400 in all 6 walks, the Gale PDF run, browse, reduced motion, the 22 N3 page loads and the preview. Hosts are only localhost and tiles.openfreemap.org. There are 0 requests to `private/` or `fixtures/`.
- **Story:**
  - Pitch is 60 → 40 (phone 25) → 10 → 0. Canopy is at 0.32 in 3D and 0.6 in trees.
  - Start over returns to the landing with the search cleared and no query string. Both bubbles are present.
  - Browse: "Click a home to plan its route out." Clicking a home dot started its story at pitch 60.
  - The 5 free-map modes each show the right legend title.
  - **Phone:** the home and the route stay above the card at every step for all 3 homes. For example, AoO flood has the home at y 270 and the route at y 97–283, with the card top at 331.
- **Reduced motion:** pitch 0 / bearing 0 at start, route, flood and finale (`desk_reduced_start.png`).
- **Basemap blocked:** ready in 0.53 s, with the toast "Basemap unavailable: showing streets on a plain background." All our layers are drawn. The only console error is the expected blocked request (`desk_blocked_basemap.png`).
- **Fonts and palette:**
  - Fraunces 600 and Work Sans 400/600 are loaded. Map text uses only Work Sans Regular/SemiBold.
  - CSS vars are #F4ECDD / #3B2A20 / #D9A62E / #8A8175.
- **Site:**
  - 37,811,536 bytes. The largest file is buildings.pmtiles at 9.3 MB, so nothing is over 100 MB.
  - It has 0 fixtures and no `private/`.
  - I removed `site/` afterwards. It is gitignored.
- **Preview:** 78.7 MB with 0 `.pmtiles`. Loaded once at the Gale trees step: canopy, route, dots and roads render with 0 errors and 0 4xx (`preview_trees.png`).
- **Pipeline:** `--skip-bronze` exit 0. Self-check: 851/851 distinct routes, route-end PASS, gas 851/851 distinct, 0 pairs within 40 m. `routes.json` md5 is `aa418a52…`, identical to 295e2e6. Only `meta.json` `built_at` changed, and `git checkout -- web/data` restored it.
- **Git:** 42 commits scanned. 0 token, key or private-key patterns, and no `.env` or credential files. `git status` is clean apart from this append.

### New findings
- **N6 — minor: the floodway color reads purple.** #732B5B has hue 341° (LCh 30/40/341), so in Flood mode and the flood legend it reads as plum, and the PDF chip as lilac (`phone_kelley_free_flood.png`, `pdf_desk_aoaks-1.png`). The plan names "deep oxblood" for the floodway, and its visual sign-off says "no purple/orange left". D119 records aubergine as a deliberate choice. The other 3 zones and the glow sit well in the palette. It is minor because it is dark, used on few streets, and passes every numeric bar. Fix: an oxblood (hue ~15–25°) that keeps ≥ 15 from the coffee route under tritan, or an owner sign-off on aubergine.
- **N7 — minor: phone finale icons and labels overlap** (see N3 for the evidence).
  - The house covers "To I-45" (5 of 11 deep-link finales) or a place label ("Shell" on the 413 Gale scroll path; also 503 Kelley on desktop, `desk_n3_s2_crop.png`).
  - Pumps overlap the arrow or house in 3 of 11 phone finales, against the declutter promise that "icons never sit on each other".
  - Likely cause: the house footprint is modelled as a circle at its anchor point.
- **N8 — minor: the PDF edge arrow reuses the route-end symbol.**
  - The supermarket edge arrow is the same circled arrow the legend defines as "To I-610/I-45: where your route meets the freeway". A reader can take "Walmart 1.3 mi" for a second route end, even though the name label and the list line explain it.
  - On 718, which has no route, the arrow has no legend row at all.
  - Fix: a different glyph (e.g. a plain chevron or a basket with an arrow), or a legend row "Supermarket off this map".
- Note (not a finding): glow vs the 500-year gold is 5.5 dE00 under tritan. The glow sits under the coffee line, so this does not affect reading.

### Verdict: **PASS**
No blocker or major is open:
- N1 is resolved: the flood palette passes every bar of the ruling and now reads warm, and the shared-view claim holds.
- N2, N4 and N5 are resolved.
- N3 remains partly open as a minor: the label is clear on desktop and in the PDF, but on the phone the house overlaps it, and street lines still split it in the flood step. N6–N8 are new minors.

Recommended before release: fix the house footprint in declutter (N3/N7), stop the "To | I-…" split, give the edge arrow its own symbol (N8), and either re-pick the floodway as oxblood or get the owner's OK on aubergine (N6).

## Round 11 — Round-10 minors (orchestrator check, not an independent review) — 2026-12-13
Polish after the Round 10 PASS, checked by the orchestrator from the producer's evidence (scratchpad/r11/).
- N3/N7 labels: 11 phone finales (`n3_phone_montage.png`) and desktop finales show no overlap of house, "To I-…", pumps or place labels; "To I-…" sits in a paper box with non-breaking spaces. Some pump names are hidden where there is no room (by design, D122).
- N8: off-map supermarket gets its own green double-chevron pointer at the map edge, labeled "2nd Fiesta Mart, 1.7 mi" for 413 Gale, with a legend row; PDF still one page.
- N6 left open by design: no true oxblood passes the route-line and CVD bars; floodway stays #732B5B (aubergine). Alternative #8B5458 (dusty rosewood) passes all bars but is lighter; one-line change if the owner prefers (D124).
- Verdict: release.

## Round 12 (UX round 2) — reviewer — 2026-12-13
Independent review of the uncommitted web changes for docs/citywide-plan.md A1–A3 (web/app.js, style.css, index.html, README.md; DECISIONS D125–D128) against the current pilot web/data (851 homes). Evidence: scratchpad/review12/.

### What was run
- **Pitched start (A1):** 4 homes (101 Avenue of Oaks NW, 413 Gale S, 4707 Irvington SE, 718 North Loop East zero route) chosen through the landing search, desktop 1280×800 and iPhone 13, each with and without `reducedMotion: 'reduce'` (16 runs).
- **Scroll-linked story (A2):** 413 Gale, every card transition in 20 scroll steps (148 samples per run), desktop and phone, with and without reduced motion; card opacity and the paint opacity of roads / roads-b / flood / canopy / poles / trees / route / icons at each step; mid-transition screenshots; a fast jump sequence (end → top → trees → route); a slow scroll back to the top; a ±37 px oscillation across a midpoint.
- **PDF (A3):** 11 PDFs through the app's own export button (`window.print` stubbed, then `page.pdf({format:'Letter'})`): longest route (612 Canadian), most flood length (603 Gale), most blocks and poles (4707 Irvington, also exported from the story's end step on desktop and phone), most trees (604 Gale), most flood zones (502 Canadian), zero route (718 North Loop East), two ordinary homes (101 Avenue of Oaks, 105 Kelley), and 612 Canadian from a phone. Page count with pypdf, pages rendered with pdftoppm and inspected.
- **Regressions:** browse → click a home (desktop click, phone tap), Skip, the 5 free-map modes, info dialog, Start over, search again; console errors and HTTP ≥ 400 in every run; tone wording.

### Passing
- **A1 pitched start:** Starting point pitch is 55 in all 16 runs. The bearing equals home → route end to within 0.1° (AoO 351.1, 413 Gale 250.8, Irvington 269.3; 718 has no route, so the bearing is 0). The route summary is at pitch 45 with the same bearing. 2.5 s later it is still 45, so nothing resets to flat. Reduced motion: 1–2 camera `move` events per step (jumps), no fly-along, and the tilt is kept. Without reduced motion the start eases (phone pitch 26–40 at 0.4 s) and the fly-along runs. The home is clear of the card at the start (desktop x 756 vs card right 414; phone y ≈ 302 vs card top 371). The 3D start view reads well (`pitch_desk_413_Gale_start.png`, `pitch_phone_4707_Irvington_start.png`).
- **A2 scroll-linked:**
  - Card opacity moves 0.25 → 1 in steps of ≤ 0.12 per 5 % of scroll.
  - Overlays (flood fill and pieces, canopy, route line, place icons) follow t continuously.
  - Street colors cross-fade: the incoming pair rises 0 → 1 over about 4 steps and the outgoing pair falls over about 4 steps, with both at full strength in the middle. The largest single step is 0.36 (phone), never 0.3 → 1. The only 1 ↔ 0 flips are the pair hand-over at t ≈ 1, where the same look moves from `roads-b` to `roads` in one call, so it is visually identical.
  - Mid-points stay readable (`scroll_desk_mid_route-flood.png`, `scroll_desk_mid_trees-total.png`, `scroll_phone_mid_flood-poles.png`).
  - The step and camera switch at t ≈ 0.5 with eased moves (1.2 s). Reduced motion: the same opacity curves, the camera jumps, and there is no lift.
  - Fast jumps settle on the right step (route, pitch 45). Scrolling back to the top restores the start view at pitch 55.
  - 0 console errors.
- **A3 PDF:** all 11 PDFs are exactly 1 page (612×792 pt, one `/Type /Page`).
  - Gas and supermarket lists are gone. The legend is two rows at 7 pt, and the safety footer is intact.
  - "On your way out" numbers all match routes.json / addresses.json:
    - Lengths, for example 3750 ft → 0.7 mi, 998 → 1,000 ft, 451 → 450 ft.
    - Flood length per zone, for example High 891 → 890 ft, Moderate 2403 → 0.5 mi, Community 34 → 30 ft.
    - Poles 51/42/35/32/31/14/7 and trees 35/35/26/21/28/1/0.
    - Nearest gas and supermarket as the minimum `dist_ft`, matching my haversine within 0.5 % and the compass word (e.g. Irvington Valero 2707 ft → 0.5 mi north, Fiesta 3011 → 0.6 mi southwest; 718 Shell 37 → 40 ft north).
  - The "Off-map supermarket" legend row appears only with a drawn edge pointer.
- **Regressions:**
  - Browse → click (desktop) or tap (phone, zoomed in) a home starts its story at pitch 55.
  - Skip → free map at pitch 0. The 5 modes show the right legend titles and layers.
  - The info dialog opens and closes. Start over returns to the landing with the search cleared and no query string. Searching again gives pitch 55.
  - 0 console errors and 0 HTTP ≥ 400 in all runs.
  - Wording: the only "closed" hits are "never marks a road closed". The print footer is unchanged.

### Findings
- **R12-1 — major: phone route summary is a sliver above the card, and its start is partly under the card.**
  - On iPhone 13 the route step (pitch 45, phone bottom padding about 634 px) fits the whole route into a band of about 80–90 px directly above the card top (296), at zoom 13.2–13.3 for the longer routes:
    - 4707 Irvington: route y 208–297 and 12 of 52 route vertices under the card. The first leg south from the home, about 250 ft, is hidden (`pitch_phone_4707_Irvington_route.png`).
    - 612 Canadian: route y 209–294 with the home anchor at 296.
    - 101 Avenue of Oaks: route y 214–289.
  - The top two thirds of the screen show unrelated neighborhoods, and "Your home" sits on top of the route line.
  - Round 10 had the route at y 97–283 above a card at 331. This regresses that check, and it misses the brief's "home and route visible, not hidden behind the card".
  - Desktop is fine: route y 258–579, nothing under the card.
  - Fix: on phones, give the summary less zoom-out at pitch (or a pitch of about 35) and cap the bottom padding so the route fills the space above the card.
- **R12-2 — minor: the step flips back and forth with no hysteresis.** A ±37 px scroll across the midpoint switched route ↔ flood 6 times in 2.4 s. Each switch starts a camera move, and re-entering "route" restarts the full fly-along. A finger resting near a midpoint on a phone makes the camera ping-pong. Fix: a small dead band (e.g. switch at t > 0.55 going forward and t < 0.45 going back).
- **R12-3 — minor: the zero-route PDF clips a direction line mid-text.** 718 North Loop East: "Your home is right on North Loop East Frontage Road, …" is cut by the one-line ellipsis rule. The rest is in the metrics, but the brief says nothing is clipped mid-text. Let the single zero-route line wrap, or shorten it to "Already at freeway access".
- **R12-4 — minor (pre-existing, not from this batch):**
  - The fly-along swings the bearing about 120° and back for some homes (413 Gale: −109 → 128 → −106).
  - On a phone, browse opens at zoom 13.2, below the homes layer's minzoom of 14.5, so "Click a home to plan its route out" has no dots until the reader zooms in. This belongs to A4 / section B.
- Note: about 22 % of the PDF page stays blank under the footer. The map could be taller, but this is not required.
- Limits: frame smoothness on a real phone was not measurable here (headless software GL). The code is rAF-throttled, and per-frame work is limited to paint-opacity changes.

### Verdict: **FAIL**
A1 (tilt, bearing, reduced motion), A2 (continuous card and layer fades, eased camera) and A3 (always one page, correct metrics, compact legend) all pass. The verdict is FAIL on R12-1 alone: the phone route summary regresses visibility, which the brief explicitly asked to check. R12-2 and R12-3 are quick fixes to make in the same pass.


## Round 14 (citywide pipeline) — reviewer — 2026-12-13

Reviewer: independent agent. Scope: `pipeline/*.py` changes, the gold v2 outputs in `web/data`, `docs/contract.md` "v2 citywide", D140-D150. Pipeline code and outputs were not edited. Scratch work is in `/tmp/claude-0/s/261542117081/scratchpad/review_pipe/`.

### What was run
- Code review of `git diff HEAD -- pipeline docs`: freeway rule, routing, trees chunking, flood chunking, gold writer.
- Independent v2 reader (`reader.py`), written from the contract text only:
  - Grid key from lon/lat; all 852 block shards and 318 home shards loaded; `block_ranges` lookup checked.
  - Next-hop walk of **every** home (615,681 routes).
  - `ho` recount, `fz` vs `fl`, next-hop cost chain at every block end, node coordinates, and `len` vs decoded geometry (20,000-block sample).
- Stratified geometry walk (`geom_chk.py`): 2,500 homes, about 5 per area.
- Search check (`search_chk.py`): 2,154 homes, 4 per area across 543 areas.
- Pilot comparison against `data/pilot_ref` v1 `routes.json` / `addresses.json` (`pilot_cmp.py`), with my own along-route counts.
- Freeway-rule checks:
  - Overture 2026-11-18.0 motorway/trunk segments re-queried for a ring around the bbox.
  - A major-road Dijkstra for a 60-home sample in ZIP 77336/77345/77532.
  - A re-run of the reverse Dijkstra on the gold graph with entries changed (`spo3.py`, `frmiss3.py`).
  - Maps: `spo.png`, `northeast.png`.
- `bash pipeline/run.sh --from gold` re-run (266 s + check 14 s, exit 0), with sha256 of all 1,182 files compared before and after.

### Passing
- **Walk:**
  - 615,681 routes walked plus 1,303 zero-length routes. Every walked route ends on an `x = 1` block, and `exit == xb`.
  - 0 cycles, 0 dead ends, 0 non-adjacent hops and 0 one-way violations (first leg included).
  - `ca`/`cb` = `s` + next cost on all 1.36 M block ends.
  - Stratified geometry: max gap between consecutive blocks 0.36 ft; route length from geometry within 1% for 2,500/2,500.
  - Home to snapped point: p50 87 ft, p99 217 ft.
- **Counts:**
  - `ho` matches my recount for all 679,592 blocks, once the first (snapped) block is counted. See minor m6.
  - No-route homes: 3,049 = 1,128 with `blk` null + 1,921 snapped. This matches D142.
- **Search:** sorted; 2,154/2,154 sampled labels found via the cell lists and then in the shard. "avenue of oaks" finds "Avenue of Oaks Street".
- **Size:** 340.3 MB in 1,182 files. The largest file is `roads.pmtiles` at 59.1 MB; the largest shards are 0.66 MB (blocks) and 0.55 MB (homes); `search.json` is 0.75 MB.
- **Byte-stable:** after the gold re-run, all files are identical except `meta.json` (`built_at`).
- **D150 verified independently:** 851/851 identical routes (same first block, same driven blocks in order, same exit, length within 1 ft). My own contract counts give flood within 2 ft 851/851, poles same 849/851 (515 Moody 39 vs 38, 304 Sue 21 vs 20) and trees same 451/851 (all within 3).
- **D141 pilot numbers verified:**
  - Frontage 550 → 548 and entries 692 → 696.
  - The 2 lost blocks are `Eastex Freeway Frontage Road` with class secondary + subclass link, excluded by `subclass <> 'link'`. There are 22 such blocks citywide, so this is harmless.
  - The 6 new entries are Hardy Toll Road ramps.
- **Data sanity:**
  - 374,813 scored blocks; total_pct 0-98.8; low/moderate/high = 50.1/40.6/9.3% of blocks.
  - flood_exp 0-3; zone feet never exceed block length; tree crown max 40 m (< the 150 ft prefilter).
  - 2,698 gas stations and 438 supermarkets (brands look right).
  - 557 areas; every home has an area; area home sums = 620,033.
- **Code:** no secrets (Mapillary token read from the environment only); no CI or scheduled refresh. The trees chunk core/margin logic and the per-chunk flood exclusivity are sound. Units are ft (EPSG:2278 / flat projection).

### Findings
- **R14-1 — major: Beltway 8 and SH-249 feeders are not freeway entries where the mainline is the tollway.**
  - Cause: `name_ok` needs the frontage name to contain the mainline name with direction words stripped ("Sam Houston Tollway", "Tomball Tollway"). The feeders are named "West Sam Houston **Parkway** North" and "Tomball Parkway", so they fail the match. They only pass where the mainline is labelled "Beltway 8".
  - Effect: 1,325 one-way blocks within 150 ft of the mainline (more than 80% of their length) are not entries: 1,139 next to "Sam Houston Tollway" and 175 next to Tomball/249. 59,486 homes (9.6%) drive along one of them before a "Sam Houston Tollway on-ramp".
  - With them made entries, 84,799 routes change: shorter by median 1,219 ft, mean 2,048 ft, p90 4,598 ft.
  - This contradicts D141's own stated example. The exit names are also inconsistent: "Sam Houston Tollway on-ramp" vs "(Beltway 8 feeder)" for the same road.
  - Fix: match on route names and refs as well (Beltway 8 / Sam Houston), or a Parkway↔Tollway alias. Then re-check the counts.
- **R14-2 — major: the network bbox cuts off the SH-99 Grand Parkway interchanges, so Huffman routes are artifacts.**
  - The bbox edge is N 30.138 / E −95.044. Overture has SH-99 links at about (−95.18, 30.145), (−95.16, 30.149), (−95.10, 30.151), (−95.07, 30.15) and (−95.03, 30.10), all just outside it.
  - 3,012 homes in 77336 (Huffman) have an outside ramp at least 1 mi closer in straight line than their current exit (mean 6.7 vs 10.1 mi).
  - Major-road Dijkstra, 12 sampled 77336 homes: pipeline 11.3 mi, in-bbox best 10.1 mi, outside SH-99 ramps 8.6 mi. One home goes from 15.5 to 7.2 mi.
  - Kingwood (77345) is **not** an artifact: major-road check 6.0 mi vs pipeline 5.8 mi to US-59, with SH-99 farther (9.4 mi). US-59 feeders exist all along Kingwood (366 entry blocks up to 30.138). Its long routes reflect real distance; no freeway entries are missed there.
  - 77532: about 7.5 mi in-bbox vs 10 mi outside, so it is fine.
  - Fix: extend the network/download bbox north and east (e.g. +10 km), or add all motorway/trunk links within ~10 km of the city.
- **m1 — minor: "South Post Oak Road" is a real freeway stub with the wrong label.**
  - It is a real freeway stub that feeds the I-610 West/South Loop interchange (see `spo.png`), so these are real entries.
  - The label is wrong: 6,297 homes see "South Post Oak Road (South Post Oak Road feeder)". Without it they would use the I-610 South Loop frontage, +0.45 mi on average.
  - Fix: label short unlabelled motorway components after the labelled mainline they connect to.
  - Similarly, "freeway" is used for 14 unnamed mainline blocks (25 mi, e.g. managed lanes) and 9 links, but only 2 homes use "freeway on-ramp".
- **m2 — minor: about 1,858 no-route homes are fixable.**
  - Of the 1,921 snapped-but-no-route homes, 1,820 sit on isolated pieces (567 components, mostly 2-node service/unknown stubs; only 1% are on the home's own street). Another 101 are one-way traps: 87 on service roads and 12 on Chevy Chase Dr.
  - 1,858 of them have a routable non-freeway street within 600 ft, 854 of them within 200 ft.
  - Fix: snap only to blocks whose nodes can reach an entry.
  - Of the 1,128 null-block homes, only 1 has a routable street within 600 ft.
- **m3 — minor: 25 homes' stored lon/lat map to a neighbouring cell by the contract formula.** The cell was computed before rounding to 6 decimals; e.g. lat 29.671 is in `10_6`, but the formula gives `_7`. Fix: compute the key from the rounded values.
- **m4 — minor: 402 routes have `rlen` 1.0-1.19 ft off the walked sum.** The contract promises within 1 ft. Either loosen the contract to 1.5 ft or compute `rlen` from the rounded `len`.
- **m5 — minor: `fl` defects in a few blocks.**
  - 34 blocks have zero-length intervals (`[1,1,z]`, which breaks t0 < t1).
  - Block 194237 has duplicated overlapping intervals: they sum to 1,684 ft on a 1,273 ft block, so the browser over-counts first-leg flood there.
  - 2 blocks have `fl` but `fz` null.
- **m6 — minor: contract wording for `ho` and block cells.**
  - `ho` counts homes whose route **starts** on the block too; say so.
  - 3/20,000 sampled blocks have their length-midpoint in a neighbouring cell. The pipeline evidently uses another "midpoint"; say which.
- **m7 — minor: 11 duplicate gas stations.** Each pair has the same brand at the same address, differing only by case (e.g. Mobil 13555 Kuykendahl Rd / ROAD), which shows twice in the "3 nearest". Normalise case before deduplicating.

### Verdict: **FAIL**
The v2 format, the graph and the walk are solid. Every home walks to an entry, there are no cycles, the output is byte-stable, and D150 reproduces exactly. The verdict is FAIL on two freeway-entry defects that change real routes. R14-1: Beltway 8 / SH-249 feeders are missed by the name match; 85 k routes get shorter once fixed. R14-2: the bbox truncates the SH-99 ramps, so the 77336 routes of about 3 k homes are 2-8 mi too long. Kingwood's long routes are genuine.

## Round 13 (UX round 2 re-check) — reviewer — 2026-12-13
Independent re-check of the Round 12 fixes and of A1–A3 (docs/citywide-plan.md), run against the frozen copy scratchpad/r13site/ (web/ snapshot with the pilot data, 851 homes), served on :8124. Evidence: scratchpad/review13/, scripts in scratchpad/r13js/. All numbers below are fresh.

### What was run
- **Route summary (R12-1):** 6 homes (4707 Irvington, 612 Canadian, 413 Gale, 603 Gale, 101 Avenue of Oaks, 105 Kelley), iPhone 13 and desktop 1280×800, each with and without `reducedMotion: 'reduce'` (24 runs). Each run scrolls to the route step, waits for the camera to settle, then projects every vertex of the drawn route, `first_leg` and `exit_lonlat` from routes.json, and the home.
- **Hysteresis (R12-2):** 413 Gale, desktop and phone, at the start→route, route→flood and flood→poles midpoints. Each test oscillates ±37 px (8 × 350 ms), then rests with ±6 px jitter, then scrolls back 250 px.
- **Fly-along (R12-4):** bearing sampled on every camera move during the flight for 6 homes, desktop and phone.
- **Pitched start (A1):** 6 homes picked through the landing search, phone and desktop, with and without reduced motion (20 runs).
- **Scroll-linked story (A2):** 413 Gale, every card transition in 20 steps (148 samples per run), desktop and phone, with and without reduced motion, plus a fast jump sequence.
- **PDF (A3):** 12 PDFs from the app's own export button: longest (612 Canadian, desktop and phone), most flood (603 Gale), most blocks and poles (4707 Irvington: free map, desktop story end, phone story end), most trees (604 Gale), most flood zones (502 Canadian), zero route (718 North Loop East, desktop and phone), and ordinary homes (101 Avenue of Oaks, 105 Kelley). Checked with pypdf, pdftotext and pdftoppm, and each page looked at.
- **Regressions:** browse → click a home (desktop) and browse → zoom in → tap a home (phone); Skip; the 5 free-map modes; the info dialog; Start over; searching again; console errors and HTTP ≥ 400; tone wording.

### Round 12 findings
- **R12-1 — fixed.**
  - **Phone resting position** (step filling the screen, card top 296): the whole route and the home are above the card in all 12 phone runs, with 0 points under the card and 0 off screen. The summary is at pitch 38 (phone) or 45 (desktop), and the bearing is home → route end.
    - 4707 Irvington: route y 68–273, home y 266.
    - 612 Canadian: route y 69–265, home y 271.
    - 413 Gale: route y 77–264.
    - 603 Gale: route y 70–270.
    - 101 Avenue of Oaks: route y 82–253.
    - 105 Kelley: route y 99–230.
  - **Share of the map above the card:** the route spans 58–73 % of its height for the four long routes, 61 % for 101 Avenue of Oaks and 44–47 % for the 450 ft Kelley route. Round 12 had a band of about 85 px.
  - Reduced motion gives an identical camera.
  - **Desktop:** route y 91–682, nothing under the card (card right edge 414, route x ≥ 586).
  - Screenshots: `route74_phone_rm_Irv4707.png`, `route74_phone_Gale413.png`, `route_desk_Can612.png`.
- **R12-2 — fixed.** In all 6 oscillation tests (desktop and phone × 3 midpoints) the ±37 px oscillation and the ±6 px jitter caused 0 step changes and 0 camera `movestart`s. A real 250 px scroll back returns to the previous step every time.
- **R12-3 — fixed.** The 718 North Loop East direction now wraps in full on desktop and phone: "Your home is right on North Loop East Frontage Road, the I-610 feeder: already at freeway access." Nothing is clipped.
- **R12-4 — fixed.**
  - 413 Gale, 101 Avenue of Oaks and 4707 Irvington fly at a constant bearing (−109 / −9 / −91). The camera does lift to pitch 58 and travels to the exit, so the flight still runs.
  - 612 Canadian and 603 Gale turn by at most 44° / 53° and back (for example 16 → 56 → 3 → 15), which is within the new 60° cap. There is no ~120° swing.

### Regression sweep (passing)
- **A1:**
  - The Starting point is at pitch 55 in all 20 runs, and its bearing matches home → route end to within 0.1°. 718 has no route, so its bearing is 0.
  - The home sits clear of the card: phone y 225–236 against a card top of 371; desktop x ≥ 734 against a card right edge of 414.
  - Without reduced motion the camera eases in (pitch 30–53 at 0.4 s). With reduced motion it jumps straight to pitch 55.
  - The route step keeps pitch 38 / 45 2.5 s later, so nothing resets to flat.
- **A2:**
  - Card opacity changes by at most 0.14 per 5 % of scroll.
  - Overlays (flood, canopy, poles, trees, route, icons) change by at most 0.21 per step.
  - The street colors cross-fade over 3–4 steps, at most 0.34 per step (desktop) and 0.42 per step (phone). Round 12 measured 0.36.
  - The only 1 ↔ 0 flips are the `roads-b` → `roads` hand-over at t ≈ 1, which looks identical.
  - Mid-transition frames read well. Fast jumps settle on the right step at the right pitch. 0 console errors.
- **A3:**
  - All 12 PDFs are exactly 1 Letter page (612×792 pt).
  - The "On your way out" figures match routes.json and addresses.json for all 9 homes:
    - Lengths, e.g. 3750 → 0.7 mi, 998 → 1,000 ft, 451 → 450 ft.
    - Flood length per zone, e.g. High 891 → 890 ft, Moderate 2403 → 0.5 mi, Community 34 → 30 ft.
    - Poles 51/42/35/32/31/14/7 and trees 35/35/26/21/28/1/0.
    - Nearest gas and supermarket are the minimum `dist_ft` (e.g. 718: Shell 37 → 40 ft).
  - Legend and safety footer are intact. The off-map supermarket pointer is drawn when its legend row appears (718 Walmart 1.5 mi, 604 Gale 2nd Fiesta 1.7 mi).
- **Regressions:**
  - Desktop browse → click home → story at pitch 55. Phone browse → zoom → tap → story at pitch 55.
  - Skip → free map at pitch 0. The 5 modes show the right legend titles and layers.
  - The info dialog opens and closes. Start over returns to the landing with the search cleared and no query string. Searching again gives pitch 55.
  - 0 console errors and 0 HTTP ≥ 400 in every run.
  - Wording: the only "closed" / "impassable" hits are "never marks a road closed (or impassable)".

### New findings
- **R13-1 — minor: the phone summary leaves little slack under the home.** The fit puts the home about 30 px above the card's resting top. If the reader stops about 25 px past the resting point (card top 266), the home and the first ~250 ft of the 4707 Irvington route (15 of 56 vertices) slip under the card edge. Every scrollytelling layout has this to some degree. A slightly larger bottom margin, for example 40 px instead of 16, would absorb it.
- **Note:** the phone street-color cross-fade is a little steeper than on desktop (0.42 per 5 % of scroll, about 30 px). It is still a 3–4 step ramp, not a jump.
- **Note:** the phone browse view still opens below the homes layer's minzoom. This is the Round 12 carry-over, belonging to A4 / section B and out of scope here.
- **Limits:** headless software GL, so real-device frame smoothness was not measured.

### Verdict: **PASS**
All four Round 12 findings are fixed and verified with fresh measurements. A1 (tilt, bearing, reduced motion), A2 (continuous fades, stable steps) and A3 (one page, correct metrics, nothing clipped) all pass on phone and desktop. The one new finding (R13-1) is minor.

## Round 15 (citywide pipeline re-check) — reviewer — 2026-12-13

Reviewer: independent agent. Scope: the Round 14 findings, D170-D177, the city gold in `web/data` (built 22:54, from silver of 17:34) and a fresh pilot build. Pipeline code and outputs were not edited. Scratch work is in `/tmp/claude-0/s/261542117081/scratchpad/review15/`.

### What was run
- **Contract reader** (`reader.py`): the Round 14 reader, updated to the current contract text:
  - `rlen` must be an int within 0.5 ft of the walked sum.
  - Block cell = the point halfway along the line, measured in plain degrees (60,000-block sample).
  - New checks: `fl` without `fz`, and empty `fl`.
  - Run on the city build and on the pilot build.
- **Other city checks:**
  - Strict JSON parse of all 862 JSON/GeoJSON files, rejecting NaN and Infinity.
  - Hazard sums on all 374,813 scored blocks.
  - Search check (`search_chk.py`).
  - Sizes, and md5 of every file.
- **Missed-feeder scan** (`miss.py`): every one-way, non-entry, non-link, non-service street block over 100 ft that runs parallel to a freeway mainline block. It must point the same way as the mainline when that is one-way, within 30°. Run at two settings: within 150 ft for at least 80 % of its length, and within 230 ft for at least 60 %. Every routed home is then walked to count those that drive such a block before their exit.
- **Route-change simulation** (`sim.py`): reverse Dijkstra on the gold graph with chosen candidates turned into entries.
- **Huffman / box edge:**
  - Major-road Dijkstra (`ov5b.py`) on 80 homes in 77336 and 77532, with the new box.
  - Straight-line check (`edge.py`) of every routed home against Overture motorway/trunk links outside the box (the Round 14 ring query, out to about −95.96 / −94.93 / 29.38 / 30.26).
- **Freeway rules:**
  - D175: the old whole-run trunk rule recomputed against the new split-run rule (`trunk.py`).
  - Every feeder whose name has no frontage word, listed by name.
  - Maps (`map.py`): `westpark_ac.png`, `ac_zoom1.png`, `ac_zoom2.png`, `westpark_dr.png`, `hardy.png`, `nasa.png`, `bw8.png`, `jfk.png`.
- **No-route homes** (`noroute.py`): distance from each of the 1,191 homes to any street, and to a routable street.
- **Pilot:**
  - `bash pipeline/run.sh --extent pilot --skip-bronze`: exit 0, writes `data/gold/pilot`.
  - Contract reader on the pilot build.
  - `pilot_cmp.py`: both the pilot build and the city build compared against `origin/gh-pages:data/routes.json` and `:data/addresses.json`.
- `uv run python -m pipeline.report`: exit 0. `web/data` md5 is unchanged after all runs.

### Round 14 findings
- **R14-1 — fixed.**
  - **Beltway 8 and SH-249 feeders (the Round 14 criterion: 150 ft, 80 %):**
    - Beltway 8: 0 candidate blocks remain (Round 14: 1,325).
    - SH-249: 2 unnamed blocks remain (1.2 mi), and no home drives them.
  - **Looser setting (230 ft, 60 %):** Beltway 8 has 6 blocks (6 homes) and SH-249 has 5 blocks (2 homes).
  - **Other corridors:**
    - No candidates at all on I-10's own frontage roads, US-290, SH-288 or Hardy.
    - The remaining candidates are the judgment cases J1 and J2 below.
    - The rest are streets that are not frontage roads:
      - downtown one-way grid streets: Hamilton, Chartres, Pierce, Milam, Saint Emanuel;
      - parallel arterials outside the city: SH-146, Highway 225, Riley Fuzzel, FM 1485, Hempstead Highway (0 homes).
    - Across all corridors, 11,739 homes (150 ft) or 13,206 homes (230 ft) drive along a candidate before their exit. In Round 14 it was 59,486 homes for Beltway 8 alone.
  - **Labels:** "Sam Houston Tollway on-ramp" is gone. Beltway 8 is the label for 96,936 routes.
  - **South Post Oak:** "South Post Oak Road (I-610 feeder)" (5,195 homes) plus "South Post Oak Road Frontage Road (I-610 feeder)" (1,122 homes) = 6,317 homes, all now labelled I-610.
- **R14-2 — fixed.**
  - All 3,031 homes in 77336 now exit at "SH-99 on-ramp" (2 exit at the US-90 feeder). Their routes average 8.9 mi, with a maximum of 10.3 mi.
  - Major-road Dijkstra, 60 homes in 77336: pipeline 9.0 mi, best in-box ramp 8.4 mi, best ramp outside the new box 12.6 mi. For the 20 homes in 77532, it is 8.1 / 7.6 / 14.1 mi.
  - Straight-line check: no home has an outside link closer than its route length divided by 1.3. 1,432 homes (77336 and 77532) have one closer than their route length itself: 9.08 mi against 9.4 mi. The network distance to those links is much longer (see above).
  - D172's "+20 km gives identical routes" comparison cannot be re-checked: `data/silver/city_wide20` no longer exists. Only the comparison script (`scratchpad/cmpwide.py`) is left. My two checks above support the claim.
- **m1 — fixed** (see South Post Oak above). No exit name starts with "freeway" any more (0 homes); no mainline block is labelled "freeway".
- **m2 — fixed.**
  - 1,191 homes have no route, and all have `blk` null.
  - 1,127 of them have no street of any kind within 600 ft.
  - 64 have only pieces that cannot reach an entry (service 28, unknown 20, residential 15).
  - Only 1 has a routable street within 600 ft: 11300 S Post Oak Rd, 295 ft from an at-grade trunk block, which snapping excludes by design (D27).
  - Sample: Vattern Ln 77075 at 648-759 ft, Gloria Dr 77013 at 716-893 ft, Woodland Crest 77336 at 866-968 ft.
- **m3 — fixed:** 0 of 620,033 homes are in the wrong cell, and 0 of 60,000 sampled blocks.
- **m4 — fixed:** every `rlen` is within 0.5 ft of the walked sum. The maximum is exactly 0.5, from round-half-even on .5 ties.
- **m5 — fixed:** 0 `fl` with t0 ≥ t1, 0 overlaps, 0 `fl` without `fz`, 0 `fz`/`fl` mismatches.
- **m6 — fixed:** `ho` matches the contract wording for all 383,196 blocks.
- **m7 — fixed for gas:** 0 duplicates of the same brand at the same normalized address among 2,878 stations.

### Passing
- **City walk:**
  - 616,872 walked routes plus 1,970 zero-length routes = 618,842 homes with a route; 1,191 without.
  - 0 dead ends, cycles, non-adjacent hops or one-way violations.
  - Every walk ends on `x = 1` with exit == `xb`.
  - `ca`/`cb` chains hold on every block end; `na`/`nb` always exist (D173).
- **Homes:** `rlen` is an int for all 618,842 routed homes and null for the 1,191 others.
- **JSON:** no NaN or Infinity in any of the 862 JSON/GeoJSON files.
- **Hazards:**
  - `tot` = 0.45 tp + 0.45 fp + 0.1 pp on all 374,813 scored blocks.
  - Σ`fz` ≤ `len` everywhere.
  - Unscored blocks carry no hazard values.
- **Search:** 2,154/2,154 stratified homes found; the index is 0.74 MB.
- **Sizes:**
  - 275.3 MB in 868 files.
  - Largest files: `canopy.pmtiles` 48.0 MB and `roads.pmtiles` 39.8 MB; nothing reaches 100 MB.
  - Largest shards: blocks 0.66 MB, homes 0.55 MB.
  - 538 block shards and 318 homes shards.
- **Byte-stable:** the producer's two gold builds (`md5_a.txt` and `md5_b.txt`, 867 files without `meta.json`) are identical, and they match the current files.
- **Pilot:**
  - The fresh pilot build passes my reader: 850 walked + 1 zero-length, 0 problems, `ho` exact.
  - Against v1 on gh-pages, **851/851 routes are identical** (first block, driven sequence, exit, length within 1 ft) for both the pilot build and the city build.
  - Counts against v1: flood within 2 ft 851/851; poles 849/851 (515 Moody 39 vs 38, 304 Sue 21 vs 20).
  - Trees: 846/851 same in the pilot build, 451/851 in the city build (all within 3).
- **D175 does not over-reach:**
  - Of 868 trunk blocks, the old whole-run rule gives 18 mainline blocks and the new rule 19.
  - The one added block is a 0.2 mi John F. Kennedy Blvd piece where the Hardy airport connector joins it (`jfk.png`; it is grade-separated).
  - The 18 others are SH-99 East Grand Parkway.
  - No US-90A, SH-6, FM road or Westheimer block is mainline.
- **D170 false positives:**
  - I listed all 3,504 feeder blocks whose names have no frontage word (40 name/highway pairs). All are feeders named after their freeway: Sam Houston Parkway, Tomball Parkway, Grand Parkway, Decker Drive / Spur 330, Fort Bend Parkway, Crosby Freeway, La Porte Freeway and so on.
  - East and West Hardy Road (`hardy.png`) are one-way roads beside the Hardy Toll Road, with slip ramps every crossing. They are real frontage roads.
  - Westpark Drive (`westpark_dr.png`): the 52 entry blocks are the carriageway right beside the tollway, with 4 ramps attached. This is real.
  - No local one-way street was picked up.

### Judgment cases for the orchestrator (not counted in the verdict)
- **J1 — Alief Clodine Road is functionally a Westpark Tollway frontage road.**
  - **Geometry:** a divided road 60-150 ft south of the tollway along about 7 mi (x −95.69 to −95.58). Its two one-way carriageways run with the matching tollway carriageways. 5 tollway entry ramps start directly on its carriageways (`ac_zoom1.png`, `ac_zoom2.png`). This is the same layout that makes Westpark Drive and East/West Hardy Road feeders.
  - **Why it is not an entry:** only because its name has none of the corridor's stems. Under the letter of D141/D170 it is not a feeder.
  - **If made entries (the 95 blocks within 230 ft for 60 %):**
    - 18,589 routes change, all shorter: median 2,530 ft, mean 2,473 ft, p90 4,199 ft, max 7,521 ft.
    - 7,152 homes currently drive along these blocks before their exit.
    - The rest would reroute to it.
  - **Today's routes:** they are valid; they drive real streets to a real ramp. Only the point where "freeway access" starts differs.
  - **Recommendation:** treat it as a feeder for consistency with Westpark Drive. For example, accept a one-way parallel street that a ramp of that corridor touches, as a name-free rule. Otherwise, record the exception in DECISIONS.
- **J2 — East NASA Parkway at the NASA Bypass merge.**
  - **Geometry:** 25 blocks (1.2 mi) where the bypass joins NASA Parkway (`nasa.png`), with 5 ramps attached.
  - **If made entries:** 5,292 routes get shorter, median 641 ft, p90 2,769 ft.
  - **Size:** it is a short merge zone rather than a frontage corridor. This is a low priority.

### Findings
- **n1 — minor: some corridors still carry several labels, against D171's "one label per freeway corridor".**
  - **Fort Bend toll road:** four labels. Exits read "Fort Bend Toll Road" for 8,638 homes and "Fort Bend Parkway Toll Road" for 3,490 homes. 2 homes see "Fort Bend Parkway Toll Road/Fort Bend Toll Road / Fort Bend Toll Road on-ramp".
  - **Westpark Tollway:** "Westpark Tollway" (24,119 homes) and "Fort Bend Westpark Tollway" (6 homes). 14 homes see "Fort Bend Westpark Tollway/Westpark Tollway / Westpark Tollway on-ramp".
  - One "Katy Tollway" mainline block is still unrelabelled.
  - I-10 vs I-10/US-90 is real concurrency (US-90 leaves I-10 at the Crosby Freeway and near Katy), so that one is fine.
- **n2 — minor: the NASA Bypass is labelled I-45.** 964 homes see "I-45 on-ramp" for a ramp onto the NASA Bypass, about 2 mi east of I-45. JFK Boulevard is labelled "Hardy Toll Road", but only 2 feeder blocks are affected.
- **n3 — minor: long exit names on the downtown interchange ramp component.** 4,312 homes see "I-45 / I-69/US-59 / SH-288 / Spur 5 on-ramp", and 2,507 see "I-10/US-90 / I-69/US-59 on-ramp". These are correct but unwieldy; the label of the mainline the chain actually merges into would read better.
- **n4 — minor: duplicate supermarkets.** D176 deduplicates gas stations only. There are 3 same-brand, same-address grocery pairs, for example H-E-B 24224 Northwest Fwy / FREEWAY (about 350 m apart) and Target 12565 Arc Ln / Lane. The browser could show one store twice in "2 nearest".
- **n5 — nit: total rounding at the level cuts.** 386 scored blocks show `tot` 40.0 with `lvl` low, or 70.0 with moderate; the unrounded total is just under the cut. A reader that takes the level from `tot` disagrees on 0.1 % of blocks. The contract could say "use `lvl`".
- **n6 — nit: README size.** `pipeline/README.md` gives the gold as 276.6 MB in 868 files. `report.py` and `du` give 275.3 MB.

### Verdict: **PASS**
Both Round 14 majors are fixed and measured:
- Beltway 8 / SH-249 missed feeders: 1,325 → 0-6 blocks; homes driving one go from 59,486 to at most 8.
- Huffman: 3,029 of 3,031 homes now exit at SH-99, and no ramp outside the +10 km box is closer by the network.

Minors m1-m7 are fixed. The contract walk of every home is clean, there is no NaN, files are under 100 MB, the output is byte-stable, and the pilot's 851 routes are identical to v1. D170 and D175 show no false positives in the lists and maps checked. The remaining items are minor label and dedup issues (n1-n6) and two judgment cases for the orchestrator. The bigger one is J1 (Alief Clodine Road): 18,589 routes would get shorter, by a median of 0.48 mi, if it were treated as the Westpark Tollway feeder it physically is.

## Round 16 (citywide pipeline follow-ups) - orchestrator spot check

Follow-ups to the Round 15 PASS (judgment calls J1/J2 and minors n1-n6), decisions D178-D182.
- **Checked:** `pipeline/config/feeder_exceptions.csv` holds exactly the two orchestrator-approved rows (Alief Clodine Road -> Westpark Tollway, East NASA Parkway -> SH-NASA 1), applied only with the D170 geometry test. `uv run python -m pipeline.report`: 620,033 homes, 618,842 valid routes, 1,191 no-route (all "no drivable block within 600 ft"), 0 walked-vs-stored length mismatches, median 5,589 ft, max 54,216 ft. Pilot: 851/851 routes identical to v1. Places: 3,340 (2,878 gas + 462 supermarkets), 0 same-kind/brand/normalized-address duplicates.
- **Producer-reported, not re-measured here:** 21,765 routes changed vs the Round 15 build (19,701 shorter, 2,047 longer but faster by travel time, 17 exit only); byte-stable rebuild; ramp labels at most two corridors.
- **Still differs from spec / open:** the D172 +20 km equivalence evidence was deleted to save disk (script kept; Round 15 re-derived support independently). Some SH-288 ramps read "SH-288 / SH-288 Toll" (two real carriageways).
- **Verdict:** accepted; the web app's citywide review will exercise this data end to end.

## Round 17 (citywide web app) - reviewer - 2026-12-14
Independent review of the citywide web app (`git diff HEAD -- web`, docs/citywide-plan.md A and C, contract "v2 citywide", D125-D129, D151-D168) against the final city build in web/data (meta built_at 2026-12-13T23:20:03Z). web/ code and data were not edited. Evidence, scripts and screenshots are in scratchpad/review17/ (reader.py = my own v2 reader written from the contract text; js/*.js = Playwright runs).

### What was run
- **Correctness (17 homes):** Lindale Park (311 Fairbanks), Kingwood (3307 Cape Forest), Alief (6106 Gladewell), Clear Lake (1802 Emerald Lake Ct), Clear Lake City (2150 Bay Area Blvd), Acres Homes (750 Pickering), Sharpstown (5619 Hillcroft, 9306 Rowan Ln), Third Ward (3411 Nalle, 2611 Delano), Downtown (2807 Gulf Fwy), Kashmere (4606 Woolworth), Sunnyside (2619 Bronfair), Westchase (3118 Rosemary Park), the longest route (123 Deer Lake Road, 10.3 mi, 117 blocks), a no-route home (2343 Aurora Orchard Lane) and a home on an entry (3184 Holly Hall). Each walked independently in Python and compared with `window.__state`, the `leg` GeoJSON source, every story card, the finale list, the PDF metrics and directions. Plus 2 many-turn routes (803 Shallow Hollow Dr, 5922 James Place) and the exposure-block counts on the total card.
- **Search:** 140 random homes from the shards, 4 forms each (full label, street then number, St/Ave/Dr/Rd abbreviations, partial number + street prefix in lower case), 140 opens through the list; cold latency on desktop and iPhone 13; 9 street-only queries; 8 deep links.
- **Browse:** landing and browse on desktop and iPhone 13, click/tap to zoom, click/tap a home at z15.5.
- **Story UX:** 8 homes (Kingwood, Longest, Clear Lake, Acres Homes, Third Ward, Lindale Park, no-route, on-entry) x desktop 1280x800 / iPhone 13 x with/without `reducedMotion: 'reduce'` (32 runs); start camera; route step projected onto the screen after the camera settles; 150 scroll samples per run over start -> finale (card opacity, overlay fades, active step).
- **PDF:** 24 exports (17 above on desktop via `__prepareExport`, 7 through the real export button with `print` stubbed, 5 of them from an iPhone 13), checked with pypdf and pdftoppm.
- **Network** (iPhone 13), `build_site.sh`, `?fixtures=1`, `build_artifact_preview.py` into the scratch dir (not published), 404 injection for a blocks shard, a homes shard and places.geojson, code review of the diff.

### Passing
- **Routes match the contract exactly, 17/17:** same driven block ids in order, same exit block, `length_ft` = `rlen` (walk within 0.5 ft), drawn route = first leg + driven blocks (max vertex deviation 0.12 m, route end = entry node within 0.5 m), exit wording (feeder "Eastex Freeway Frontage Road, the I-69/US-59 feeder"; ramp "the I-45 on-ramp from North Shepherd Drive"), trees/poles/flood feet per zone identical to my counts (e.g. Kingwood 342 trees, 15 poles, 126/1,908/1,719/10,413 ft; Longest 96/7, 42 blocks "outside the scored area"), "(N blocks)" = driven + 1, high-exposure block counts on the total card 15/15. Nearest 3 gas + 2 supermarkets: same places; distances within 0.5 % of WGS84 geodesic (the app's flat formula is closer to geodesic than my first haversine check; the one order difference, Gulf 4,625 vs Citgo, is right by geodesic).
- **No-route / on-entry:** "No route to show ... Plan your way out with local knowledge, and check conditions before you leave." and "On the SH-288 feeder ... already at freeway access"; hazard cards say "No route to count along" / "No street to drive before the freeway". Calm, honest; the only "closed" text is "this map never marks a road closed". Flood advice wording per zone as in the addendum.
- **Search:** full label found 138/140 and top-1 138/138 of those; street-then-number 138/140; abbreviations 138/140; partial number + street prefix 124/140 inside the 8-item list (expected for ambiguous partial input). 138/138 opens landed on the right home (cell/index), including duplicate labels in two ZIPs (deep links with `&zip=` pick the right one: 5303 Doliver 77056/77057, 2305 Bastrop). Cold latency ~110 ms (90 ms debounce included), 0-2 homes shards (14-990 KB raw) per query, at most 6 by design. Street-only "westheimer", "avenue of oaks", "main st", "bellaire blvd", "n main" list streets with "add a house number"; nonsense gives "No matching street".
- **Browse (A4):** landing and browse open on the whole city (desktop z9.6/9.3, phone z8.5/8); hint "Zoom in to click a home (or click the map to zoom in there)"; clicks zoom 9.3 -> 11.8 -> 15.5 (phone 8 -> 10.5 -> 15.5), then the hint changes to "Click a home ..."; clicking/tapping a home starts its story (415 Graceland St, pitch 55) on desktop and phone.
- **Story:** start pitch 55 in 32/32 runs, bearing = home -> route end to < 1 deg (0 for no-route/on-entry); route summary pitch 45 desktop / 38 phone. Phone: every route point above the card with >= 40 px to spare (route y max 239-253 vs card top 285-296), 0 points under the card or off screen; desktop: 0 points under the card. Reduced motion jumps (settled in 1.4 s) and keeps the tilt; without it the fly-along runs (2.6-11.8 s). Card opacity changes by at most 0.10-0.13 per 1/24 of a step scroll, overlays by at most 0.14-0.22; active step sequence start>route>flood>poles>trees>total>finale with no flicker in 32/32 runs. 3D basemap buildings render (start screenshots; 4-28 extrusions queried at z>=14 route steps). 0 console errors, 0 HTTP >= 400 in every run.
- **PDF:** 24/24 exactly 1 Letter page (612x792). Metrics match the walk (e.g. 803 Shallow Hollow: 1.7 mi, Floodway 60 ft, 100-year 0.9 mi, 500-year 740 ft, Community 900 ft, 82 poles, 32 trees). "+6 more turns: follow the route line" for both 11-street routes; 10.3 mi route lists all 7 lines; no-route and on-entry lines wrap in full.
- **Network (iPhone 13, raw bytes, local server does not gzip):** landing 4 data JSON files 1,057 KB (meta 4, index 30, search 744 [237 KB gzip], all_areas 304); search 1 homes shard 112-650 KB; story: places 738 KB (161 KB gzip) + 1-11 block shards (Longest 11 shards 285 KB, Kingwood 3 / 903 KB, Lindale 1 / 448 KB). Nothing fetches all shards. Largest shards: blocks 658 KB, homes 552 KB.
- **Site:** `build_site.sh` OK: 1,397 files, 277 MB, largest canopy.pmtiles 47 MB, no private/, fixtures or v1 files; no "tomtom". `?fixtures=1` works (test banner, 311 Fairbanks 2,262 ft / 23 poles, 0 requests to data/). Preview builder: Lindale Park cut, 19.2 MiB / 43 files, loads and walks 311 Fairbanks.
- **Error handling:** 404 on a blocks shard -> toast "The route data could not be loaded ..." and stays on the landing; 404 on a homes shard -> "Search is not available right now ..."; 404 on places -> story still works, "none found nearby". Negative grid keys (`-1_8`, `28_-1`) parse correctly in `cellKey`/`cellOrigin`.

### Findings
- **R17-1 - major: 7,602 homes cannot be found by their own label, and their deep links fail.** 8,109 homes have a house number with a space ("2407 B", "911 A", "412 8"). `searchAddresses` takes only one number token as the house number; the suffix must then prefix-match a street word, which fails for 7,602 of them. Typing "2407 B Anita Street" or "911 A West 22Nd Street" gives "No matching street in the map data", and `?addr=2407 B Anita Street&zip=77004` (the URL the app itself writes after choosing that home) toasts "That address was not found in the map data." (2/140 in the random sample.) Typing only "2407 Anita" does list them. Fix: treat a number token followed by a 1-2 character token as one house number ("2407 b"), and match `num` on that; re-check that every label in the shards finds itself through `homeByLabel`.
- **R17-2 - minor: abbreviations over-match.** `tokMatch` tests prefixes with the abbreviated form, so "south" matches any word starting with "s", "north" -> "n", "drive" -> "dr...", "street" -> "st...". Example: "171 south" lists "171 Sage Road". Exact homes still sort first, so the full-label results above are fine. Fix: allow the abbreviation only as a whole word.
- **R17-3 - minor: "FM 1960" alone says "No home with that house number on this street in the map data."** The 1960 is taken as a house number. It should list the FM 1960 streets ("3200 FM 1960" works).
- **R17-4 - minor: the city-wide free map shows no street colors.** Browse opens at z8-9.6, below roads.pmtiles' z10, but the legend lists exposure levels (phone shows only "High exposure"). Either say "Zoom in to see street exposure" or hide the legend below z10.
- **R17-5 - minor (code):** `walkRoute` sets `r.broken` on a missing next hop (and stops at 20,000 hops) but nothing reads it. A broken chain would draw a partial route with the stored `rlen`, without saying so. The pipeline guarantees 0 such cases; a toast or a thrown error would make a future bad build visible. The `drivenBlocks` exit-pop and its "Round-3 contract" comment are v1 leftovers (harmless).
- **R17-6 - judgment, not counted:** `grep -ri quintero site/` is not empty. The hit is "Quintero Drive", a real public street name in blocks/7_7.json's street list (no homes, not in search.json), not a person's name. It cannot be removed without dropping a real street; the orchestrator should decide whether the check means personal data only.
- **Data notes (pipeline, not web):** "Hydraulic Instrumentation and Controls" (6235 Corporate Dr) is a gas place and appears as nearest gas for 9306 Rowan Lane on the card and the PDF. Some area names read oddly in "Your route out of Lakewood Heights Committee". Cosmetic: a canopy raster tile seam is visible in one pitched phone view (no-route home).
- **Limits:** headless SwiftShader; real-phone frame rate and real-network latency were not measured (local server, no gzip).

### Verdict: **FAIL**
Routes, counts, exit wording, places, cards, PDF and story UX all match the contract and the plan. Measured: 17/17 routes exact, 24/24 PDFs one page, 32/32 story runs clean, 0 console/HTTP errors. Browse, network and site size are within the plan. The verdict is FAIL on R17-1 alone: 1.2 % of homes (7,602) cannot be found by typing their address, and their shareable deep link is broken. The fix is small and local to `searchAddresses`. R17-2 to R17-5 are quick follow-ups.

## Round 18 (citywide web app re-check) - reviewer - 2026-12-14
Independent re-check of the citywide web app after the Round 17 FAIL, against docs/citywide-plan.md, contract "v2 citywide", the UX addendum and D183-D191. Data: web/data built at 2026-12-14T04:02:25Z (places changed only). web/ code and data were not edited. Evidence and scripts are in scratchpad/review18/:
- `js/harness.js` runs app.js's own search code, sliced verbatim, in Node against web/data.
- `r/` holds the Round 17 reader and Playwright scripts, reused because the contract text has not changed since that reader was written, plus `bsearch.js`, `broken.js` and new picks.

### What was run
- **Search in Node with the app's code.** Every one of the 8,109 spaced-number homes, plus random samples of 400 spaced, 400 ordinary and 297 road-name homes (3 per street across 114 streets such as Ave I, East Ave L, FM 1960 West, I 10, Loop 494, North Loop, Sh 6 South, US 59, Hwy 3). Four forms each: full label, street then number, abbreviated (St/Ave/Dr/Rd/N/S/E/W...), and the deep-link lookup `homeByLabel(label, zip)`. Plus about 26 hand queries for R17-2 and R17-3.
- **Search in the browser** (desktop and iPhone 13): 40 spaced, 25 ordinary and 30 road-name homes, 3 typed forms each; 15 spaced homes opened from the list; 50 deep links `?addr=&zip=` (25 spaced, 15 ordinary, 10 road-name).
- **End to end, 23 homes.** The 17 homes of Round 17, plus:
  - 2 spaced-number homes: 1728 A Michigan St, 8,967 ft, 71 blocks; 2407 B Anita St.
  - 3 new random homes: 3725 Main Plaza Dr, 5602 Ransom St, 12757 Westheimer Rd.
  - 7748 FM 1960 West.
  - Each opened by deep link and compared with my own next-hop walk: driven blocks, exit, length, geometry, the counts on every card, exit wording, nearest places and the PDF.
- **Story runs:** 24 runs = 6 homes × desktop 1280x800 / iPhone 13 × with and without reduced motion. The 6 homes: Longest (10.3 mi), No-route, On-entry, 2407 B Anita, Kingwood, Lindale Park.
- **Other runs:** browse on desktop and phone, with the legend read at each zoom; broken-route injection (R17-5); 404 injection; `?fixtures=1`; `build_site.sh`; preview builder; personal-data grep.
- **Area names:** the D184 before/after list, all 557 names (`areas_changed.tsv`, `areas_kept.tsv`).

### Round 17 findings
- **R17-1 - fixed.**
  - **Node, every spaced-number home:** 8,109 / 8,109 found by full label, street-first and abbreviated, and 8,109 / 8,109 deep-link lookups return the right home (label and ZIP). The right home is first for all full-label queries.
  - **Node samples:**
    - spaced 400/400 in all 4 forms;
    - ordinary 400/400 full, abbreviated and deep link, 399/400 street-first;
    - road-name 297/297 full, abbreviated and deep link, 281/297 street-first (see R18-1).
  - **Browser:**
    - spaced 40/40 in all three typed forms;
    - ordinary 25/25 full and abbreviated, 24/25 street-first;
    - road-name 30/30 full and abbreviated, 29/30 street-first;
    - 15/15 spaced homes opened from the list land on the right home, and the URL the app writes (e.g. `?addr=3216+D+Bostic+Street&zip=77093`) is a working deep link;
    - deep links 50/50 on desktop and 50/50 on phone, with 0 console or HTTP errors.
  - "2407 Anita" still lists 2407 A-D.
- **R17-2 - fixed.**
  - "171 south" no longer lists Sage Road.
  - "12 street" lists St… streets only because "st" is a prefix of the typed word, which is the intended behaviour.
- **R17-3 - fixed.** Street lists are offered for:
  - "fm 1960", "fm 1960 west", "sh 6" (North and South), "us 59", "hwy 3", "i 10", "i 45", "loop 494";
  - "ave i", which lists Ave I, Ave I Street and East Ave I.

  These find the home: "3200 FM 1960", "7140 ave i", "ave i 7140", "829 north loop". "loop 610" finds no street because no street in the data is named that.
- **R17-4 - fixed.** On the free map below z10 (desktop z9.3, phone z8) the legend reads "Zoom in to see the street colors". At z10.5 and z11.8 it lists High/Moderate/Low exposure. At z15.5 it adds "Home: click to plan its route out".
- **R17-5 - fixed.** I used Playwright route interception to serve a modified blocks shard in three ways: next hop set to null (Lindale Park, Kingwood) and a 2-block cycle (Lindale Park). Each time:
  - `routeInfo.none = 'broken'` and 0 route features are drawn;
  - the route card reads "The route for this address could not be followed through the map data, so it is not shown. Plan your way out with local knowledge, and check conditions before you leave.";
  - the hazard cards read "No route to count along";
  - the PDF says "none to show: it could not be followed through the map data" (still 1 Letter page);
  - there is one console warning ("no next block after block 252227" / "no freeway entry after 20,000 blocks") and 0 errors.

### Passing
- **Routes, 23/23 exact:**
  - same driven blocks in order, same exit block, `length_ft` = `rlen`;
  - the drawn route follows the walk within 0.12 m, and the route end equals the entry node;
  - trees, poles and flood feet per zone are identical;
  - "(N blocks)" = driven + 1 (Longest 10.3 mi, 117 blocks).
- **Exit wording:** e.g. "the SH-288 on-ramp from Hamilton Street", "Tomball Parkway Frontage Road, the SH-249 feeder".
- **No-route home:** "No route to show … no drivable street within 600 ft".
- **On-entry home:** "On the SH-288 feeder … already at freeway access".
- **Area names in the text** now read as places, e.g. "Your route out of Lakewood Heights" (it was "…Heights Committee").
- **Nearest 3 gas + 2 supermarkets:**
  - the same places as my list in 23/23 homes;
  - distances within 0.5 % of WGS84 geodesic, as in Round 17;
  - the one order swap, Gulf 4,625 ft vs Citgo at the on-entry home, is right by geodesic (4,635 vs 4,649).
- **9306 Rowan Lane** now shows Shell 3,023, Chevron 3,050 and Exxon 3,594 ft.
- **Places file:** a scan of all 2,824 gas names for business words finds only stations (Bell Petro Gas LLC, Amco Gulf LLC, Star Mart & Auto Repair, West Bury Clark Service Station). The 452 supermarkets carry 12 brands and no warehouse, office, fuel, curbside, bakery or deli listings.
- **PDF:** 26/26 are exactly 1 Letter page (612x792): the 23 homes plus 3 broken-route exports. Metrics and directions match the walk (e.g. 2407 B Anita: 0.6 mi, Community flooding 0.3 mi, 33 poles, 13 trees, 4 turns).
- **Story, 24/24 runs:**
  - start pitch 55 and bearing = home -> route end to the degree (0 for no-route and on-entry);
  - route summary pitch 45 on desktop and 38 on phone;
  - phone route y max 235-245 against card top 285-296, so 0 route points under the card and 0 off screen;
  - reduced motion settles in 1.4 s and keeps the tilt; the fly-along takes 2.7-11.8 s;
  - card opacity steps at most 0.10-0.13 per 1/24 of a step, overlays at most 0.14-0.22;
  - step order start>route>flood>poles>trees>total>finale every time;
  - 0 console errors and 0 HTTP errors.
- **Browse:** the landing shows the whole city (desktop z9.6, phone z8.5), and browse opens at z9.3 / z8. The hint reads "Zoom in to click a home (or click the map to zoom in there)." Clicks zoom 9.3 -> 11.8 -> 15.5 (phone 8 -> 10.5 -> 15.5), the hint becomes "Click a home to plan its route out.", and the next click or tap opens 415 Graceland Street's story.
- **Tone:** "closed" appears only in "this map never marks a road closed". Flood advice follows the addendum wording per zone ("Find another way" for 100-year, "Check conditions first" for others). There is no reroute or drive-through wording.
- **Favicons (D189):** favicon.svg (636 B), favicon-32.png (1,227 B) and apple-touch-icon.png (6,770 B) are served with 200. They are linked in index.html and present in site/ and in the preview.
- **Site:**
  - `build_site.sh` OK: 1,400 files, 277,446,215 bytes (269 MiB); largest canopy.pmtiles 47 MB; 0 files over 100 MB.
  - Shards: blocks 533 (82 MB), homes 318 (43 MB).
  - No private/, fixtures or v1 files; no warnings.
- **Personal-data grep of site/:**
  - "Thomas" occurs only as public street names in data/ (Thomas Street/Road/Avenue…, and a street named just "Thomas").
  - The only "@" strings are encoded polylines, address text such as "733 N Loop 610 @ Durham", and CSS at-rules; there are no e-mail addresses.
  - "Quintero Drive" is still in blocks/7_7.json; it is public data and acceptable.
- **Preview builder:** Lindale Park cut, 19.2 MiB / 46 files (+ marker), 0 .pmtiles. It loads with the preview banner and walks 311 Fairbanks (2,262 ft). It was not published.
- **`?fixtures=1`:** banner shown; 311 Fairbanks 2,262 ft / 23 poles; 0 requests to data/.
- **404 handling** is unchanged from Round 17 and correct for a blocks shard, a homes shard and places.

### Findings
- **R18-1 - minor: street-first queries fail when the street name ends in a road-prefix word.** D186 reads a number right after "Loop" (3 digits or fewer) or after "Highway"/"State"/"RR" (any length) as part of the road name. So "Mystic Trail Loop 438", "North Loop 829", "Beaumont Highway 12000" and "I 10 Katy Highway 12402" find nothing.
  - **Message:** the UI says "No matching street in the map data. Check the spelling.", which is misleading.
  - **Scope:** 231 homes (0.04 %) are affected, by count over all shards with the D186 rule: North Loop 72, Mystic Glen Loop 51, Mystic Trail Loop 48, Beaumont Highway 35, …
  - **Not affected:** the full address, the abbreviated address and the deep link work for all of them.
  - **Fix:** only treat the number as a road number when the prefix word is not the last word of a known street, or also try the house-number reading when the road reading matches no street.
- **R18-2 - minor: D184 tidy rule, 3 wrong cuts out of 397.** These leave a dangling word:
  - "Briarhills Poa and Hoa" -> "Briarhills Poa and"
  - "Royden Oaks Association of Property Owners" -> "Royden Oaks Association of"
  - "Greenway Council Co-Owners" -> "Greenway Council Co"

  Awkward but acceptable: "Grand Park Comm", "Indian Shores Property Owbers" (a source typo), "Walnut Bend Home", "Second Ward Residence", "Ryon Addition Action", "Museum Area Municipal", "Memorial Hollow Citizens". Kept with an organisation tail: "Raintree Place Poa", "April Village/Lakeside Place, Sec. 7, Homeowner's". The rest (about 390) read as correct place names. Fix: strip a trailing "and"/"of"/"Co" connector, or add "poa", "co-owners" and "property owners" handling.
- **Limits:**
  - Headless SwiftShader, local server without gzip; real-phone frame rate and network latency were not measured.
  - The phone search run repeats the desktop sample at iPhone 13 size (same results).

### Verdict: **PASS**
- R17-1 (the major) is fixed and measured on every spaced-number home: 8,109 / 8,109 in four forms, plus 50/50 browser deep links per device.
- R17-2 to R17-5 are fixed.
- Regression is clean: 23/23 routes exact, 26/26 one-page PDFs, 24/24 story runs, and 0 console or HTTP errors.
- The site is within limits and has no personal data.
- What remains is minor: R18-1, the street-first order for 231 Loop/Highway homes, and R18-2, 3 wrong area-name cuts.

## Round 19 (final web minors, credit line, repo cleanup) - orchestrator check - 2026-12-14

Follow-ups to the Round 18 PASS: R18-1 (street-first on Loop/Highway streets, D192), R18-2 (area-name cuts, D193),
the owner-approved credit line "Created by Thomas Quintero" linking to the owner's website (D194; the owner asked for it
on 2026-12-14, reversing the earlier no-name rule for the info panel only), and the owner's repo cleanup request.
- **Checked:** producer evidence (reviewer's own search harness re-run: 0 failures in every form over the sample and all
  8,109 spaced-number homes; full before/after area-name list); the info panel screenshot (credit line under the sources,
  link in the panel style, not in the PDF). Final `bash web/build_site.sh`: 1,400 files, 269 MB, largest 47 MB. Built
  site served with byte ranges: deep link `?addr=2407 B Anita Street` opens the story at pitch 55 with 3D buildings on
  desktop and iPhone 13, three favicons linked, 0 console/HTTP errors.
- **Repo cleanup:** removed `pipeline/pull_mapillary_poles.py` (superseded by `pull_houston_utility_poles.py`, which made
  the dataset in use; the bronze fallback path it fed is gone, no output change), `web/tools/make_fixtures.py` (v1 only,
  replaced by `cut_v2.py`) and `STATUS.md` (folded into README). Moved `DECISIONS.md`/`REVIEW.md` to `docs/`, the old
  specs and the v1 contract to `docs/history/` (with an index); `docs/contract.md` now holds only the v2 contract.
  README rewritten (plain overview, lessons learned, future improvements, still open).
- **Tools re-run:** `web/tools/check_colors.py` PASS; `web/tools/vendor.sh` re-vendored byte-identical libraries;
  `web/tools/make_basemap.py` regenerated an identical `style.json`; `pipeline/pull_houston_utility_poles.py` installs and
  stops cleanly without a token. Not re-run: `web/tools/fonts.sh` (needs the `build_pbf_glyphs` cargo tool, not installed
  here), the token pull itself.
- **Verdict:** accepted for release.
