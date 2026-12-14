"""Cut a small, self-contained piece out of a v2 city build (docs/contract.md "v2 citywide").

Keeps the homes shards of the grid cells that touch a bbox (default: Lindale Park), walks every one
of their routes (the same walk as the browser) to find the block shards they need, and writes a
complete v2 data folder that the app can serve as is:

- homes/<cell>.json for those cells (whole shards: homes.pmtiles indexes them by position);
- blocks/<cell>.json for every cell a route passes through, trimmed to the blocks the routes use
  (other entries are kept as empty placeholders so block ids still line up) and to their points;
- index.json (cells limited to the cut, block_ranges whole), search.json (streets of the cut only),
- places.geojson (every place near the cut plus the 3 gas / 2 supermarkets nearest each kept home,
  so the browser's nearest places are the same as on the full build), areas touching the cut,
- every .pmtiles clipped to the cut's extent (all its zooms),
- meta.json with "cut": {name, bbox, cells} (and "fixture": true with --fixture).

Used for web/fixtures (?fixtures=1, tests) and for the artifact preview (web/tools/build_artifact_preview.py).

Usage: uv run python web/tools/cut_v2.py web/data web/fixtures --fixture
       uv run python web/tools/cut_v2.py web/data OUT [--bbox W,S,E,N] [--name "Lindale Park area"]
"""
import argparse, gzip, json, math, shutil, sys
from pathlib import Path

from pmtiles.reader import MmapSource, Reader, all_tiles
from pmtiles.tile import zxy_to_tileid
from pmtiles.writer import Writer

LINDALE = (-95.36975, 29.80369, -95.36111, 29.81361)  # Lindale Park civic club (all_areas.geojson cc-567)
MARKERS = ("index.json", "meta.json")

ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
ap.add_argument("src", type=Path, help="v2 build folder (web/data)")
ap.add_argument("out", type=Path, help="output folder (replaced if it holds a previous cut or v1 fixtures)")
ap.add_argument("--bbox", default=",".join(map(str, LINDALE)), help="W,S,E,N of the homes to keep (cells touching it)")
ap.add_argument("--name", default="Lindale Park area")
ap.add_argument("--fixture", action="store_true", help="mark as test data (meta.fixture = true)")
ap.add_argument("--tiles-min-zoom", type=int, default=0, help="drop tiles below this zoom (smaller fixtures)")
args = ap.parse_args()
src, out = args.src.resolve(), args.out.resolve()
W, S, E, N = map(float, args.bbox.split(","))
if out == src or src in out.parents:
    sys.exit("refusing to write into the source build")
if out.exists():
    if not any((out / m).exists() for m in MARKERS):
        sys.exit(f"refusing to replace {out}: it does not look like a data folder")
    shutil.rmtree(out)
(out / "homes").mkdir(parents=True)
(out / "blocks").mkdir()

rd = lambda p: json.loads((src / p).read_text())
def clean(o):  # a bare NaN is not JSON: write null (one city build had NaN rlen for homes without a route)
    if isinstance(o, float) and o != o:
        return None
    if isinstance(o, list):
        return [clean(x) for x in o]
    if isinstance(o, dict):
        return {k: clean(v) for k, v in o.items()}
    return o
wr = lambda p, o: (out / p).write_text(json.dumps(clean(o), separators=(",", ":"), sort_keys=True, allow_nan=False))
index, meta = rd("index.json"), rd("meta.json")
g = index["grid"]
cell_of = lambda lon, lat: f"{math.floor((lon - g['lon0']) / g['d'])}_{math.floor((lat - g['lat0']) / g['d'])}"
origin = lambda key: (g["lon0"] + int(key.split("_")[0]) * g["d"], g["lat0"] + int(key.split("_")[1]) * g["d"])

# Homes cells touching the bbox.
x0, y0 = map(int, cell_of(W, S).split("_"))
x1, y1 = map(int, cell_of(E, N).split("_"))
home_cells = [f"{x}_{y}" for x in range(x0, x1 + 1) for y in range(y0, y1 + 1) if index["cells"].get(f"{x}_{y}", {}).get("nh", 0) > 0]
if not home_cells:
    sys.exit("no homes in that bbox")

# Block lookup (as the browser: block_ranges, binary search).
import bisect
br = index["block_ranges"]
br_ids = [r[0] for r in br]
shards = {}
def block(i):
    key = br[bisect.bisect_right(br_ids, i) - 1][1]
    if key not in shards:
        shards[key] = rd(f"blocks/{key}.json")
        shards[key]["_keep"] = set()
    sh = shards[key]
    return sh, i - sh["id0"]

homes = {c: rd(f"homes/{c}.json") for c in home_cells}
n_routes = 0
for c, hs in homes.items():
    for k in range(hs["n"]):
        if hs["blk"][k] is None:
            continue
        sh, j = block(hs["blk"][k])
        sh["_keep"].add(j)
        d = hs["d"][k]
        if d is None or d == 0:
            continue
        node, nxt = (sh["b"][j], sh["nb"][j]) if d == 1 else (sh["a"][j], sh["na"][j])
        for _ in range(20000):
            if nxt is None:
                break
            sh, j = block(nxt)
            sh["_keep"].add(j)
            if sh["x"][j] == 1:
                break
            node, nxt = (sh["b"][j], sh["nb"][j]) if node == sh["a"][j] else (sh["a"][j], sh["na"][j])
        n_routes += 1

def decode(sv, prec=6):
    out, i, lat, lon = [], 0, 0, 0
    def nxt():
        nonlocal i
        r = s_ = 0
        while True:
            c = ord(sv[i]) - 63
            i += 1
            r |= (c & 31) << s_
            s_ += 5
            if c < 32:
                return ~(r >> 1) if r & 1 else r >> 1
    while i < len(sv):
        lat += nxt()
        lon += nxt()
        out.append((lon / 10 ** prec, lat / 10 ** prec))
    return out
route_box = [180, 90, -180, -90]

# Trimmed block shards: unused entries become empty placeholders (ids keep their positions).
POINT_FIELDS = {"names", "t_id", "t_x", "t_y", "t_h", "p_id", "p_x", "p_y", "p_c"}
for key, sh in shards.items():
    keep = sh.pop("_keep")
    for f, v in list(sh.items()):
        if f in POINT_FIELDS or not isinstance(v, list) or len(v) != sh["n"]:
            continue
        empty = "" if f == "g" else None if f in ("tr", "pl", "fl", "fz", "na", "nb") else 0
        sh[f] = [x if j in keep else empty for j, x in enumerate(v)]
    for j in keep:
        for lon, lat in decode(sh["g"][j], index.get("line_precision", 6)):
            route_box = [min(route_box[0], lon), min(route_box[1], lat), max(route_box[2], lon), max(route_box[3], lat)]
    sh["exits"] = {k: v for k, v in (sh.get("exits") or {}).items() if int(k) in keep}
    tr = {t for j in keep for t in (sh["tr"][j] or [])}
    pl = {p for j in keep for p in (sh["pl"][j] or [])}
    ti = [i for i, t in enumerate(sh.get("t_id") or []) if t in tr]
    pi = [i for i, p in enumerate(sh.get("p_id") or []) if p in pl]
    for f in ("t_id", "t_x", "t_y", "t_h"):
        sh[f] = [sh[f][i] for i in ti]
    for f in ("p_id", "p_x", "p_y", "p_c"):
        sh[f] = [sh[f][i] for i in pi]
    wr(f"blocks/{key}.json", sh)
for c, hs in homes.items():
    wr(f"homes/{c}.json", hs)

# index.json: only the cut's cells (blocks of cells outside it are never reached).
cells = {}
for key in set(home_cells) | set(shards):
    v = dict(index["cells"][key])
    if key not in homes:
        v["nh"] = 0
    if key not in shards:
        v["nb"] = 0
    cells[key] = v
index = {**index, "cells": cells, "extent": "cut", "n_homes": sum(h["n"] for h in homes.values())}
wr("index.json", index)

# Extent of the cut: the homes cells and every route from them, for tiles, places and areas.
lons = [origin(k)[0] for k in homes] + [origin(k)[0] + g["d"] for k in homes] + [route_box[0], route_box[2]]
lats = [origin(k)[1] for k in homes] + [origin(k)[1] + g["d"] for k in homes] + [route_box[1], route_box[3]]
EXT = (min(lons) - 0.003, min(lats) - 0.003, max(lons) + 0.003, max(lats) + 0.003)
inside = lambda lon, lat, b=EXT, m=0.0: b[0] - m <= lon <= b[2] + m and b[1] - m <= lat <= b[3] + m

# search.json: streets with homes in the kept cells.
sj = rd("search.json")
keep_ci = {i: c for i, c in enumerate(sj["cells"]) if c in homes}
new_cells = sorted(set(keep_ci.values()))
ci_new = {c: i for i, c in enumerate(new_cells)}
streets = []
for label, rngs in sj["streets"]:
    r = [[ci_new[keep_ci[ci]], lo, hi] for ci, lo, hi in rngs if ci in keep_ci]
    if r:
        streets.append([label, r])
wr("search.json", {**sj, "cells": new_cells, "streets": streets})

# places: near the cut, plus the nearest 3 gas / 2 supermarkets of every kept home (same answer as the full build).
places = rd("places.geojson")
feats = places["features"]
keep_p = {i for i, f in enumerate(feats) if inside(*f["geometry"]["coordinates"], m=0.02)}
for hs in homes.values():
    for k in range(hs["n"]):
        lon, lat = hs["lon"][k], hs["lat"][k]
        cx = math.cos(math.radians(lat))
        dd = sorted(((((f["geometry"]["coordinates"][0] - lon) * cx) ** 2 + (f["geometry"]["coordinates"][1] - lat) ** 2), i, f["properties"]["kind"]) for i, f in enumerate(feats))
        for kind, n in (("gas", 3), ("grocery", 2)):
            keep_p.update(i for _, i, kd in [x for x in dd if x[2] == kind][:n])
places["features"] = [f for i, f in enumerate(feats) if i in keep_p]
wr("places.geojson", places)

def fbbox(geom):
    c = geom["coordinates"]
    while isinstance(c[0][0], list):
        c = [p for r in c for p in r]
    return min(p[0] for p in c), min(p[1] for p in c), max(p[0] for p in c), max(p[1] for p in c)
for name in ("areas.geojson", "all_areas.geojson"):
    fc = rd(name)
    fc["features"] = [f for f in fc["features"] if (lambda b: not (b[2] < EXT[0] or b[0] > EXT[2] or b[3] < EXT[1] or b[1] > EXT[3]))(fbbox(f["geometry"]))]
    wr(name, fc)

# Tiles clipped to the extent.
def tile_range(z):
    n = 2 ** z
    tx = lambda lon: int((lon + 180) / 360 * n)
    ty = lambda lat: int((1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n)
    return tx(EXT[0]), ty(EXT[3]), tx(EXT[2]), ty(EXT[1])
for pm in sorted(src.glob("*.pmtiles")):
    with open(pm, "rb") as f:
        r = Reader(MmapSource(f))
        h, md = r.header(), r.metadata()
        keep = []
        for (z, x, y), data in all_tiles(r.get_bytes):
            a, b, c2, d2 = tile_range(z)
            if z >= args.tiles_min_zoom and a <= x <= c2 and b <= y <= d2:
                keep.append((zxy_to_tileid(z, x, y), data))
    keep.sort()
    with open(out / pm.name, "wb") as f:
        w = Writer(f)
        for tid, data in keep:
            w.write_tile(tid, data)
        h = {**h, "min_zoom": max(h["min_zoom"], args.tiles_min_zoom), "max_zoom": h["max_zoom"], "min_lon_e7": int(EXT[0] * 1e7), "min_lat_e7": int(EXT[1] * 1e7), "max_lon_e7": int(EXT[2] * 1e7), "max_lat_e7": int(EXT[3] * 1e7),
             "center_lon_e7": int((EXT[0] + EXT[2]) / 2 * 1e7), "center_lat_e7": int((EXT[1] + EXT[3]) / 2 * 1e7)}
        w.finalize(h, md)
    print(f"{pm.name}: {len(keep)} tiles, {(out / pm.name).stat().st_size / 1e6:.2f} MB")

meta = {**meta, "cut": {"name": args.name, "bbox": [W, S, E, N], "cells": sorted(homes)}}
if args.fixture:
    meta["fixture"] = True
wr("meta.json", meta)
total = sum(p.stat().st_size for p in out.rglob("*") if p.is_file())
files = sum(1 for p in out.rglob("*") if p.is_file())
print(f"cut '{args.name}': homes cells {sorted(homes)} ({index['n_homes']} homes, {n_routes} routes walked), "
      f"block shards {len(shards)}, places {len(places['features'])}, {files} files, {total / 1e6:.1f} MB -> {out}")
