"""Gold: web/data/* per docs/contract.md. flood.pmtiles goes to web/data/ when PUBLISH_FLOOD_POLYGONS
(project decision 2026-12-13 while HCFCD terms are pending), else to web/private/ (gitignored)."""
from __future__ import annotations

import datetime as dt
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

import geopandas as gpd
import pandas as pd

from .common import (BBOX, BRONZE, CANOPY_MIN_HEIGHT_M, CORNER_BUMP, CORNER_DIST_FT, LEVEL_CUTS,
                     OVERTURE_RELEASE, POLE_REACH_FT, PUBLISH_FLOOD_POLYGONS, ROOT, SILVER, WEB_DATA, WEB_PRIVATE, WEIGHTS,
                     connect, log, write_json)

MAX_BYTES = 100 * 1024 * 1024
MIN_BUILDING_M = 3.0  # floor for buildings height_m (Overture sometimes says 0)
ZONES = ["Extreme", "High", "Moderate", "Community"]


def _tippecanoe(src: Path, out: Path, layer: str, minz: int, maxz: int, extra=()) -> None:
    # Run in the temp dir with relative file names so the PMTiles metadata (which records the
    # command line) holds no local paths and is identical between runs on identical data.
    cmd = ["tippecanoe", "-o", out.name, "-n", out.stem, "-N", f"storm-access-map {layer}", "-l", layer,
           "-Z", str(minz), "-z", str(maxz), "--force", "--no-feature-limit", "--no-tile-size-limit", "-r1",
           "--quiet", *extra, src.name]
    subprocess.run(cmd, check=True, cwd=src.parent)
    shutil.move(str(src.parent / out.name), out)
    log.info("  %s: %.1f MB", out.relative_to(ROOT), out.stat().st_size / 1e6)


def _geojsonseq(gdf: gpd.GeoDataFrame, path: Path) -> None:
    gdf.to_file(path, driver="GeoJSONSeq")


def _fc(gdf: gpd.GeoDataFrame, path: Path, precision: int = 6, sort_keys: bool = False) -> None:
    path.write_text(gdf.to_json(drop_id=True, to_wgs84=True))
    # round coordinates to keep files small
    js = json.loads(path.read_text())

    def rnd(c):
        return [rnd(x) for x in c] if isinstance(c[0], list) else [round(c[0], precision), round(c[1], precision)]
    for f in js["features"]:
        f["geometry"]["coordinates"] = rnd(f["geometry"]["coordinates"])
    write_json(path, js, sort_keys=sort_keys)


def _label(number, street) -> str:
    # Overture US addresses often carry an upper-case street base name ("GRACELAND Street")
    small = {"OF": "of", "THE": "the", "AND": "and"}
    keep = {"US", "FM", "N", "S", "E", "W", "NE", "NW", "SE", "SW", "IH"}
    words = [small.get(w, w if (w in keep or not w.isupper()) else w.title()) for w in str(street).split()]
    return f"{number} {' '.join(words)}".strip()


def run(area: str) -> None:
    WEB_DATA.mkdir(parents=True, exist_ok=True)
    WEB_PRIVATE.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="gold_") as td:  # holds flood polygons: always removed
        _run(area, Path(td))


def _run(area: str, tmp: Path) -> None:
    con = connect()

    # ---------------- roads.pmtiles
    blocks = gpd.read_parquet(SILVER / "blocks_scored.parquet")
    rb = pd.read_parquet(SILVER / "route_blocks.parquet")
    # on_route: blocks actually driven (any part); the exit block is reached, not driven
    blocks["on_route"] = blocks.block_id.isin(set(rb[rb.driven].block_id)).astype(int)
    cols = ["block_id", "name", "road_class", "subclass", "crit_rank", "crit_label", "length_ft",
            "tree_exp", "flood_exp", "pole_exp", "tree_pct", "flood_pct", "pole_pct", "total_pct",
            "total_level", "on_route", "highway", "is_target"]
    r = blocks[cols + ["geometry"]].copy()
    r["highway"] = r["highway"].fillna("")
    r["is_target"] = r["is_target"].astype(int)
    for c in ["length_ft", "tree_exp", "flood_exp", "pole_exp", "tree_pct", "flood_pct", "pole_pct", "total_pct"]:
        r[c] = r[c].astype(float).round(2)
    r = r.sort_values("block_id")
    _geojsonseq(r, tmp / "blocks.geojsons")
    _tippecanoe(tmp / "blocks.geojsons", WEB_DATA / "roads.pmtiles", "blocks", 10, 16)

    # ---------------- buildings.pmtiles
    bld = gpd.read_parquet(BRONZE / "overture_buildings.parquet", columns=["id", "height", "num_floors", "geometry"])
    bld = bld.rename(columns={"id": "building_id"}).sort_values("building_id")
    bld["height"] = bld["height"].round(1)
    # height_m for 3D extrusion: Overture height, else floors x 3.5 m, else 6 m
    # (non-positive values count as missing; never below MIN_BUILDING_M)
    h = bld["height"].where(bld["height"] > 0)
    fl = (bld["num_floors"] * 3.5).where(bld["num_floors"] > 0)
    bld["height_m"] = h.fillna(fl).fillna(6.0).clip(lower=MIN_BUILDING_M).round(1)
    bld = bld.drop(columns=["num_floors"])
    _geojsonseq(bld, tmp / "buildings.geojsons")
    _tippecanoe(tmp / "buildings.geojsons", WEB_DATA / "buildings.pmtiles", "buildings", 13, 16,
                ["--drop-smallest-as-needed"])

    # ---------------- flood.pmtiles: public (web/data) or private (web/private) per the gold flag
    fl = gpd.read_parquet(BRONZE / "flood_maapnext.parquet", columns=["zone", "weight", "geometry"])
    _geojsonseq(fl, tmp / "flood.geojsons")
    flood_dir, other_dir = (WEB_DATA, WEB_PRIVATE) if PUBLISH_FLOOD_POLYGONS else (WEB_PRIVATE, WEB_DATA)
    _tippecanoe(tmp / "flood.geojsons", flood_dir / "flood.pmtiles", "flood", 10, 16,
                ["--simplification=2", "--detect-shared-borders"])
    (other_dir / "flood.pmtiles").unlink(missing_ok=True)  # never leave a copy in the other place

    # ---------------- flood_pieces.pmtiles: street pieces inside each (mutually exclusive) zone
    fp = gpd.read_parquet(SILVER / "flood_pieces.parquet")
    fp["on_route"] = fp.block_id.isin(set(rb[rb.driven].block_id)).astype(int)
    fp = fp.sort_values(["block_id", "zone"])[["block_id", "zone", "on_route", "geometry"]]
    _geojsonseq(fp, tmp / "flood_pieces.geojsons")
    _tippecanoe(tmp / "flood_pieces.geojsons", WEB_DATA / "flood_pieces.pmtiles", "flood_pieces", 10, 16)

    # ---------------- canopy.pmtiles (raster)
    from . import gold_canopy
    gold_canopy.run()

    # ---------------- routes.json (one route per home start point; counts along the route)
    routes = pd.read_parquet(SILVER / "routes.parquet")
    rest = rb[~rb.partial].sort_values(["route_id", "seq"]).groupby("route_id").block_id.apply(list).to_dict()
    out_routes = {}
    for x in routes.sort_values("route_id").itertuples():
        leg = json.loads(x.first_leg_geojson)["coordinates"]
        fz = json.loads(x.flood_ft)
        fz = {z: round(fz.get(z, 0.0)) for z in ZONES}
        worst = next((z for z in ZONES if fz[z] > 0), None)
        out_routes[x.route_id] = {
            "first_block": x.first_block,
            "first_leg": [[round(c[0], 6), round(c[1], 6)] for c in leg],
            "blocks": rest.get(x.route_id, []),
            "exit": x.exit_name, "exit_id": x.exit_block,
            "exit_lonlat": [round(x.lon, 6), round(x.lat, 6)], "length_ft": round(x.length_ft),
            "counts": {"trees": int(x.trees), "poles": int(x.poles), "flood_ft": fz, "flood_worst": worst},
        }
    write_json(WEB_DATA / "routes.json", {"routes": out_routes})

    # ---------------- addresses.json
    homes = pd.read_parquet(SILVER / "homes.parquet")
    rmap = routes.set_index("route_id")
    addrs = []
    for h in homes.sort_values(["street", "number", "id"]).itertuples():
        near = json.loads(h.nearest)
        if isinstance(h.route_id, str):
            rr = rmap.loc[h.route_id]
            near["onramp"] = {"name": rr.exit_name, "lon": round(rr.lon, 6), "lat": round(rr.lat, 6),
                              "dist_ft": round(rr.length_ft)}
        addrs.append({"id": h.id, "label": _label(h.number, h.street), "lon": round(h.lon, 6),
                      "lat": round(h.lat, 6), "area_id": h.area_id,
                      "route_id": h.route_id if isinstance(h.route_id, str) else None, "nearest": near})
    write_json(WEB_DATA / "addresses.json", {"addresses": addrs}, sort_keys=True)

    # ---------------- route_trees.geojson: counted crowns that reach at least one route
    rtp = pd.read_parquet(SILVER / "route_trees.parquet")
    per_tree = rtp.sort_values(["tree_id", "route_id"]).groupby("tree_id").route_id.apply(list)
    tr_ = gpd.read_parquet(SILVER / "trees.parquet")
    tr_ = tr_[tr_.tree_id.isin(per_tree.index)].sort_values("tree_id").copy()
    tr_["height_m"] = tr_["height_m"].round(1)
    tr_["route_ids"] = tr_.tree_id.map(per_tree)
    tr_["tree_id"] = tr_["tree_id"].astype(int).astype(str)  # string, per contract
    _fc(tr_[["tree_id", "height_m", "route_ids", "geometry"]], WEB_DATA / "route_trees.geojson", 6, sort_keys=True)

    # ---------------- route_poles.geojson: the poles counted on at least one route (counts.poles)
    rpp = pd.read_parquet(SILVER / "route_poles.parquet")
    per_pole = rpp.sort_values(["pole_id", "route_id"]).groupby("pole_id").route_id.apply(list)
    rpo = gpd.read_parquet(SILVER / "poles.parquet")[["pole_id", "source", "corner", "geometry"]]
    rpo = rpo[rpo.pole_id.isin(per_pole.index)].sort_values("pole_id").copy()
    rpo["route_ids"] = rpo.pole_id.map(per_pole)
    _fc(rpo, WEB_DATA / "route_poles.geojson", 6, sort_keys=True)

    # ---------------- areas.geojson / all_areas.geojson
    from .silver_routes import area_sql
    area_sql(con)
    built_ids = set(homes.area_id.dropna())
    pilot_ids = {a for (a,) in con.execute(
        "SELECT area_id FROM areas WHERE kind='civic_club' AND lower(name) LIKE ?", [f"%{area.lower()}%"]).fetchall()}
    built_ids |= pilot_ids
    w, s, e, n = BBOX
    ar = con.execute(f"""
      SELECT area_id, name, kind, ST_XMin(geometry) w, ST_YMin(geometry) s, ST_XMax(geometry) e, ST_YMax(geometry) n,
             ST_Intersects(geometry, ST_MakeEnvelope({w},{s},{e},{n})) AS in_bbox,
             ST_AsWKB(geometry) AS wkb_full, ST_AsWKB(ST_SimplifyPreserveTopology(geometry, 0.0002)) AS wkb_simple
      FROM areas ORDER BY kind, name""").df()
    ar["bbox"] = ar.apply(lambda r: [round(r.w, 5), round(r.s, 5), round(r.e, 5), round(r.n, 5)], axis=1)
    ar["built"] = ar.area_id.isin(built_ids)
    base = ar[["area_id", "name", "kind", "bbox", "built"]]
    near_ar = gpd.GeoDataFrame(base[ar.in_bbox].copy(), geometry=gpd.GeoSeries.from_wkb(ar[ar.in_bbox].wkb_full.map(bytes)), crs=4326)
    _fc(near_ar, WEB_DATA / "areas.geojson", 6)
    all_ar = gpd.GeoDataFrame(base.copy(), geometry=gpd.GeoSeries.from_wkb(ar.wkb_simple.map(bytes)), crs=4326)
    _fc(all_ar, WEB_DATA / "all_areas.geojson", 5)

    # ---------------- poles / places / onramps
    po = gpd.read_parquet(SILVER / "poles.parquet")[["pole_id", "source", "corner", "geometry"]]
    _fc(po, WEB_DATA / "poles.geojson", 6)
    pl = gpd.read_parquet(SILVER / "places.parquet")[["place_id", "name", "kind", "brand", "address", "geometry"]]
    _fc(pl.sort_values("place_id"), WEB_DATA / "places.geojson", 6, sort_keys=True)
    ex = routes.drop_duplicates("exit_block")[["exit_block", "exit_name", "highway", "lon", "lat"]]
    ex = gpd.GeoDataFrame({"exit_id": ex.exit_block, "name": ex.exit_name, "highway": ex.highway},
                          geometry=gpd.points_from_xy(ex.lon, ex.lat), crs=4326)
    _fc(ex, WEB_DATA / "onramps.geojson", 6)

    # ---------------- meta.json
    canopy = json.loads((BRONZE / "canopy_meta_v2.json").read_text())
    flood = json.loads((BRONZE / "flood_maapnext.json").read_text())
    osm_meta = BRONZE / "osm_poles.meta.json"
    osm_date = json.loads(osm_meta.read_text()).get("timestamp_osm_base") if osm_meta.exists() else None
    mpm = SILVER / "mapillary_meta.json"
    mapillary = json.loads(mpm.read_text()) if mpm.exists() else None
    coh = json.loads((BRONZE / "coh_layers.json").read_text()) if (BRONZE / "coh_layers.json").exists() else {}
    cc_date = (coh.get("civic_clubs") or {}).get("last_edit_date")
    sn_date = (coh.get("super_neighborhoods") or {}).get("last_edit_date")
    canopy_years = sorted({d[:4] for d in canopy["acq_dates"]})
    nb = len(blocks)
    meta = {
        "built_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "pilot_area": area,
        "scoring_extent": (f"All {nb} drivable road blocks in the bbox W{w} S{s} E{e} N{n} "
                           f"(Lindale Park civic club plus ~2-3 km around it, out to I-45, I-610, US-59/I-69 "
                           f"and I-10). Percentiles are ranked within this extent, not across the whole "
                           f"City of Houston."),
        "scoring": {
            "weights": WEIGHTS, "level_cuts": {"low": f"< {LEVEL_CUTS[0]}", "moderate": f"{LEVEL_CUTS[0]}-{LEVEL_CUTS[1]}",
                                               "high": f">= {LEVEL_CUTS[1]}"},
            "canopy_min_height_m": CANOPY_MIN_HEIGHT_M, "pole_reach_ft": POLE_REACH_FT,
            "corner_bump": CORNER_BUMP, "corner_dist_ft": CORNER_DIST_FT,
            "flood_weights": {"Extreme": 3, "High": 2, "Moderate": 1, "Community": 1},
        },
        "places": {"gas": "the 3 nearest Overture gas stations per home (list, nearest first)",
                   "grocery": "the 2 nearest full-size supermarkets per home (list), brands from pipeline/config/grocery_brands.csv"},
        "distances": {"gas": "straight-line feet from the address", "grocery": "straight-line feet from the address",
                      "onramp": "network feet along the route out: from the home's snapped point on its street to the "
                                "point where the route reaches the on-ramp/feeder (exit_lonlat)"},
        "note": ("Layers come from different years (canopy imagery 2019, Overture 2026, MAAPNext current service"
                 + (", Mapillary poles mostly last seen 2012-2015" if mapillary else "") + ")."),
        "sources": [
            {"name": "Roads, addresses, buildings, places, poles", "provider": "Overture Maps Foundation",
             "url": "https://overturemaps.org", "date": OVERTURE_RELEASE[:10],
             "license": "ODbL (transportation, infrastructure), CDLA-Permissive-2.0 / various (others)",
             "note": f"release {OVERTURE_RELEASE}: transportation segments/connectors, addresses, buildings, places, base/infrastructure poles"},
            {"name": "Tree canopy height", "provider": "Meta & World Resources Institute (CHM v2, global)",
             "url": canopy["source"], "date": canopy["acq_dates"][0] if canopy["acq_dates"] else None,
             "license": "CC BY 4.0",
             "note": f"1 m canopy height; imagery year {', '.join(canopy_years)} (acquired {', '.join(canopy['acq_dates'])}); "
                     f"tiles {', '.join(canopy['tiles'])}; drawn as canopy.pmtiles (green, >= 3 m)"},
            {"name": "Flood hazard zones", "provider": "Harris County Flood Control District (MAAPNext)",
             "url": flood["service"], "date": flood["pulled_at"][:10], "license": "terms pending (HCFCD)",
             "note": ("Zone polygons published on this site by project decision (2026-12-13) while HCFCD terms are pending."
                      if PUBLISH_FLOOD_POLYGONS else "Polygons are not published; only derived per-block / per-route numbers are public.")},
            # OSM/Overpass row only when Overpass poles were actually used (DECISIONS D18)
            *([{"name": "Utility poles (OpenStreetMap)", "provider": "OpenStreetMap contributors (via Overpass)",
                "url": "https://overpass-api.de", "date": osm_date[:10], "license": "ODbL", "note": "used"}]
              if osm_date else []),
            {"name": "Utility poles (street-level imagery)", "provider": "Mapillary",
             "url": "https://www.mapillary.com", "date": mapillary["last_seen_max"] if mapillary else None,
             "license": "CC BY-SA 4.0",
             "note": (f"{mapillary['count_in_bbox']:,} detections in the scoring extent, seen in street photos from "
                      f"{mapillary['first_seen_min'][:4]} to {mapillary['last_seen_max'][:4]}; most last seen in "
                      f"{' and '.join(str(y) for y, _ in sorted(mapillary['top_last_seen_years'][:2]))}, so some may have moved or gone. "
                      "Does not separate power from phone/cable poles; some detections may be wrong.")
                     if mapillary else "not pulled yet (optional; needs MAPILLARY_TOKEN)"},
            {"name": "Civic clubs and super neighborhoods", "provider": "City of Houston",
             "url": "https://services.arcgis.com/NummVBqZSIJKUeVR/arcgis/rest/services",
             "date": cc_date, "license": "City of Houston open data",
             "note": f"COH_Civic_Clubs_view/5 last edited {cc_date}; COH_Super_Neighborhoods_view last edited {sn_date} "
                     f"(ArcGIS editingInfo.lastEditDate)"},
        ],
    }
    write_json(WEB_DATA / "meta.json", meta, indent=2)

    # ---------------- size check
    for p in sorted(list(WEB_DATA.glob("*")) + list(WEB_PRIVATE.glob("*"))):
        size = p.stat().st_size
        log.info("  %-32s %9.2f MB%s", p.relative_to(ROOT), size / 1e6, "  TOO BIG" if size >= MAX_BYTES else "")
        if size >= MAX_BYTES:
            raise SystemExit(f"{p} exceeds 100 MB")
