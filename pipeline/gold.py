"""Gold v2 (docs/contract.md, "v2 citywide"): the block graph and homes as grid shards, a street
search index, places, areas, vector tiles (roads, flood, flood pieces, poles, homes) and the canopy
raster, written to GOLD (web/data/ for the city, data/gold/pilot/ for the pilot extent).

Everything is written sorted and with fixed number formats, so reruns on the same silver data are
byte-identical (meta.json `built_at` aside). Files that are not part of v2 are removed from GOLD.
"""
from __future__ import annotations

import datetime as dt
import json
import math
import shutil
import subprocess
import tempfile
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely

from .common import (BBOX, BRONZE, CANOPY_MIN_HEIGHT_M, CORNER_BUMP, CORNER_DIST_FT, EXTENT, GOLD, GRID_D,
                     GRID_LAT0, GRID_LON0, LEVEL_CUTS, OVERTURE_RELEASE, POLE_REACH_FT, PUBLISH_FLOOD_POLYGONS,
                     ROOT, SILVER, WEB_PRIVATE, WEIGHTS, connect, log)

MAX_BYTES = 100 * 1024 * 1024
ZONES = ["Extreme", "High", "Moderate", "Community"]
LABELS = ["Residential", "Tertiary", "Secondary", "Primary", "Freeway access", "Boulevard"]
LEVELS = ["low", "moderate", "high"]
# v2 file set; anything else in GOLD (v1 pilot files) is removed at the end
V2_FILES = {"index.json", "search.json", "places.geojson", "areas.geojson", "all_areas.geojson", "meta.json",
            "roads.pmtiles", "flood.pmtiles", "flood_pieces.pmtiles", "poles.pmtiles", "homes.pmtiles",
            "canopy.pmtiles"}
V2_DIRS = {"blocks", "homes"}
# roads.pmtiles: first zoom at which a block appears, by road hierarchy rank
ROAD_MINZOOM = {5: 10, 4: 10, 3: 10, 2: 12, 1: 13}
ROADS_Z = (10, 14)  # MapLibre overzooms z14 tiles; z15 added 31 MB (D147)
LINE_PRECISION = 6     # encoded polyline precision (decimal digits)
POINT_UNITS = 1e6      # tree/pole points: integer offsets in 1e-6 degrees from the cell corner


# ------------------------------------------------------------------ helpers
def cell_of(lon, lat):
    cx = np.floor((np.asarray(lon) - GRID_LON0) / GRID_D).astype(int)
    cy = np.floor((np.asarray(lat) - GRID_LAT0) / GRID_D).astype(int)
    return cx, cy


def _key(cx, cy) -> str:
    return f"{cx}_{cy}"


def polyline(coords, precision: int = 5) -> str:
    """Google encoded polyline (lat, lon order) of [(lon, lat), ...]."""
    f = 10 ** precision
    out, plat, plon = [], 0, 0
    for lon, lat in coords:
        ilat, ilon = int(round(lat * f)), int(round(lon * f))
        for v in (ilat - plat, ilon - plon):
            v = ~(v << 1) if v < 0 else v << 1
            while v >= 0x20:
                out.append(chr((0x20 | (v & 0x1f)) + 63))
                v >>= 5
            out.append(chr(v + 63))
        plat, plon = ilat, ilon
    return "".join(out)


def _r(x, nd):
    """Round for JSON; None/NaN -> None; whole numbers as int (stable, short)."""
    if x is None or (isinstance(x, float) and math.isnan(x)):
        return None
    v = round(float(x), nd)
    return int(v) if v == int(v) else v


def _clean_intervals(rows) -> list:
    """Flood intervals [t0, t1, z] on one block (t rounded to 1e-4): drop empty ones, and where
    intervals overlap (curved blocks project ambiguously) keep the union, the higher zone winning."""
    iv = [(_r(t0, 4), _r(t1, 4), int(z)) for t0, t1, z in rows]
    iv = [(a, b, z) for a, b, z in iv if b > a]
    cuts = sorted({x for a, b, _ in iv for x in (a, b)})
    out: list = []
    for lo, hi in zip(cuts, cuts[1:]):
        zs = [z for a, b, z in iv if a <= lo and b >= hi]
        if not zs:
            continue
        z = min(zs)  # ZONES order: Extreme first
        if out and out[-1][2] == z and out[-1][1] == lo:
            out[-1][1] = hi
        else:
            out.append([lo, hi, z])
    return out


def _dump(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, separators=(",", ":"), ensure_ascii=False, sort_keys=True, allow_nan=False))


def _label(number, street) -> str:
    # Overture US addresses often carry an upper-case street base name ("GRACELAND Street")
    return f"{number} {street_label(street)}".strip()


def street_label(street) -> str:
    small = {"OF": "of", "THE": "the", "AND": "and"}
    keep = {"US", "FM", "N", "S", "E", "W", "NE", "NW", "SE", "SW", "IH"}
    return " ".join(small.get(w, w if (w in keep or not w.isupper()) else w.title()) for w in str(street).split())


def _num(n) -> int:
    d = "".join(ch for ch in str(n).split()[0] if ch.isdigit()) if str(n).strip() else ""
    return int(d[:9]) if d else 0


def _tippecanoe(src: Path, out: Path, layer: str, minz: int, maxz: int, extra=()) -> None:
    # Relative names in the temp dir so the PMTiles metadata (which records the command line) holds
    # no local paths: identical input -> identical file.
    cmd = ["tippecanoe", "-o", out.name, "-n", out.stem, "-N", f"storm-access-map {layer}", "-l", layer,
           "-Z", str(minz), "-z", str(maxz), "--force", "--quiet", *extra, src.name]
    subprocess.run(cmd, check=True, cwd=src.parent)
    shutil.move(str(src.parent / out.name), out)
    log.info("  %s: %.1f MB", out.name, out.stat().st_size / 1e6)


def _seq(path: Path, feats) -> None:
    """GeoJSONSeq from (properties dict, shapely geometry, minzoom or None) tuples."""
    with open(path, "w") as f:
        for props, geom, mz in feats:
            ft = {"type": "Feature", "properties": props, "geometry": json.loads(shapely.to_geojson(geom))}
            if mz is not None:
                ft["tippecanoe"] = {"minzoom": int(mz)}
            f.write(json.dumps(ft, separators=(",", ":"), sort_keys=True) + "\n")


def _fc(gdf: gpd.GeoDataFrame, path: Path, precision: int = 6) -> None:
    js = json.loads(gdf.to_json(drop_id=True, to_wgs84=True))

    def rnd(c):
        return [rnd(x) for x in c] if isinstance(c[0], list) else [round(c[0], precision), round(c[1], precision)]
    for f in js["features"]:
        f["geometry"]["coordinates"] = rnd(f["geometry"]["coordinates"])
    _dump(path, js)


# ------------------------------------------------------------------ main
def run(area: str) -> None:
    GOLD.mkdir(parents=True, exist_ok=True)
    WEB_PRIVATE.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="gold_") as td:  # holds flood polygons: always removed
        _run(area, Path(td))


def _run(area: str, tmp: Path) -> None:
    from .silver_routes import FRONTAGE_MPH, LINK_MPH, SPEED_MPH, area_sql
    con = connect()
    for d in V2_DIRS:  # shards are rewritten from scratch
        shutil.rmtree(GOLD / d, ignore_errors=True)

    # ================= blocks: cells, integer ids, routing fields
    bl = gpd.read_parquet(SILVER / "blocks_scored.parquet")
    # gold keeps the scored blocks plus every block some home's route can use (start, driven, exit)
    # and the next-hop chains from their ends; the rest of the +10 km routing margin is dropped (D173)
    nodes = pd.read_parquet(SILVER / "nodes.parquet").set_index("node")
    hm = pd.read_parquet(SILVER / "homes.parquet", columns=["block_id", "exit_block"])
    br = pd.read_parquet(SILVER / "block_route.parquet")
    keep = set(bl.block_id[bl.scored]) | set(br.block_id) | set(hm.block_id.dropna()) | set(hm.exit_block.dropna())
    nxt_b = nodes.next_block.to_dict()
    ends_of = dict(zip(bl.block_id, zip(bl.from_node, bl.to_node)))
    queue = sorted(keep)
    seen: set = set()
    while queue:  # every end of a kept block: follow its next hop (adds blocks, whose ends follow in turn)
        for n in ends_of[queue.pop()]:
            if n in seen:
                continue
            seen.add(n)
            nb_ = nxt_b.get(n)
            if isinstance(nb_, str) and nb_ not in keep:
                keep.add(nb_)
                queue.append(nb_)
    n_all = len(bl)
    len_all = dict(zip(bl.block_id, bl.length_ft))
    bl = bl[bl.block_id.isin(keep)].reset_index(drop=True)
    log.info("  blocks in gold: %d of %d (scored, on a route, or on a next-hop chain)", len(bl), n_all)
    # a block's cell = cell of the point halfway along its line as stored (coordinates rounded to
    # 1e-6 deg, length measured in plain degrees), so readers can recompute it from the shards
    geom6 = shapely.transform(bl.geometry.values, lambda c: np.round(c * 1e6) / 1e6)
    mid = shapely.line_interpolate_point(geom6, 0.5, normalized=True)
    cx, cy = cell_of(shapely.get_x(mid), shapely.get_y(mid))
    bl["cx"], bl["cy"] = cx, cy
    bl = bl.sort_values(["cy", "cx", "block_id"], kind="mergesort").reset_index(drop=True)
    bl["id"] = np.arange(len(bl))
    bid2id = dict(zip(bl.block_id, bl.id))
    # silver-side key for checks (report.py): Overture-derived block_id <-> gold integer id
    bl.assign(cell=[_key(a, b) for a, b in zip(bl["cx"], bl["cy"])])[["block_id", "id", "cell"]].to_parquet(
        SILVER / "gold_block_ids.parquet", index=False)
    allnodes = sorted(set(bl.from_node) | set(bl.to_node))
    node2id = {n: i for i, n in enumerate(allnodes)}
    dist = nodes.dist_s.to_dict()
    nextb = {n: bid2id[nxt_b[n]] for n in allnodes if n in nxt_b}
    mph = bl.road_class.map(SPEED_MPH).fillna(20.0)
    mph = np.where(bl.subclass == "link", LINK_MPH, mph)
    mph = np.where(bl.is_frontage, FRONTAGE_MPH, mph)
    bl["cost"] = bl.length_ft / (mph * 5280 / 3600)
    bl = bl.merge(br, on="block_id", how="left")
    bl["homes_out"] = bl.homes_out.fillna(0).astype(int)
    ex = pd.read_parquet(SILVER / "exits.parquet").set_index("block_id")

    # hazards per block
    fiv = pd.read_parquet(SILVER / "block_flood_iv.parquet")
    fiv["z"] = fiv.zone.map({z: i for i, z in enumerate(ZONES)})
    bfz = pd.read_parquet(SILVER / "block_flood_zone.parquet")
    fz = {}
    for b, z, ft in zip(bfz.block_id, bfz.zone, bfz.feet):
        fz.setdefault(b, [0, 0, 0, 0])[ZONES.index(z)] = ft
    fl_iv = {}
    for b, g in fiv.sort_values(["block_id", "t0", "t1", "z"]).groupby("block_id"):
        if b in fz:  # intervals only where the block has zone feet
            iv = _clean_intervals(zip(g.t0, g.t1, g.z))
            if iv:
                fl_iv[b] = iv
    trees = gpd.read_parquet(SILVER / "trees.parquet")
    btr = pd.read_parquet(SILVER / "block_trees.parquet").sort_values(["block_id", "tree_id"])
    b_trees = btr.groupby("block_id").tree_id.apply(list).to_dict()
    poles = gpd.read_parquet(SILVER / "poles.parquet").sort_values("pole_id").reset_index(drop=True)
    poles["pid"] = np.arange(len(poles))
    pole2id = dict(zip(poles.pole_id, poles.pid))
    bpo = pd.read_parquet(SILVER / "block_poles.parquet")
    bpo["pid"] = bpo.pole_id.map(pole2id)
    b_poles = bpo.sort_values(["block_id", "pid"]).groupby("block_id").pid.apply(list).to_dict()
    tree_pt = {int(t): (x, y, round(h, 1))
               for t, x, y, h in zip(trees.tree_id, trees.geometry.x, trees.geometry.y, trees.height_m)}
    pole_pt = {int(p): (x, y, int(c))
               for p, x, y, c in zip(poles.pid, poles.geometry.x, poles.geometry.y, poles.corner)}

    def off(v, v0):  # point coordinate as integer 1e-6 degrees from the cell's south-west corner
        return int(round((v - v0) * POINT_UNITS))

    lab = np.where(bl.crit_label == "Boulevard", 5, bl.crit_rank - 1)
    lvl = bl.total_level.map({k: i for i, k in enumerate(LEVELS)})
    ow = np.where(bl.fwd_ok & bl.bwd_ok, 0, np.where(bl.fwd_ok, 1, np.where(bl.bwd_ok, 2, 3)))
    coords = shapely.get_coordinates(bl.geometry.values, return_index=True)
    geo_idx = np.split(coords[0], np.unique(coords[1], return_index=True)[1][1:])
    cells = {}
    log.info("  writing block shards")
    for (cy_, cx_), g in bl.groupby(["cy", "cx"], sort=True):
        key = _key(cx_, cy_)
        names = sorted(set(g.name))
        nidx = {n: i for i, n in enumerate(names)}
        rows = g.index.values
        tr_ids = sorted({t for b in g.block_id for t in b_trees.get(b, [])})
        po_ids = sorted({p for b in g.block_id for p in b_poles.get(b, [])})
        x0, y0 = GRID_LON0 + cx_ * GRID_D, GRID_LAT0 + cy_ * GRID_D
        sh = {
            "v": 2, "cell": key, "id0": int(g.id.iloc[0]), "n": len(g), "names": names,
            "g": [polyline(geo_idx[i], LINE_PRECISION) for i in rows],
            "a": [node2id[n] for n in g.from_node], "b": [node2id[n] for n in g.to_node],
            "ow": [int(ow[i]) for i in rows],
            "s": [_r(c, 1) for c in g.cost],
            "ca": [_r(dist.get(n), 1) for n in g.from_node], "cb": [_r(dist.get(n), 1) for n in g.to_node],
            "na": [nextb.get(n) for n in g.from_node], "nb": [nextb.get(n) for n in g.to_node],
            "x": [int(t) for t in g.is_target],
            "exits": {str(k): [ex.exit_name[b], ex.highway[b], ex.kind[b]]
                      for k, b in enumerate(g.block_id) if b in ex.index},
            "len": [_r(v, 1) for v in g.length_ft], "nm": [nidx[n] for n in g.name],
            "rk": [int(v) for v in g.crit_rank], "rl": [int(lab[i]) for i in rows],
            "sc": [int(v) for v in g.scored],
            "te": [_r(v, 2) for v in g.tree_exp], "fe": [_r(v, 3) for v in g.flood_exp], "pe": [_r(v, 2) for v in g.pole_exp],
            "tp": [_r(v, 1) for v in g.tree_pct], "fp": [_r(v, 1) for v in g.flood_pct], "pp": [_r(v, 1) for v in g.pole_pct],
            "tot": [_r(v, 1) for v in g.total_pct],
            "lvl": [None if pd.isna(lvl[i]) else int(lvl[i]) for i in rows],
            "fz": [[_r(v, 1) for v in fz[b]] if b in fz else None for b in g.block_id],
            "fl": [fl_iv.get(b) for b in g.block_id],
            "tr": [b_trees.get(b) for b in g.block_id], "pl": [b_poles.get(b) for b in g.block_id],
            "ho": [int(v) for v in g.homes_out],
            "t_id": tr_ids, "t_x": [off(tree_pt[t][0], x0) for t in tr_ids],
            "t_y": [off(tree_pt[t][1], y0) for t in tr_ids], "t_h": [_r(tree_pt[t][2], 1) for t in tr_ids],
            "p_id": po_ids, "p_x": [off(pole_pt[p][0], x0) for p in po_ids],
            "p_y": [off(pole_pt[p][1], y0) for p in po_ids], "p_c": [pole_pt[p][2] for p in po_ids],
        }
        _dump(GOLD / "blocks" / f"{key}.json", sh)
        cells[key] = {"id0": int(g.id.iloc[0]), "nb": len(g), "nh": 0}

    # ================= homes shards + search index
    homes = pd.read_parquet(SILVER / "homes.parquet")
    homes = homes.copy()  # homes with no block within 600 ft stay searchable (blk/d null: no route)
    homes["lon"] = [_r(v, 6) for v in homes.lon]   # the cell comes from the stored (rounded) point
    homes["lat"] = [_r(v, 6) for v in homes.lat]
    hx, hy = cell_of(homes.lon.values, homes.lat.values)
    # route length as a reader sums it from the stored values: first leg from the rounded t and len,
    # plus the rounded len of every driven block (next hops), so rlen matches the walk within 0.5 ft
    len_r = {b: _r(v, 1) for b, v in len_all.items()}
    lt: dict = {}
    nh = nodes.sort_values("hops", kind="mergesort")
    for n, nb_, nn in zip(nh.index, nh.next_block, nh.next_node):
        lt[n] = 0.0 if not isinstance(nn, str) else len_r[nb_] + lt[nn]
    rl = []
    for b, t, d, sn in zip(homes.block_id, homes.t, homes.dir, homes.start_node):
        if pd.isna(d):
            rl.append(None)
        elif d == 0:
            rl.append(0)
        else:
            t5 = _r(t, 5)
            leg = (1 - t5) * len_r[b] if d == 1 else t5 * len_r[b]
            rl.append(int(round(leg + lt[sn])))
    homes["rlen_r"] = pd.Series(rl, index=homes.index, dtype=object)  # int or None (never float/NaN)
    homes["cx"], homes["cy"] = hx, hy
    homes["slabel"] = homes.street.map(street_label)
    homes["num_i"] = homes.number.map(_num)
    homes = homes.sort_values(["cy", "cx", "slabel", "num_i", "number", "postcode", "id"], kind="mergesort")
    search: dict = {}
    hfeats = []
    log.info("  writing home shards")
    for (cy_, cx_), g in homes.groupby(["cy", "cx"], sort=True):
        key = _key(cx_, cy_)
        streets = sorted(set(g.slabel))
        sidx = {s: i for i, s in enumerate(streets)}
        areas_ = sorted(set(g.area_id.dropna()))
        aidx = {a: i for i, a in enumerate(areas_)}
        sh = {"v": 2, "cell": key, "n": len(g), "streets": streets, "areas": areas_,
              "num": [str(n) for n in g.number], "st": [sidx[s] for s in g.slabel], "pc": list(g.postcode),
              "lon": [_r(v, 6) for v in g.lon], "lat": [_r(v, 6) for v in g.lat],
              "ar": [aidx.get(a) for a in g.area_id],
              "blk": [bid2id.get(b) if isinstance(b, str) else None for b in g.block_id],
              "t": [_r(v, 5) for v in g.t],
              "d": [None if pd.isna(v) else int(v) for v in g.dir],
              "rlen": [None if v is None else int(v) for v in g.rlen_r],
              "xb": [bid2id[b] if isinstance(b, str) else None for b in g.exit_block]}
        _dump(GOLD / "homes" / f"{key}.json", sh)
        cells.setdefault(key, {"id0": None, "nb": 0, "nh": 0})["nh"] = len(g)
        for k, (s, n, lon, lat, num) in enumerate(zip(g.slabel, g.num_i, g.lon, g.lat, g.number)):
            ent = search.setdefault(s, {}).setdefault(key, [n, n])
            ent[0], ent[1] = min(ent[0], n), max(ent[1], n)
            hfeats.append(({"c": key, "k": k, "label": f"{num} {s}"}, shapely.Point(round(lon, 6), round(lat, 6)), None))
    keys = sorted(cells, key=lambda k: (int(k.split("_")[1]), int(k.split("_")[0])))
    kidx = {k: i for i, k in enumerate(keys)}
    _dump(GOLD / "search.json", {
        "v": 2, "cells": keys,
        "streets": [[s, [[kidx[c], lo, hi] for c, (lo, hi) in sorted(v.items(), key=lambda kv: kidx[kv[0]])]]
                    for s, v in sorted(search.items())]})
    ids0 = sorted((c["id0"], k) for k, c in cells.items() if c["id0"] is not None)
    _dump(GOLD / "index.json", {
        "v": 2, "extent": EXTENT,
        "grid": {"lon0": GRID_LON0, "lat0": GRID_LAT0, "d": GRID_D,
                 "formula": "cx = floor((lon - lon0) / d), cy = floor((lat - lat0) / d), key = cx + '_' + cy"},
        "cells": {k: cells[k] for k in keys},
        "block_ranges": [[i0, k] for i0, k in ids0], "n_blocks": len(bl), "n_homes": len(homes),
        "zones": ZONES, "road_labels": LABELS, "levels": LEVELS,
        "line_precision": LINE_PRECISION, "point_units": POINT_UNITS})

    # ================= vector tiles
    log.info("  vector tiles")
    on_route = (bl.homes_out > 0).astype(int)
    feats = []
    for i, r in enumerate(bl.itertuples()):
        p = {"id": int(r.id), "name": r.name, "road_class": r.road_class, "crit_rank": int(r.crit_rank),
             "crit_label": r.crit_label, "length_ft": _r(r.length_ft, 1), "on_route": int(on_route.iloc[i]),
             "homes_out": int(r.homes_out), "is_target": int(r.is_target), "scored": int(r.scored)}
        if r.scored:
            p.update({"tree_pct": _r(r.tree_pct, 1), "flood_pct": _r(r.flood_pct, 1), "pole_pct": _r(r.pole_pct, 1),
                      "total_pct": _r(r.total_pct, 1), "total_level": r.total_level,
                      "tree_exp": _r(r.tree_exp, 2), "flood_exp": _r(r.flood_exp, 3), "pole_exp": _r(r.pole_exp, 2)})
        feats.append((p, r.geometry, ROAD_MINZOOM[int(r.crit_rank)]))
    _seq(tmp / "roads.geojsons", feats)
    _tippecanoe(tmp / "roads.geojsons", GOLD / "roads.pmtiles", "blocks", *ROADS_Z,
                ["--no-feature-limit", "--no-tile-size-limit", "-r1", "--no-simplification-of-shared-nodes"])

    fp = gpd.read_parquet(SILVER / "flood_pieces.parquet")
    fp = fp[fp.block_id.isin(bid2id)].copy()
    fp["id"] = fp.block_id.map(bid2id)
    fp["on_route"] = fp.block_id.isin(set(bl.block_id[bl.homes_out > 0])).astype(int)
    fp = fp.sort_values(["id", "zone"])
    _seq(tmp / "flood_pieces.geojsons", [({"id": int(i), "zone": z, "on_route": int(o)}, g, None)
                                         for i, z, o, g in zip(fp.id, fp.zone, fp.on_route, fp.geometry)])
    _tippecanoe(tmp / "flood_pieces.geojsons", GOLD / "flood_pieces.pmtiles", "flood_pieces", 12, 14,
                ["--no-feature-limit", "--no-tile-size-limit", "-r1"])

    fl = gpd.read_parquet(BRONZE / "flood_maapnext.parquet", columns=["zone", "weight", "geometry"])
    _seq(tmp / "flood.geojsons", [({"zone": z, "weight": int(w)}, g, None) for z, w, g in zip(fl.zone, fl.weight, fl.geometry)])
    flood_dir, other_dir = (GOLD, WEB_PRIVATE) if PUBLISH_FLOOD_POLYGONS else (WEB_PRIVATE, GOLD)
    _tippecanoe(tmp / "flood.geojsons", flood_dir / "flood.pmtiles", "flood", 10, 14,
                ["--no-feature-limit", "--no-tile-size-limit", "-r1", "--simplification=4",
                 "--detect-shared-borders", "--coalesce-densest-as-needed"])
    if EXTENT == "city":
        (other_dir / "flood.pmtiles").unlink(missing_ok=True)  # never leave a copy in the other place

    _seq(tmp / "poles.geojsons", [({"id": int(p), "corner": int(c), "source": s}, g, None)
                                  for p, c, s, g in zip(poles.pid, poles.corner, poles.source, poles.geometry)])
    _tippecanoe(tmp / "poles.geojsons", GOLD / "poles.pmtiles", "poles", 13, 15,
                ["--no-feature-limit", "--no-tile-size-limit", "-r1"])

    _seq(tmp / "homes.geojsons", hfeats)
    _tippecanoe(tmp / "homes.geojsons", GOLD / "homes.pmtiles", "homes", 15, 15,
                ["--no-feature-limit", "--no-tile-size-limit", "-r1"])

    from . import gold_canopy
    gold_canopy.run()

    # ================= places, areas
    pl = gpd.read_parquet(SILVER / "places.parquet")[["place_id", "name", "kind", "brand", "address", "geometry"]]
    _fc(pl.sort_values("place_id"), GOLD / "places.geojson", 6)
    area_sql(con)
    built_ids = set(homes.area_id.dropna())
    w, s, e, n = BBOX
    ar = con.execute(f"""
      SELECT area_id, name, kind, ST_XMin(geometry) w, ST_YMin(geometry) s, ST_XMax(geometry) e, ST_YMax(geometry) n,
             ST_Intersects(geometry, ST_MakeEnvelope({w},{s},{e},{n})) AS in_bbox,
             ST_AsWKB(geometry) AS wkb_full, ST_AsWKB(ST_SimplifyPreserveTopology(geometry, 0.0002)) AS wkb_simple
      FROM areas ORDER BY kind, name, area_id""").df()
    ar["bbox"] = ar.apply(lambda r: [round(r.w, 5), round(r.s, 5), round(r.e, 5), round(r.n, 5)], axis=1)
    ar["built"] = ar.area_id.isin(built_ids)
    hc = homes.groupby("area_id").size()
    ar["homes"] = ar.area_id.map(hc).fillna(0).astype(int)
    base = ar[["area_id", "name", "kind", "bbox", "built", "homes"]]
    near_ar = gpd.GeoDataFrame(base[ar.in_bbox].copy(), geometry=gpd.GeoSeries.from_wkb(ar[ar.in_bbox].wkb_full.map(bytes)), crs=4326)
    _fc(near_ar, GOLD / "areas.geojson", 5)
    all_ar = gpd.GeoDataFrame(base.copy(), geometry=gpd.GeoSeries.from_wkb(ar.wkb_simple.map(bytes)), crs=4326)
    _fc(all_ar, GOLD / "all_areas.geojson", 5)

    _meta(area, bl, homes, poles, trees, pl)

    # ================= drop v1 / stray files, size check
    for p in sorted(GOLD.iterdir()):
        if p.name not in V2_FILES and p.name not in V2_DIRS:
            log.info("  removing non-v2 file %s", p.name)
            shutil.rmtree(p) if p.is_dir() else p.unlink()
    total, nfiles = 0, 0
    for p in sorted(GOLD.rglob("*")):
        if p.is_file():
            size = p.stat().st_size
            total += size; nfiles += 1
            if size >= MAX_BYTES:
                raise SystemExit(f"{p} exceeds 100 MB")
    for p in sorted(GOLD.iterdir()):
        size = sum(q.stat().st_size for q in p.rglob("*") if q.is_file()) if p.is_dir() else p.stat().st_size
        log.info("  %-24s %9.2f MB%s", p.name + ("/" if p.is_dir() else ""), size / 1e6,
                 f"  ({sum(1 for _ in p.iterdir())} files)" if p.is_dir() else "")
    log.info("  gold total: %.1f MB in %d files", total / 1e6, nfiles)


def _meta(area, bl, homes, poles, trees, pl) -> None:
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
    w, s, e, n = BBOX
    nsc = int(bl.scored.sum())
    if EXTENT == "city":
        extent = (f"{nsc:,} drivable road blocks in the City of Houston (union of the 88 super neighborhoods, enclaves "
                  f"such as Bellaire and West University Place included) plus 1.5 km around it. Percentiles are "
                  f"ranked across these blocks. The road network for routing reaches ~10 km beyond the city "
                  f"(bbox W{w} S{s} E{e} N{n}); only the outside blocks that routes use are shipped, and they carry no hazard numbers.")
    else:
        extent = (f"All {nsc} drivable road blocks in the bbox W{w} S{s} E{e} N{n} (Lindale Park civic club "
                  f"plus ~2-3 km around it). Percentiles are ranked within this extent.")
    meta = {
        "built_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "contract": 2, "extent": EXTENT, "pilot_area": area if EXTENT == "pilot" else None,
        "scoring_extent": extent,
        "counts": {"blocks": len(bl), "scored_blocks": nsc, "entries": int(bl.is_target.sum()),
                   "homes": len(homes), "homes_with_route": int(homes.dir.notna().sum()),
                   "poles": len(poles), "trees": len(trees),
                   "gas": int((pl.kind == "gas").sum()), "grocery": int((pl.kind == "grocery").sum())},
        "scoring": {
            "weights": WEIGHTS, "level_cuts": {"low": f"< {LEVEL_CUTS[0]}", "moderate": f"{LEVEL_CUTS[0]}-{LEVEL_CUTS[1]}",
                                               "high": f">= {LEVEL_CUTS[1]}"},
            "canopy_min_height_m": CANOPY_MIN_HEIGHT_M, "pole_reach_ft": POLE_REACH_FT,
            "corner_bump": CORNER_BUMP, "corner_dist_ft": CORNER_DIST_FT,
            "flood_weights": {"Extreme": 3, "High": 2, "Moderate": 1, "Community": 1},
        },
        "places": {"gas": "Overture gas stations (deduplicated, pipeline/config/gas_*.csv); the 3 nearest are computed in the browser",
                   "grocery": "full-size supermarkets, brands from pipeline/config/grocery_brands.csv; the 2 nearest are computed in the browser"},
        "distances": {"gas": "straight-line feet from the address", "grocery": "straight-line feet from the address",
                      "onramp": "network feet along the route out: from the home's snapped point on its street to the "
                                "point where the route reaches the on-ramp/feeder"},
        "note": ("Layers come from different years (canopy imagery " + ", ".join(canopy_years) + ", Overture 2026, MAAPNext current service"
                 + (", Mapillary poles mostly last seen 2012-2015" if mapillary else "") + ")."),
        "sources": [
            {"name": "Roads, addresses, places, poles", "provider": "Overture Maps Foundation",
             "url": "https://overturemaps.org", "date": OVERTURE_RELEASE[:10],
             "license": "ODbL (transportation, infrastructure), CDLA-Permissive-2.0 / various (others)",
             "note": f"release {OVERTURE_RELEASE}: transportation segments/connectors, addresses, places, base/infrastructure poles"},
            {"name": "Buildings (3D)", "provider": "OpenStreetMap contributors via OpenFreeMap (OpenMapTiles schema)",
             "url": "https://openfreemap.org", "date": None, "license": "ODbL",
             "note": "basemap building layer, extruded by render_height / render_min_height"},
            {"name": "Tree canopy height", "provider": "Meta & World Resources Institute (CHM v2, global)",
             "url": canopy["source"], "date": canopy["acq_dates"][0] if canopy["acq_dates"] else None,
             "license": "CC BY 4.0",
             "note": f"1 m canopy height; imagery year(s) {', '.join(canopy_years)}; {len(canopy['tiles'])} z10 tiles; "
                     f"drawn as canopy.pmtiles (green, >= 3 m)"},
            {"name": "Flood hazard zones", "provider": "Harris County Flood Control District (MAAPNext)",
             "url": flood["service"], "date": flood["pulled_at"][:10], "license": "terms pending (HCFCD)",
             "note": ("Zone polygons published on this site by project decision (2026-12-13) while HCFCD terms are pending."
                      if PUBLISH_FLOOD_POLYGONS else "Polygons are not published; only derived per-block numbers are public.")},
            *([{"name": "Utility poles (OpenStreetMap)", "provider": "OpenStreetMap contributors (via Overpass)",
                "url": "https://overpass-api.de", "date": osm_date[:10], "license": "ODbL", "note": "used"}]
              if osm_date else []),
            {"name": "Utility poles (street-level imagery)", "provider": "Mapillary",
             "url": "https://www.mapillary.com", "date": mapillary["last_seen_max"] if mapillary else None,
             "license": "CC BY-SA 4.0",
             "note": (f"{mapillary['count_in_bbox']:,} detections in the build area, seen in street photos from "
                      f"{mapillary['first_seen_min'][:4]} to {mapillary['last_seen_max'][:4]}; most last seen in "
                      f"{' and '.join(str(y) for y, _ in sorted(mapillary['top_last_seen_years'][:2]))}, so some may have moved or gone. "
                      "Does not separate power from phone/cable poles; some detections may be wrong.")
                     if mapillary else "not used"},
            {"name": "Civic clubs and super neighborhoods", "provider": "City of Houston",
             "url": "https://services.arcgis.com/NummVBqZSIJKUeVR/arcgis/rest/services",
             "date": cc_date, "license": "City of Houston open data",
             "note": f"COH_Civic_Clubs_view/5 last edited {cc_date}; COH_Super_Neighborhoods_view last edited {sn_date} "
                     f"(ArcGIS editingInfo.lastEditDate)"},
        ],
    }
    (GOLD / "meta.json").write_text(json.dumps(meta, indent=2))
