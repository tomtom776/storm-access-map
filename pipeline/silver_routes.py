"""Silver step 5: homes, neighbourhood assignment, one route out per home, nearest places.

- Homes = Overture addresses inside the pilot civic club polygon(s), one per (number, street).
- Area = the smallest civic club or super neighbourhood polygon that contains the home (SQL).
- Each home snaps to the nearest drivable, non-freeway block (SQL) and gets ONE route to the
  nearest freeway entry (on-ramp or frontage road/feeder of I-45, I-610, I-10, I-69/US-59) on a
  directed graph (one-way streets respected). Cost = travel time at default speeds by class.
  Hazards and poles never change the route; nothing is ever closed.
- Routes are deduplicated by their block sequence.
- Nearest gas / grocery: straight-line distance (SQL). Nearest on-ramp: the route's exit,
  network distance along the route.

Outputs: data/silver/homes.parquet, routes.parquet, route_blocks.parquet, exits.parquet
"""
from __future__ import annotations

import hashlib
import heapq
import json

import pandas as pd

from .common import BRONZE, CRS_FT, POLE_REACH_FT, SILVER, connect, log

SPEED_MPH = {  # default speeds (no usable speed_limits in Overture here)
    "motorway": 60, "trunk": 50, "primary": 40, "secondary": 35, "tertiary": 30,
    "residential": 25, "unclassified": 25, "living_street": 15, "service": 15, "unknown": 20,
}
LINK_MPH = 35
FRONTAGE_MPH = 40
SNAP_MAX_FT = 600.0
SNAP_NAME_FT = 197.0  # ~60 m: prefer the address street within this distance
GAS = ("gas_station", "truck_gas_station", "fueling_station")
GROCERY_EXTRA = ("supermarket",)  # plus any category ending in 'grocery_store'
PLACE_MIN_CONF = 0.6
# Overture's grocery_store category is noisy; drop obvious non-grocers by name
GROCERY_NAME_EXCLUDE = r"(?i)\b(tea|coffee|roast\w*|prayer|church|llc|inc|enterprises|services|wholesale|factory|company|corp\.?)\b"


def _speed(r) -> float:
    if r.is_frontage:
        return FRONTAGE_MPH
    if r.subclass == "link":
        return LINK_MPH
    return SPEED_MPH.get(r.road_class, 20)


def area_sql(con) -> None:
    """Create table `areas` (area_id, name, kind, area, geometry) from COH civic clubs + super neighbourhoods.

    area_id: `cc-<CivicID>` when CivicID is non-null, > 0 and unique in the layer, else
    `cc-o<OBJECTID>`; `sn-<POLYID>` likewise, else `sn-o<OBJECTID>`. Always unique.
    """
    con.execute(f"""
    CREATE OR REPLACE TABLE areas AS
    WITH cc AS (
      SELECT *, count(*) OVER (PARTITION BY CivicID) AS n_same FROM '{BRONZE / "coh_civic_clubs.parquet"}'
      WHERE geometry IS NOT NULL
    ), sn AS (
      SELECT *, count(*) OVER (PARTITION BY POLYID) AS n_same FROM '{BRONZE / "coh_super_neighborhoods.parquet"}'
      WHERE geometry IS NOT NULL
    )
    SELECT CASE WHEN CivicID IS NOT NULL AND CivicID > 0 AND n_same = 1 THEN 'cc-' || CivicID::BIGINT::VARCHAR
                ELSE 'cc-o' || OBJECTID::BIGINT::VARCHAR END AS area_id,
           CivicName AS name, 'civic_club' AS kind,
           ST_Area(ST_Transform(geometry, 'EPSG:4326', '{CRS_FT}', always_xy := true)) AS area, geometry::GEOMETRY AS geometry
    FROM cc
    UNION ALL
    SELECT CASE WHEN POLYID IS NOT NULL AND POLYID > 0 AND n_same = 1 THEN 'sn-' || POLYID::BIGINT::VARCHAR
                ELSE 'sn-o' || OBJECTID::BIGINT::VARCHAR END,
           SNBNAME, 'super_neighborhood',
           ST_Area(ST_Transform(geometry, 'EPSG:4326', '{CRS_FT}', always_xy := true)), geometry::GEOMETRY
    FROM sn
    """)
    dup = con.execute("SELECT count(*) - count(DISTINCT area_id), count(*) - count(area_id) FROM areas").fetchone()
    if dup != (0, 0):
        raise SystemExit(f"area_id not unique / null: {dup}")


def run(area: str) -> None:
    con = connect()
    area_sql(con)
    pilot = con.execute("SELECT area_id, name FROM areas WHERE kind='civic_club' AND lower(name) LIKE ?",
                        [f"%{area.lower()}%"]).fetchall()
    if not pilot:
        raise SystemExit(f"No civic club matching {area!r}")
    log.info("pilot civic club(s): %s", pilot)
    ids = ",".join(f"'{a}'" for a, _ in pilot)
    tr = lambda col: f"ST_Transform({col}, 'EPSG:4326', '{CRS_FT}', always_xy := true)"  # noqa: E731

    # ---- homes: addresses in the pilot polygon, one per (number, street); area = smallest polygon
    con.execute(f"""
    CREATE TABLE pilot AS SELECT ST_Union_Agg(geometry) AS g FROM areas WHERE area_id IN ({ids});
    CREATE TABLE homes0 AS
    SELECT a.* REPLACE (a.geometry::GEOMETRY AS geometry) FROM '{BRONZE / "overture_addresses.parquet"}' a, pilot
    WHERE ST_Intersects(a.geometry::GEOMETRY, pilot.g) AND a.number IS NOT NULL AND a.street IS NOT NULL
    QUALIFY row_number() OVER (PARTITION BY a.number, upper(a.street) ORDER BY a.unit NULLS FIRST, a.id) = 1;
    CREATE TABLE homes1 AS
    SELECT h.id, h.number, h.street, h.postcode, h.geometry,
           arg_min(ar.area_id, ar.area) AS area_id
    FROM homes0 h JOIN areas ar ON ST_Intersects(h.geometry, ar.geometry)
    GROUP BY ALL;
    """)
    # ---- snap to the nearest drivable non-freeway block
    con.execute(f"""
    CREATE TABLE sb AS SELECT block_id, upper(trim(name)) AS uname, {tr('geometry')} AS g FROM '{SILVER / "blocks.parquet"}'
      WHERE road_class NOT IN ('motorway', 'trunk');
    CREATE TABLE hp AS SELECT id, upper(trim(street)) AS ustreet, {tr('geometry')} AS g FROM homes1;
    -- prefer a block on the address's own street within SNAP_NAME_FT, else the nearest block
    CREATE TABLE cand AS
    SELECT hp.id, sb.block_id, ST_Distance(hp.g, sb.g) AS d, ST_LineLocatePoint(sb.g, hp.g) AS t,
           (sb.uname = hp.ustreet) AS same_street
    FROM hp JOIN sb ON ST_DWithin(hp.g, sb.g, {SNAP_MAX_FT});
    CREATE TABLE snap AS
    SELECT id, block_id, d AS snap_ft, t, same_street FROM cand
    QUALIFY row_number() OVER (PARTITION BY id ORDER BY (same_street AND d <= {SNAP_NAME_FT}) DESC, d, block_id) = 1;
    """)
    homes = con.execute("""SELECT h.id, h.number, h.street, h.postcode, h.area_id,
                                  ST_X(h.geometry) AS lon, ST_Y(h.geometry) AS lat, s.block_id, s.t, s.snap_ft, s.same_street
                           FROM homes1 h LEFT JOIN snap s USING (id) ORDER BY h.id""").df()
    log.info("homes: %d (snapped %d; %.1f%% snapped to a block of a different street)", len(homes),
             homes.block_id.notna().sum(), 100 * (1 - homes.same_street.fillna(False).astype(bool).mean()))

    # ---- graph
    blocks = pd.read_parquet(SILVER / "blocks.parquet",
                             columns=["block_id", "from_node", "to_node", "name", "road_class", "subclass",
                                      "fwd_ok", "bwd_ok", "length_ft", "is_frontage", "is_target", "highway"])
    blocks["cost"] = blocks.length_ft / (blocks.apply(_speed, axis=1) * 5280 / 3600)  # seconds
    B = blocks.set_index("block_id")
    radj: dict[str, list] = {}   # reverse adjacency: node b -> [(a, block_id, cost)] for edges a->b
    dist: dict[str, float] = {}
    nxt: dict[str, tuple] = {}   # node -> (block_id, next_node or None if the block is the target)
    heap = []
    for r in blocks.itertuples():
        dirs = []
        if r.fwd_ok:
            dirs.append((r.from_node, r.to_node))
        if r.bwd_ok:
            dirs.append((r.to_node, r.from_node))
        for a, b in dirs:
            if r.is_target:
                if r.cost < dist.get(a, float("inf")):
                    dist[a] = r.cost
                    nxt[a] = (r.block_id, None, b)
            else:
                radj.setdefault(b, []).append((a, r.block_id, r.cost))
    heap = [(d, n) for n, d in dist.items()]
    heapq.heapify(heap)
    done = set()
    while heap:
        d, n = heapq.heappop(heap)
        if n in done:
            continue
        done.add(n)
        for a, bid, c in radj.get(n, []):
            nd = d + c
            if nd < dist.get(a, float("inf")):
                dist[a] = nd
                nxt[a] = (bid, n, None)
                heapq.heappush(heap, (nd, a))
    log.info("graph: %d blocks, %d nodes can reach a freeway entry", len(blocks), len(dist))

    def chain(node):
        out = []
        while True:
            bid, n2, end = nxt[node]
            out.append((bid, node))
            if n2 is None:
                return out, end
            node = n2

    # Each home starts at its snapped point on its block and drives toward whichever end of that
    # block gives the faster total (one-way respected). Only the part of the block AHEAD of the
    # home (the "first leg") is part of the route; routes are therefore per home (deduplicated
    # when two addresses snap to the same point).
    routes, route_of = {}, {}
    for h in homes.itertuples():
        if not isinstance(h.block_id, str):
            continue
        b = B.loc[h.block_id]
        t = round(float(h.t), 5)
        if b.is_target:  # the home is already on a feeder / ramp
            d, rest, exit_block, entry = "none", [], h.block_id, None
        else:
            opts = []
            if b.fwd_ok and b.to_node in dist:
                opts.append(((1 - t) * b.cost + dist[b.to_node], "fwd", b.to_node))
            if b.bwd_ok and b.from_node in dist:
                opts.append((t * b.cost + dist[b.from_node], "bwd", b.from_node))
            if not opts:
                continue
            _, d, start = min(opts)
            chain_ = chain(start)[0]
            rest = [bid for bid, _ in chain_]
            exit_block, entry = chain_[-1]
        key = f"{h.block_id}|{d}|{t:.5f}|" + "|".join(rest)
        rid = "r" + hashlib.sha1(key.encode()).hexdigest()[:10]
        if rid not in routes:
            routes[rid] = {"route_id": rid, "first_block": h.block_id, "dir": d, "t": t, "blocks": rest,
                           "exit_block": exit_block, "entry_node": entry}
        route_of[h.id] = rid
    homes["route_id"] = homes.id.map(route_of)
    log.info("routes: %d distinct for %d homes with a route (%.1f%%)", len(routes), homes.route_id.notna().sum(),
             100 * homes.route_id.notna().mean())

    # route_blocks: seq 0 = the (partial) first block, seq 1.. = whole blocks
    # `driven`: the route stops at exit_lonlat, the point where it reaches the exit block, so the
    # exit block itself is not driven; the first block is driven only along the first leg.
    rb = pd.DataFrame([(rid, 0, r["first_block"], True, r["dir"] != "none") for rid, r in routes.items()] +
                      [(rid, i + 1, bid, False, i + 1 < len(r["blocks"]))
                       for rid, r in routes.items() for i, bid in enumerate(r["blocks"])],
                      columns=["route_id", "seq", "block_id", "partial", "driven"])
    rt = pd.DataFrame([{k: v for k, v in r.items() if k != "blocks"} for r in routes.values()])
    con.register("rb_df", rb)
    con.register("rt_df", rt)
    con.register("homes_df", homes)
    con.execute(f"""
    CREATE TABLE route_blocks AS SELECT * FROM rb_df;
    CREATE TABLE bl AS SELECT * FROM '{SILVER / "blocks.parquet"}';
    -- first leg geometry (feet): from the snap point to the block end in the travel direction
    CREATE TABLE legs AS
    SELECT rt.route_id, rt.dir,
           CASE rt.dir
             WHEN 'fwd' THEN ST_LineSubstring(g.g, rt.t, 1.0)
             WHEN 'bwd' THEN ST_Reverse(ST_LineSubstring(g.g, 0.0, rt.t))
             ELSE ST_MakeLine(ST_LineInterpolatePoint(g.g, rt.t), ST_LineInterpolatePoint(g.g, rt.t)) END AS g,
           ST_LineInterpolatePoint(g.g, rt.t) AS start_pt
    FROM rt_df rt JOIN (SELECT block_id, {tr('geometry')} AS g FROM bl) g ON g.block_id = rt.first_block;
    CREATE TABLE exits AS
    WITH e AS (
      SELECT rt.route_id, rt.exit_block, rt.entry_node, rt.dir, bl.name, bl.highway, bl.is_frontage, bl.geometry,
             -- the named street the route arrives from (for ramp names)
             (SELECT b2.name FROM route_blocks r2 JOIN bl b2 ON b2.block_id = r2.block_id
              WHERE r2.route_id = rt.route_id AND b2.name <> '' AND b2.block_id <> rt.exit_block
              ORDER BY r2.seq DESC LIMIT 1) AS from_street
      FROM rt_df rt JOIN bl ON bl.block_id = rt.exit_block
    )
    SELECT e.*, coalesce(c.geometry::GEOMETRY,
                         ST_Transform(l.start_pt, '{CRS_FT}', 'EPSG:4326', always_xy := true)) AS entry_geom,
           regexp_replace(list_aggregate(list_filter(string_split(e.highway, ';'), lambda x: x <> 'Hardy Toll Road'), 'string_agg', ' / '), '^$', '') AS hw
    FROM e LEFT JOIN '{BRONZE / "overture_connectors.parquet"}' c ON c.id = e.entry_node
    LEFT JOIN legs l ON l.route_id = e.route_id;
    """)
    ex = con.execute("""
      SELECT route_id, exit_block, hw AS highway,
             CASE WHEN is_frontage THEN name || ' (' || hw || ' feeder)'
                  ELSE hw || ' on-ramp' || coalesce(' from ' || from_street, '') END AS exit_name,
             ST_X(entry_geom) AS lon, ST_Y(entry_geom) AS lat
      FROM exits""").df()
    # length = first leg + whole blocks after it, up to (not including) the exit block
    rlen = con.execute("""
      SELECT l.route_id, ST_Length(l.g) AS first_leg_ft,
             ST_Length(l.g) + coalesce((SELECT sum(b.length_ft) FROM route_blocks r JOIN bl b USING (block_id)
                                       WHERE r.route_id = l.route_id AND NOT r.partial AND r.driven), 0) AS length_ft,
             ST_AsGeoJSON(ST_Transform(l.g, '{crs}', 'EPSG:4326', always_xy := true)) AS first_leg_geojson
      FROM legs l""".format(crs=CRS_FT)).df()

    # ---- hazard counts ALONG the route (first leg geometry + whole blocks after it)
    con.execute(f"""
    CREATE TABLE t AS SELECT tree_id, height_m * 3.280839895 AS h_ft, {tr('geometry')} AS g FROM '{SILVER / "trees.parquet"}';
    CREATE TABLE p AS SELECT pole_id, {tr('geometry')} AS g FROM '{SILVER / "poles.parquet"}';
    CREATE TABLE fx AS SELECT zone, {tr('geometry')} AS g FROM '{SILVER / "flood_exclusive.parquet"}';
    CREATE TABLE rest AS SELECT route_id, block_id FROM route_blocks WHERE NOT partial AND driven;
    CREATE TABLE r_trees AS
      SELECT route_id, count(DISTINCT tree_id) AS trees FROM (
        SELECT r.route_id, k.tree_id FROM rest r JOIN '{SILVER / "block_trees.parquet"}' k USING (block_id)
        UNION
        SELECT l.route_id, t.tree_id FROM legs l JOIN t ON ST_DWithin(l.g, t.g, 100.0) WHERE ST_Distance(l.g, t.g) <= t.h_ft
      ) GROUP BY 1;
    CREATE TABLE r_poles AS
      SELECT route_id, count(DISTINCT pole_id) AS poles FROM (
        SELECT r.route_id, k.pole_id FROM rest r JOIN '{SILVER / "block_poles.parquet"}' k USING (block_id)
        UNION
        SELECT l.route_id, p.pole_id FROM legs l JOIN p ON ST_DWithin(l.g, p.g, {POLE_REACH_FT})
      ) GROUP BY 1;
    CREATE TABLE r_flood AS
      SELECT route_id, zone, sum(feet) AS feet FROM (
        SELECT r.route_id, f.zone, f.feet FROM rest r JOIN '{SILVER / "block_flood_zone.parquet"}' f USING (block_id)
        UNION ALL
        SELECT l.route_id, fx.zone, ST_Length(ST_Intersection(l.g, fx.g)) FROM legs l JOIN fx ON ST_Intersects(l.g, fx.g)
      ) GROUP BY 1, 2;
    """)
    trees = dict(con.execute("SELECT * FROM r_trees").fetchall())
    poles = dict(con.execute("SELECT * FROM r_poles").fetchall())
    ff: dict = {}
    for rid_, z, feet in con.execute("SELECT * FROM r_flood").fetchall():
        ff.setdefault(rid_, {})[z] = feet
    rt = rt.merge(ex, on=["route_id", "exit_block"]).merge(rlen, on="route_id")
    rt["trees"] = rt.route_id.map(trees).fillna(0).astype(int)
    rt["poles"] = rt.route_id.map(poles).fillna(0).astype(int)
    rt["flood_ft"] = rt.route_id.map(lambda r: json.dumps(ff.get(r, {})))
    over = sum(sum(ff.get(r.route_id, {}).values()) > r.length_ft + 1e-6 for r in rt.itertuples())
    log.info("  route flood check: routes with zone feet > length: %d", over)

    # ---- nearest gas / grocery (straight line, SQL)
    con.execute(f"""
    CREATE TABLE places AS
    SELECT id AS place_id, name, coalesce(address, '') AS address,
           CASE WHEN category IN {GAS} OR basic_category IN ('gas_station','fueling_station') THEN 'gas'
                ELSE 'grocery' END AS kind,
           category, geometry, {tr('geometry')} AS g
    FROM '{BRONZE / "overture_places.parquet"}'
    WHERE coalesce(confidence, 0) >= {PLACE_MIN_CONF}
      AND coalesce(operating_status, 'open') NOT IN ('closed', 'permanently_closed', 'temporarily_closed')
      AND name IS NOT NULL
      AND (category IN {GAS} OR basic_category IN ('gas_station','fueling_station')
           OR ((category IN {GROCERY_EXTRA + ('__',)} OR category LIKE '%grocery_store')
               AND NOT regexp_matches(name, '{GROCERY_NAME_EXCLUDE}')));
    CREATE TABLE hg AS SELECT id, ST_Transform(ST_Point(lon, lat), 'EPSG:4326', '{CRS_FT}', always_xy := true) AS g FROM homes_df;
    CREATE TABLE nearest AS
    SELECT hg.id, p.kind, arg_min(p.place_id, ST_Distance(hg.g, p.g)) AS place_id, min(ST_Distance(hg.g, p.g)) AS dist_ft
    FROM hg, places p GROUP BY ALL;
    """)
    nearest = con.execute("""SELECT n.id, n.kind, n.dist_ft, p.name, ST_X(p.geometry) lon, ST_Y(p.geometry) lat
                             FROM nearest n JOIN places p USING (place_id)""").df()
    near = {}
    for r in nearest.itertuples():
        near.setdefault(r.id, {})[r.kind] = {"name": r.name, "lon": round(r.lon, 6), "lat": round(r.lat, 6),
                                             "dist_ft": round(r.dist_ft)}
    homes["nearest"] = homes.id.map(lambda i: json.dumps(near.get(i, {})))

    homes.to_parquet(SILVER / "homes.parquet")
    rt.to_parquet(SILVER / "routes.parquet")
    rb.to_parquet(SILVER / "route_blocks.parquet")
    con.execute(f"COPY (SELECT place_id, name, address, kind, category, geometry FROM places) TO '{SILVER / 'places.parquet'}' (FORMAT parquet)")
    log.info("places: %s", con.execute("SELECT kind, count(*) FROM places GROUP BY 1").fetchall())
