"""Build small, hand-made FIXTURE data for the web app, following docs/contract.md exactly.

Fixtures are synthetic: a street grid placed roughly where Lindale Park is (north of
downtown Houston, east of I-45), with invented street names and invented scores. They
exist only so the app can be built and reviewed before the pipeline writes real data
to web/data/. The app shows a "fixture data" banner whenever it runs on them.

Usage (tippecanoe on PATH; pillow + pmtiles for the canopy raster):
    uv run --with pillow --with pmtiles python web/tools/make_fixtures.py   # writes web/fixtures/*

Redesign additions (docs/redesign-plan.md; names follow docs/contract.md "Redesign changes"):
public flood.pmtiles (layer `flood`, `zone`), flood_pieces.pmtiles (layer `flood_pieces`:
`block_id`, `zone`, `on_route`), canopy.pmtiles (PNG raster, z12-16), route_trees.geojson
(counted trees: `tree_id`, `height_m`, `route_ids` list), route_poles.geojson (counted poles:
`pole_id`, `route_ids`), gas top-3 and supermarket-only
grocery lists in addresses.json `nearest`, buildings `height_m`.
"""

from __future__ import annotations

import argparse
import heapq
import json
import math
import random
import shutil
import subprocess
import tempfile
from pathlib import Path

WEB = Path(__file__).resolve().parents[1]
OUT = WEB / "fixtures"
PRIVATE = WEB / "private"

rng = random.Random(20261212)

# Grid geometry (lon/lat). Streets run N-S at XS, E-W at YS.
XS = [-95.3600, -95.3580, -95.3560, -95.3540, -95.3520, -95.3500, -95.3480, -95.3460]
YS = [29.8040, 29.8055, 29.8070, 29.8085, 29.8100, 29.8115, 29.8130, 29.8145, 29.8160]
FEEDER_X = -95.3620  # I-45 frontage road (feeder)
MOTORWAY_X = -95.3634  # I-45 main lanes

NS_NAMES = ["Hollyhock St", "Bayberry St", "Fixture Ave", "Linden St", "Aspen St",
            "Cedar Glen St", "Willow Bend St", "Irvine Blvd"]
EW_NAMES = ["Pecan St", "Magnolia St", "Laurel St", "Cavanaugh St", "Juniper St",
            "Sweetgum St", "Redbud St", "Cypress St", "Elmore St"]

# Road class per street (index into NS / EW lists); everything else is residential.
NS_CLASS = {2: "tertiary", 7: "primary"}
EW_CLASS = {4: "secondary", 0: "tertiary"}

CRIT = {"residential": (1, "Residential"), "tertiary": (2, "Tertiary"),
        "secondary": (3, "Secondary"), "primary": (4, "Primary")}
FEET_PER_M = 3.28084


def dist_ft(a, b):
    """Equirectangular distance in feet; plenty for a fixture."""
    lat = math.radians((a[1] + b[1]) / 2)
    dx = (b[0] - a[0]) * math.cos(lat) * 111_320
    dy = (b[1] - a[1]) * 110_574
    return math.hypot(dx, dy) * FEET_PER_M


def pct_rank(values):
    """Percentile rank 0-100 (average rank for ties)."""
    order = sorted(values)
    n = len(values)
    out = []
    for v in values:
        lo = sum(1 for x in order if x < v)
        eq = sum(1 for x in order if x == v)
        out.append(round(100 * (lo + 0.5 * eq) / n, 1))
    return out


def build():
    blocks = []  # dicts with props + coords + node endpoints
    seg_counter = 0

    def add_block(seg_id, part, a, b, name, cls, subclass="", rank=None, label=None):
        if rank is None:
            rank, label = CRIT[cls]
        blocks.append({
            "block_id": f"{seg_id}:{part}", "name": name, "road_class": cls,
            "subclass": subclass, "crit_rank": rank, "crit_label": label,
            "coords": [list(a), list(b)], "a": tuple(a), "b": tuple(b),
        })

    # Local grid streets, split at every intersection.
    for i, x in enumerate(XS):
        seg_counter += 1
        sid = f"08b2fixture{seg_counter:04d}"
        cls = NS_CLASS.get(i, "residential")
        for j in range(len(YS) - 1):
            add_block(sid, j, (x, YS[j]), (x, YS[j + 1]), NS_NAMES[i], cls)
    for j, y in enumerate(YS):
        seg_counter += 1
        sid = f"08b2fixture{seg_counter:04d}"
        cls = EW_CLASS.get(j, "residential")
        # E-W streets reach west to the feeder.
        xs = [FEEDER_X] + XS
        for i in range(len(xs) - 1):
            add_block(sid, i, (xs[i], y), (xs[i + 1], y), EW_NAMES[j], cls)
    # Feeder (frontage road): freeway access, rank 5.
    seg_counter += 1
    sid = f"08b2fixture{seg_counter:04d}"
    ys = [YS[0] - 0.003] + YS + [YS[-1] + 0.003]
    for j in range(len(ys) - 1):
        add_block(sid, j, (FEEDER_X, ys[j]), (FEEDER_X, ys[j + 1]),
                  "North Fwy Service Rd", "secondary", "", 5, "Freeway access")
    # Motorway main lanes.
    seg_counter += 1
    sid = f"08b2fixture{seg_counter:04d}"
    add_block(sid, 0, (MOTORWAY_X, ys[0]), (MOTORWAY_X, ys[-1]), "I-45 (North Fwy)",
              "motorway", "", 5, "Freeway access")
    # On-ramps (links) from the feeder to the main lanes.
    ramps = []
    for k, y in enumerate([YS[1], YS[6]]):
        seg_counter += 1
        sid = f"08b2fixture{seg_counter:04d}"
        top = (MOTORWAY_X, y + 0.0012)
        add_block(sid, 0, (FEEDER_X, y), top, "I-45 South on-ramp", "motorway", "link",
                  5, "Freeway access")
        ramps.append({"node": (FEEDER_X, y), "top": top,
                      "exit": f"I-45 South on-ramp at {EW_NAMES[1 if k == 0 else 6]}"})

    # Lengths and synthetic exposure.
    # Trees: denser canopy toward the north-east; flood: a band along a fake bayou line;
    # poles: random, with a few corner poles.
    for blk in blocks:
        a, b = blk["a"], blk["b"]
        blk["length_ft"] = round(dist_ft(a, b), 1)
        mx, my = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
        local = blk["road_class"] in ("residential", "tertiary")
        tree = (2.0 + 6.0 * (mx - XS[0]) / (XS[-1] - XS[0]) + 4 * (my - YS[0]) / (YS[-1] - YS[0]))
        tree = max(0.0, tree * (1.0 if local else 0.35) + rng.uniform(-1.5, 1.5))
        bayou_d = abs((my - 29.8095) - 0.55 * (mx + 95.3530))  # diagonal "bayou"
        flood = max(0.0, 3.0 * (1 - bayou_d / 0.0016)) if bayou_d < 0.0016 else 0.0
        if flood == 0 and rng.random() < 0.12:
            flood = 1.0 * rng.random()  # scattered community flooding
        pole = rng.choice([0, 0, 0, 0.3, 0.6, 1.0, 1.5]) if blk["crit_rank"] < 5 else 0.0
        blk["tree_exp"] = round(tree, 2)
        blk["flood_exp"] = round(min(flood, 3.0), 2)
        blk["pole_exp"] = round(pole, 2)

    for key in ("tree", "flood", "pole"):
        ranks = pct_rank([b[f"{key}_exp"] for b in blocks])
        for b, r in zip(blocks, ranks):
            b[f"{key}_pct"] = r
    for b in blocks:
        t = 0.45 * b["tree_pct"] + 0.45 * b["flood_pct"] + 0.10 * b["pole_pct"]
        b["total_pct"] = round(t, 1)
        b["total_level"] = "low" if t < 45 else ("moderate" if t < 65 else "high")
        b["on_route"] = 0

    # Graph for routing: nodes are rounded endpoints; edges are blocks.
    # The main lanes are not part of the graph: a route ends at an on-ramp start.
    def key(p):
        return (round(p[0], 6), round(p[1], 6))

    graph: dict = {}
    for idx, blk in enumerate(blocks):
        if blk["road_class"] == "motorway":
            continue
        a, b = key(blk["a"]), key(blk["b"])
        # Criticality-style routing cost: prefer bigger roads a little.
        w = blk["length_ft"] * (1.0 - 0.08 * (blk["crit_rank"] - 1))
        graph.setdefault(a, []).append((b, w, idx))
        graph.setdefault(b, []).append((a, w, idx))

    ramp_by_node = {key(r["node"]): r for r in ramps}
    ramp_block = {key(blocks[i]["a"]): i for i, blk in enumerate(blocks)
                  if blk["subclass"] == "link"}

    def route_from(start_idx):
        """Dijkstra from both ends of the home block to the nearest on-ramp start."""
        blk = blocks[start_idx]
        dist, prev = {}, {}
        pq = []
        for end in (key(blk["a"]), key(blk["b"])):
            half = blk["length_ft"] / 2
            dist[end] = half
            prev[end] = None
            heapq.heappush(pq, (half, end))
        while pq:
            d, u = heapq.heappop(pq)
            if d > dist.get(u, math.inf):
                continue
            if u in ramp_by_node:
                path = [start_idx]
                edges = []
                n = u
                while prev[n] is not None:
                    pn, ei = prev[n]
                    edges.append(ei)
                    n = pn
                path += list(reversed(edges))
                path.append(ramp_block[u])
                length = sum(blocks[i]["length_ft"] for i in path[1:]) + blk["length_ft"] / 2
                return path, ramp_by_node[u], length
            for v, w, ei in graph.get(u, []):
                nd = d + w
                if nd < dist.get(v, math.inf):
                    dist[v] = nd
                    prev[v] = (u, ei)
                    heapq.heappush(pq, (nd, v))
        raise RuntimeError("no route")

    # Addresses: two homes per residential/tertiary block inside the grid.
    addresses, routes = [], {}
    for idx, blk in enumerate(blocks):
        if blk["road_class"] not in ("residential", "tertiary"):
            continue
        a, b = blk["a"], blk["b"]
        if min(a[0], b[0]) < XS[0] - 1e-9:
            continue  # stub west of the grid, next to the feeder
        ns = abs(a[0] - b[0]) < 1e-9
        # Block number: Houston-like hundreds from the grid index.
        if ns:
            j = YS.index(min(a[1], b[1]))
            base = 1100 + 100 * j
        else:
            i = XS.index(min(a[0], b[0]))
            base = 4500 + 100 * i
        for side, t in ((0, 0.3), (1, 0.7)):
            num = base + 2 * rng.randint(1, 20) + (1 if side else 0)
            off = 0.00012 * (1 if side else -1)
            lon = a[0] + (b[0] - a[0]) * t + (off if ns else 0)
            lat = a[1] + (b[1] - a[1]) * t + (0 if ns else off)
            # Contract round-1 format: one route per home start point; `first_leg` runs from the
            # home's snapped point to the end of its block, `blocks` are the whole blocks after it.
            route_id = f"r_{blk['block_id']}_{side}"
            path, ramp, _ = route_from(idx)
            nxt = blocks[path[1]]
            end = a if key(a) in (key(nxt["a"]), key(nxt["b"])) else b
            snap = (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
            # Round-3 contract: the route stops where it reaches the exit block (blocks[-1] == exit_id),
            # so length, counts and on_route cover first_leg + blocks[:-1] only.
            length = dist_ft(snap, end) + sum(blocks[i]["length_ft"] for i in path[1:-1])
            routes[route_id] = {
                "first_block": blk["block_id"],
                "first_leg": [[round(snap[0], 6), round(snap[1], 6)], [round(end[0], 6), round(end[1], 6)]],
                "blocks": [blocks[i]["block_id"] for i in path[1:]],
                "exit": ramp["exit"],
                "exit_id": blocks[path[-1]]["block_id"],
                "exit_lonlat": [round(ramp["node"][0], 6), round(ramp["node"][1], 6)],
                "length_ft": round(length, 0),
            }
            for i in path[:-1]:
                blocks[i]["on_route"] = 1
            addresses.append({
                "id": f"a{len(addresses) + 1:05d}",
                "label": f"{num} {blk['name']}",
                "lon": round(lon, 6), "lat": round(lat, 6),
                "area_id": "cc_fixture_lindale",
                "route_id": route_id,
            })
    addresses.sort(key=lambda r: (r["label"].split(" ", 1)[1], int(r["label"].split(" ")[0])))

    # Poles along local blocks, some at corners.
    poles = []
    for blk in blocks:
        if blk["pole_exp"] <= 0:
            continue
        n = max(1, int(blk["pole_exp"] * blk["length_ft"] / 100))
        for k in range(n):
            corner = k == 0 and rng.random() < 0.3
            t = 0.02 if corner else rng.uniform(0.15, 0.85)
            a, b = blk["a"], blk["b"]
            ns = abs(a[0] - b[0]) < 1e-9
            off = 0.00005
            lon = a[0] + (b[0] - a[0]) * t + (off if ns else 0)
            lat = a[1] + (b[1] - a[1]) * t + (0 if ns else off)
            src = rng.choice(["osm", "osm", "overture"])
            poles.append({"type": "Feature",
                          "properties": {"pole_id": f"p{len(poles) + 1:05d}", "source": src,
                                         "corner": corner},
                          "geometry": {"type": "Point",
                                       "coordinates": [round(lon, 6), round(lat, 6)]}})

    def bbox(coords):
        xs = [c[0] for c in coords]
        ys = [c[1] for c in coords]
        return [round(min(xs), 6), round(min(ys), 6), round(max(xs), 6), round(max(ys), 6)]

    def rect(w, s, e, n):
        return [[w, s], [e, s], [e, n], [w, n], [w, s]]

    lp = rect(XS[0] - 0.0004, YS[0] - 0.0004, XS[-1] + 0.0004, YS[-1] + 0.0004)
    fh = rect(XS[-1] + 0.0010, YS[0], XS[-1] + 0.0110, YS[-1] - 0.002)
    sn = rect(FEEDER_X - 0.004, YS[0] - 0.010, XS[-1] + 0.014, YS[-1] + 0.008)
    areas = {"type": "FeatureCollection", "features": [
        {"type": "Feature",
         "properties": {"area_id": "cc_fixture_lindale", "name": "Lindale Park (fixture)",
                        "kind": "civic_club", "bbox": bbox(lp), "built": True},
         "geometry": {"type": "Polygon", "coordinates": [lp]}},
        {"type": "Feature",
         "properties": {"area_id": "cc_fixture_heights", "name": "Fixture Heights",
                        "kind": "civic_club", "bbox": bbox(fh), "built": False},
         "geometry": {"type": "Polygon", "coordinates": [fh]}},
        {"type": "Feature",
         "properties": {"area_id": "sn_fixture_northside", "name": "Northside (fixture)",
                        "kind": "super_neighborhood", "bbox": bbox(sn), "built": True},
         "geometry": {"type": "Polygon", "coordinates": [sn]}},
    ]}

    meta = {
        "built_at": "2026-12-12T00:00:00Z (FIXTURE)",
        "scoring_extent": "Fixture grid only (synthetic). Real runs: City of Houston.",
        "fixture": True,
        "sources": [
            {"name": "Overture Maps transportation segments", "provider": "Overture Maps Foundation",
             "url": "https://docs.overturemaps.org/", "date": "release 2026-11-18.0",
             "license": "ODbL", "note": "Fixture: street grid and names are invented."},
            {"name": "Civic clubs and super neighborhoods", "provider": "City of Houston",
             "url": "https://services.arcgis.com/NummVBqZSIJKUeVR/arcgis/rest/services/COH_Civic_Clubs_view/FeatureServer/5",
             "date": "fixture", "license": "City of Houston open data",
             "note": "Fixture: boundaries are rectangles."},
            {"name": "Canopy height model v2", "provider": "Meta / World Resources Institute",
             "url": "https://dataforgood-fb-data.s3.amazonaws.com/forests/v2/", "date": "fixture",
             "license": "CC BY 4.0", "note": "Fixture: tree exposure values are synthetic."},
            {"name": "MAAPNext flood hazard zones", "provider": "Harris County Flood Control District",
             "url": "https://www.maapnext.org/", "date": "fixture", "license": "Terms pending",
             "note": "Fixture: zone areas are invented bands. Published as a project decision while HCFCD terms are pending (2026-12-13)."},
            {"name": "Power poles", "provider": "OpenStreetMap contributors; Overture Maps",
             "url": "https://www.openstreetmap.org/copyright", "date": "fixture", "license": "ODbL",
             "note": "Potential hazard only (watch for). Fixture: positions are synthetic."},
        ],
    }

    roads_fc = {"type": "FeatureCollection", "features": [
        {"type": "Feature",
         "properties": {k: v for k, v in b.items() if k not in ("coords", "a", "b")},
         "geometry": {"type": "LineString", "coordinates": b["coords"]}} for b in blocks]}
    extras = extend(blocks, routes, addresses, poles, ramps, areas, meta)
    return roads_fc, {"routes": routes}, {"addresses": addresses}, areas, \
        {"type": "FeatureCollection", "features": poles}, meta, extras


def seg_dist_ft(p, a, b):
    """Distance in feet from point p to segment a-b (local equirectangular)."""
    lat = math.radians(p[1])
    kx, ky = math.cos(lat) * 111_320 * FEET_PER_M, 110_574 * FEET_PER_M
    px, py = p[0] * kx, p[1] * ky
    ax, ay, bx, by = a[0] * kx, a[1] * ky, b[0] * kx, b[1] * ky
    dx, dy = bx - ax, by - ay
    t = 0.0 if dx == dy == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def flood_zone(v):
    if v <= 0:
        return None
    return "Extreme" if v >= 2.5 else "High" if v >= 1.5 else "Moderate" if v >= 0.75 else "Community"


def extend(blocks, routes, addresses, poles, ramps, areas, meta):
    """Contract 'Additions': route counts, nearest places, buildings, places, on-ramps, all areas."""
    by_id = {b["block_id"]: b for b in blocks}
    weight = {"Extreme": 3, "High": 2, "Moderate": 1, "Community": 1}
    for r in routes.values():
        driven = r["blocks"][:-1] if r["blocks"] and r["blocks"][-1] == r.get("exit_id") else r["blocks"]
        rb = [by_id[i] for i in ([r["first_block"]] if r.get("first_block") else []) + driven]
        trees = sum(round(b["tree_exp"] * b["length_ft"] / 100 * 0.35) for b in rb
                    if b["road_class"] != "motorway")
        npoles = sum(1 for p in poles
                     if any(seg_dist_ft(p["geometry"]["coordinates"], b["a"], b["b"]) <= 35 for b in rb))
        flood_ft = {"Extreme": 0, "High": 0, "Moderate": 0, "Community": 0}
        for b in rb:
            z = flood_zone(b["flood_exp"])
            if z:
                flood_ft[z] += round(b["length_ft"] * min(1.0, 0.4 + b["flood_exp"] / 5))
        worst = max((z for z, v in flood_ft.items() if v > 0), key=lambda z: weight[z], default=None)
        r["counts"] = {"trees": int(trees), "poles": npoles, "flood_ft": flood_ft, "flood_worst": worst}

    place_specs = [
        ("gas", "Fixture Fuel #1", -95.3462, 29.8072, "4610 Irvine Blvd"),
        ("gas", "Northside Gas & Go (fixture)", -95.3586, 29.8101, "1305 Juniper St"),
        ("gas", "Quick Stop Fuel (fixture)", -95.3446, 29.8158, "5021 Irvine Blvd"),
        ("gas", "Bayou Fuel (fixture)", -95.3512, 29.8031, "900 Pecan St"),
        ("grocery", "H-E-B (fixture)", -95.3440, 29.8124, "4890 Irvine Blvd"),
        ("grocery", "Kroger (fixture)", -95.3625, 29.8172, "1702 N Main St"),
    ]
    places = [{"type": "Feature",
               "properties": {"place_id": f"pl{i + 1:03d}", "name": n, "kind": k, "address": ad},
               "geometry": {"type": "Point", "coordinates": [x, y]}}
              for i, (k, n, x, y, ad) in enumerate(place_specs)]
    onramps = [{"type": "Feature",
                "properties": {"exit_id": f"x{i + 1:02d}", "name": r["exit"], "highway": "I-45"},
                "geometry": {"type": "Point", "coordinates": [round(r["node"][0], 6), round(r["node"][1], 6)]}}
               for i, r in enumerate(ramps)]

    def nearest(a, feats, n=1, namekey="name"):
        best = sorted(feats, key=lambda f: dist_ft((a["lon"], a["lat"]), f["geometry"]["coordinates"]))[:n]
        out = []
        for f in best:
            c = f["geometry"]["coordinates"]
            out.append({"name": f["properties"][namekey], "brand": f["properties"][namekey].replace(" (fixture)", ""),
                        "lon": c[0], "lat": c[1], "dist_ft": round(dist_ft((a["lon"], a["lat"]), c))})
        return out

    for a in addresses:
        a["nearest"] = {
            "gas": nearest(a, [p for p in places if p["properties"]["kind"] == "gas"], 3),
            "grocery": nearest(a, [p for p in places if p["properties"]["kind"] == "grocery"], 2),
            "onramp": nearest(a, onramps)[0],
        }
    meta["nearest_distance"] = "straight-line (fixture)"

    # Buildings: a house footprint next to every address, plus a box at every place.
    bfeats = []

    def box(cx, cy, w_m, h_m, height):
        dx = w_m / 2 / (111_320 * math.cos(math.radians(cy)))
        dy = h_m / 2 / 110_574
        ring = [[cx - dx, cy - dy], [cx + dx, cy - dy], [cx + dx, cy + dy], [cx - dx, cy + dy], [cx - dx, cy - dy]]
        bfeats.append({"type": "Feature", "properties": {"height": height, "height_m": height},
                       "geometry": {"type": "Polygon", "coordinates": [[[round(x, 7), round(y, 7)] for x, y in ring]]}})

    for a in addresses:
        ns = a["label"].split(" ", 1)[1] in NS_NAMES
        lon = a["lon"] + (0.00008 if ns and a["lon"] > round(a["lon"], 3) else 0)
        box(a["lon"], a["lat"], 12 if ns else 16, 16 if ns else 12, round(rng.uniform(4, 8), 1))
        for k in (-1, 1):  # neighbours on the same side
            off = 0.00022 * k
            box(a["lon"] + (0 if ns else off), a["lat"] + (off if ns else 0), 11, 11, round(rng.uniform(4, 7), 1))
    for p in places:
        x, y = p["geometry"]["coordinates"]
        box(x + 0.0001, y + 0.0001, 30, 22, 6.0)

    # All Houston neighborhoods (fixture): a coarse grid of invented areas, plus the scored ones.
    all_feats = []
    names = ["Acres Homes", "Greenspoint", "Kashmere", "Fifth Ward", "Second Ward", "Montrose",
             "Heights", "Spring Branch", "Sharpstown", "Alief", "Gulfton", "Third Ward",
             "Sunnyside", "South Park", "Edgebrook", "Clear Lake", "Kingwood", "Westchase",
             "Braeburn", "Magnolia Park", "Denver Harbor", "Settegast", "Trinity Gardens", "Northshore"]
    w0, s0, nx, ny, step = -95.62, 29.62, 6, 4, 0.075
    k = 0
    for j in range(ny):
        for i in range(nx):
            w, s = w0 + i * step, s0 + j * step
            e, n = w + step * 0.96, s + step * 0.96
            ring = [[w, s], [e, s], [e, n], [w, n], [w, s]]
            ring = [[round(x, 4), round(y, 4)] for x, y in ring]
            # leave a hole in the grid where the scored fixture areas sit
            if w < XS[0] < e and s < YS[0] < n:
                continue
            all_feats.append({"type": "Feature",
                              "properties": {"area_id": f"sn_fixture_{k:02d}", "name": f"{names[k % len(names)]} (fixture)",
                                             "kind": "super_neighborhood",
                                             "bbox": [ring[0][0], ring[0][1], ring[2][0], ring[2][1]], "built": False},
                              "geometry": {"type": "Polygon", "coordinates": [ring]}})
            k += 1
    all_areas = {"type": "FeatureCollection", "features": areas["features"] + all_feats}
    return {
        "places.geojson": {"type": "FeatureCollection", "features": places},
        "onramps.geojson": {"type": "FeatureCollection", "features": onramps},
        "all_areas.geojson": all_areas,
        "_buildings": {"type": "FeatureCollection", "features": bfeats},
    }


def flood_fixture():
    """Two smoothed-looking polygons along the fake bayou, plus one community-flooding patch."""
    feats = []

    def band(width, zone, weight):
        pts_l, pts_r = [], []
        for k in range(21):
            x = XS[0] - 0.001 + k * (XS[-1] - XS[0] + 0.002) / 20
            y = 29.8095 + 0.55 * (x + 95.3530) + 0.0002 * math.sin(k / 2)
            pts_l.append([round(x, 6), round(y + width, 6)])
            pts_r.append([round(x, 6), round(y - width, 6)])
        ring = pts_l + list(reversed(pts_r)) + [pts_l[0]]
        feats.append({"type": "Feature", "properties": {"zone": zone, "weight": weight},
                      "geometry": {"type": "Polygon", "coordinates": [ring]}})

    band(0.0016, "Moderate", 1)
    band(0.0010, "High", 2)
    band(0.0004, "Extreme", 3)
    c = [-95.3485, 29.8150]
    ring = [[round(c[0] + 0.0008 * math.cos(t / 8 * math.pi), 6),
             round(c[1] + 0.0006 * math.sin(t / 8 * math.pi), 6)] for t in range(16)]
    ring.append(ring[0])
    feats.append({"type": "Feature", "properties": {"zone": "Community", "weight": 1},
                  "geometry": {"type": "Polygon", "coordinates": [ring]}})
    return {"type": "FeatureCollection", "features": feats}


def in_ring(pt, ring):
    x, y = pt
    inside = False
    for i in range(len(ring) - 1):
        (x1, y1), (x2, y2) = ring[i], ring[i + 1]
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            inside = not inside
    return inside


def flood_pieces(roads, flood):
    """Street pieces by exclusive zone (Extreme > High > Moderate/Community): sample each block,
    keep runs whose sample points fall in a zone. Fixture-grade geometry."""
    prio = {"Extreme": 0, "High": 1, "Moderate": 2, "Community": 3}
    polys = sorted(flood["features"], key=lambda f: prio[f["properties"]["zone"]])

    def zone_at(p):
        for f in polys:
            if in_ring(p, f["geometry"]["coordinates"][0]):
                return f["properties"]["zone"]
        return None

    out = []
    for blk in roads["features"]:
        a, b = blk["geometry"]["coordinates"][0], blk["geometry"]["coordinates"][-1]
        n = 24
        pts = [[a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n] for k in range(n + 1)]
        zones = [zone_at(p) for p in pts]
        k = 0
        while k < n:
            z = zones[k]
            j = k
            while j < n and zones[j + 1] == z:
                j += 1
            if z and j > k:
                out.append({"type": "Feature", "properties": {"block_id": blk["properties"]["block_id"], "zone": z,
                                                              "on_route": int(blk["properties"].get("on_route", 0))},
                            "geometry": {"type": "LineString", "coordinates": [[round(c, 7) for c in pts[k]], [round(c, 7) for c in pts[j]]]}})
            k = j + 1 if j > k else k + 1
    return {"type": "FeatureCollection", "features": out}


def route_trees(roads, routes):
    """Counted trees per route (route_trees.geojson): `counts.trees` points beside the driven road."""
    geom = {f["properties"]["block_id"]: f["geometry"]["coordinates"] for f in roads["features"]}
    feats, tid = [], 0
    for rid, r in sorted(routes["routes"].items()):
        lines = [r["first_leg"]] + [geom[b] for b in (r["blocks"][:-1] if r["blocks"] and r["blocks"][-1] == r.get("exit_id") else r["blocks"])]
        n = r["counts"]["trees"]
        trng = random.Random(rid)
        for k in range(n):
            l = lines[k % len(lines)]
            a, b = l[0], l[-1]
            t = trng.uniform(0.1, 0.9)
            ns = abs(a[0] - b[0]) < 1e-9
            off = trng.choice([-1, 1]) * 0.00009
            tid += 1
            feats.append({"type": "Feature", "properties": {"route_ids": [rid], "tree_id": f"t{tid:05d}", "height_m": round(trng.uniform(6, 18), 1)},
                          "geometry": {"type": "Point", "coordinates": [round(a[0] + (b[0] - a[0]) * t + (off if ns else 0), 6),
                                                                        round(a[1] + (b[1] - a[1]) * t + (0 if ns else off), 6)]}})
    return {"type": "FeatureCollection", "features": feats}


def route_poles(roads, routes, poles):
    """Counted poles per route (route_poles.geojson): the `counts.poles` poles nearest the driven road,
    with `pole_id` and a sorted `route_ids` list (same shape as route_trees)."""
    import math
    geom = {f["properties"]["block_id"]: f["geometry"]["coordinates"] for f in roads["features"]}

    def seg_d(p, a, b):
        k = math.cos(math.radians(p[1])) * 111320
        ax, ay, bx, by = (a[0] - p[0]) * k, (a[1] - p[1]) * 110570, (b[0] - p[0]) * k, (b[1] - p[1]) * 110570
        dx, dy = bx - ax, by - ay
        L = dx * dx + dy * dy
        t = max(0.0, min(1.0, -(ax * dx + ay * dy) / L)) if L else 0.0
        return math.hypot(ax + t * dx, ay + t * dy)

    by_pole = {}
    for rid, r in sorted(routes["routes"].items()):
        n = r["counts"]["poles"]
        if not n:
            continue
        lines = [r["first_leg"]] + [geom[b] for b in (r["blocks"][:-1] if r["blocks"] and r["blocks"][-1] == r.get("exit_id") else r["blocks"])]
        lines = [l for l in lines if len(l) >= 2]
        scored = sorted((min(seg_d(f["geometry"]["coordinates"], l[i - 1], l[i]) for l in lines for i in range(1, len(l))), k)
                        for k, f in enumerate(poles["features"]))
        for _, k in scored[:n]:
            by_pole.setdefault(k, []).append(rid)
    feats = [{"type": "Feature", "properties": {"pole_id": poles["features"][k]["properties"].get("pole_id", f"p{k}"), "route_ids": sorted(rids)},
              "geometry": poles["features"][k]["geometry"]} for k, rids in sorted(by_pole.items())]
    return {"type": "FeatureCollection", "features": feats}


def canopy_raster(out: Path):
    """canopy.pmtiles: 256 px PNG tiles z12-16, green with alpha by synthetic canopy height."""
    from PIL import Image
    from pmtiles.tile import Compression, TileType, zxy_to_tileid
    from pmtiles.writer import Writer
    import io

    w, s, e, n = XS[0] - 0.004, YS[0] - 0.003, XS[-1] + 0.004, YS[-1] + 0.003

    def tile_xy(lon, lat, z):
        x = (lon + 180) / 360 * 2 ** z
        y = (1 - math.log(math.tan(math.radians(lat)) + 1 / math.cos(math.radians(lat))) / math.pi) / 2 * 2 ** z
        return x, y

    def height_at(lon, lat):  # smooth synthetic "crowns" between the streets
        v = 0.0
        for cx, cy, r, h in CROWNS:
            d = math.hypot((lon - cx) * 96_000, (lat - cy) * 111_000)
            if d < r:
                v = max(v, h * (1 - (d / r) ** 2))
        return v

    tiles = []
    for z in range(12, 17):
        x0, y0 = tile_xy(w, n, z)
        x1, y1 = tile_xy(e, s, z)
        for tx in range(int(x0), int(x1) + 1):
            for ty in range(int(y0), int(y1) + 1):
                im = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
                px = im.load()
                step = 4
                for i in range(0, 256, step):
                    for j in range(0, 256, step):
                        lon = (tx + (i + 2) / 256) / 2 ** z * 360 - 180
                        yy = math.pi * (1 - 2 * (ty + (j + 2) / 256) / 2 ** z)
                        lat = math.degrees(math.atan(math.sinh(yy)))
                        h = height_at(lon, lat)
                        if h >= 3:
                            a = int(min(200, 60 + h * 7))
                            for di in range(step):
                                for dj in range(step):
                                    px[i + di, j + dj] = (47, 106, 52, a)
                buf = io.BytesIO()
                im.save(buf, "PNG", optimize=True)
                tiles.append((zxy_to_tileid(z, tx, ty), buf.getvalue()))
    tiles.sort()
    with open(out, "wb") as f:
        wr = Writer(f)
        for tid, data in tiles:
            wr.write_tile(tid, data)
        wr.finalize({"tile_type": TileType.PNG, "tile_compression": Compression.NONE, "min_zoom": 12, "max_zoom": 16,
                     "min_lon_e7": int(w * 1e7), "min_lat_e7": int(s * 1e7), "max_lon_e7": int(e * 1e7), "max_lat_e7": int(n * 1e7),
                     "center_zoom": 14, "center_lon_e7": int((w + e) / 2 * 1e7), "center_lat_e7": int((s + n) / 2 * 1e7)},
                    {"name": "canopy (fixture)", "attribution": "Fixture canopy (synthetic)", "format": "png"})


_crng = random.Random(7)
CROWNS = [(_crng.uniform(XS[0] - 0.003, XS[-1] + 0.003), _crng.uniform(YS[0] - 0.002, YS[-1] + 0.002),
           _crng.uniform(6, 16), _crng.uniform(4, 20)) for _ in range(900)]


def tippecanoe(geojson: dict, out: Path, layer: str, minzoom: int = 10):
    if not shutil.which("tippecanoe"):
        raise SystemExit("tippecanoe not found on PATH")
    with tempfile.TemporaryDirectory() as td:
        src = Path(td) / f"{layer}.geojson"
        src.write_text(json.dumps(geojson))
        subprocess.run(["tippecanoe", "-q", "-o", str(out), "-l", layer, f"-Z{minzoom}", "-z16",
                        "-r1", "--no-feature-limit", "--no-tile-size-limit",
                        "--no-simplification-of-shared-nodes", "--force", str(src)], check=True)


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--no-canopy", action="store_true", help="skip the canopy raster (needs pillow + pmtiles)")
    args = ap.parse_args()
    OUT.mkdir(parents=True, exist_ok=True)
    roads, routes, addresses, areas, poles, meta, extras = build()
    flood = flood_fixture()
    pieces = flood_pieces(roads, flood)
    tippecanoe(roads, OUT / "roads.pmtiles", "blocks")
    tippecanoe(pieces, OUT / "flood_pieces.pmtiles", "flood_pieces")
    tippecanoe(flood, OUT / "flood.pmtiles", "flood")
    (OUT / "route_trees.geojson").write_text(json.dumps(route_trees(roads, routes)) + "\n")
    (OUT / "route_poles.geojson").write_text(json.dumps(route_poles(roads, routes, poles)) + "\n")
    if not args.no_canopy:
        canopy_raster(OUT / "canopy.pmtiles")
    tippecanoe(extras.pop("_buildings"), OUT / "buildings.pmtiles", "buildings", minzoom=13)
    for name, obj in extras.items():
        (OUT / name).write_text(json.dumps(obj, indent=1) + "\n")
    for name, obj in (("routes.json", routes), ("addresses.json", addresses),
                      ("areas.geojson", areas), ("poles.geojson", poles), ("meta.json", meta)):
        (OUT / name).write_text(json.dumps(obj, indent=1) + "\n")
    print(f"fixtures: {len(roads['features'])} blocks, {len(routes['routes'])} routes, "
          f"{len(addresses['addresses'])} addresses, {len(poles['features'])} poles -> {OUT}")


if __name__ == "__main__":
    main()
