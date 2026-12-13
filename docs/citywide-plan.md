# Plan: citywide expansion + UX round 2 (2026-12-13)

Owner go-ahead (2026-12-13): extend the analysis from the Lindale Park pilot to all of Houston, and fix
four UX items. Owner also confirmed: keep floodway street color #732B5B (closes N6); MAAPNext flood areas stay
public (D85 stands).

## A. UX round 2 (web only)
1. **Pitched start.** After an address is chosen the map must open tilted (~45-60 deg) and turned so the
   camera looks from the home toward the route's exit. Today it looks straight down on the owner's devices.
   Find out why (likely `prefers-reduced-motion`, which the 3D code treats as "flat 2D", or a later
   easeTo resetting pitch). Reduced motion must mean "no animation" (jumpTo), never "no tilt".
   Hazard steps may flatten somewhat (keep street colors readable, e.g. pitch ~30), but the Starting point
   and route summary steps are tilted on desktop and phone.
2. **Scroll-linked cards and map.** Card opacity must follow how far the card is on screen (continuous,
   e.g. from about 0.25 to 1 as it moves in), not snap to opaque. The map change to the next step's data
   must also be gradual and tied to the same progress: cross-fade the outgoing and incoming layers'
   opacity (paint `*-opacity` driven by scroll progress, or a short transition started at ~50% visibility),
   not an instant swap. Camera moves should be eased. It must stay readable and smooth on a phone
   (no jank, throttle to rAF) and must respect reduced motion (still gradual opacity, no camera flights).
3. **PDF fits one Letter page, always.** Compact the legend (one or two lines, small swatches), drop the
   lists of gas stations and supermarkets. Replace them with a short "on your way out" metrics block:
   route length, flood-zone length by zone, utility poles along the route, trees along the route,
   (optionally) nearest gas and supermarket distance as one line each. Test the longest and most
   hazard-heavy routes; check the page count in the PDF itself (not only the print preview).
4. (From the browse report) Browse must allow clicking any home, which comes with section B.

## B. Citywide data (pipeline)
- **Extent:** City of Houston = union of the COH super neighborhood polygons (88). Homes = Overture
  addresses inside that union, one per (number, street) as in the pilot. The road network and places are
  pulled for the city bbox plus a buffer (about 3 km) so edge homes can reach a freeway.
- **Freeway entry:** define it by road data, not a hand list of names: an entry is where a drivable
  non-freeway block meets a motorway on-ramp/link or a frontage road/feeder of a motorway or trunk
  freeway (includes I-45, I-610, I-10, I-69/US-59, US-290, SH-288, Beltway 8, SH-225, SH-249, Hardy and
  Westpark tolls, etc.). Log the rule. Check that pilot routes are unchanged or explain the differences.
- **Routing at scale:** one multi-source reverse shortest-path pass from all freeway entries over the
  directed network (same travel-time costs, one-ways respected), giving each block a next-hop toward its
  nearest entry. A home's route = its snapped block, then next-hops to the entry. Hazards never change
  routes; nothing is closed.
- **Hazards citywide:** flood (MAAPNext, same zones), canopy (Meta/WRI CHM), utility poles
  (`datasets/houston_utility_poles_15m.parquet`, whole city), same per-block scoring as the pilot.
- **Places:** gas and supermarkets citywide with the same brand lists; nearest ones may be computed in
  the browser from a small places file (straight-line), which saves per-home storage.

## C. Web data format at city scale (gold contract v2)
Limits: each file < 100 MB (aim < 50 MB), whole site < ~1 GB (aim <= 600 MB), file count small enough
for a git branch (aim < 20k files). Static hosting only, no server.
- No per-home route list. Ship the **block graph**: for each block its id, next-hop id, length, name,
  geometry, and its hazard numbers (flood zone pieces, poles, trees, exposure, road hierarchy), sharded
  by a fixed grid (e.g. ~2-3 km cells). The client walks next-hops across shards to build a route and
  sums the numbers for the cards and PDF.
- **Homes:** sharded by the same grid (label, lon, lat, snapped block id). Clickable homes from a vector
  tile layer (homes in roads tiles or a small homes.pmtiles, z15+).
- **Search:** a small street-name index (street -> cells) loaded up front; the matching street's
  shard(s) fetched on demand. Must stay instant for any Houston address in the data.
- **Tiles:** roads (exposure etc.) with sensible thinning at low zoom; flood areas; canopy raster with
  capped zooms; poles as vector tiles; trees for the story come from the block shards or tiles.
  Drop our own buildings.pmtiles if the OpenFreeMap basemap building layer (render_height) can drive
  the 3D extrusion; it costs nothing in site size.
- **Start view:** the landing/browse view opens on the whole city; areas list covers the city.
- **Preview artifact:** the city site will exceed the artifact's limits; the Pages site is the review
  target. The preview may stay a pilot-area cut (builder option) or be dropped; log the choice.

## Process
Producers (UX web, pipeline, then web citywide) + fresh reviewers each milestone, logged in REVIEW.md;
decisions in DECISIONS.md. Snapshot only: no scheduled refresh. Tokens only from env. uv only.
