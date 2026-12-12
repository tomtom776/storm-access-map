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

from .common import BRONZE, CRS_FT, SILVER, connect, log

SPEED_MPH = {  # default speeds (no usable speed_limits in Overture here)
    "motorway": 60, "trunk": 50, "primary": 40, "secondary": 35, "tertiary": 30,
    "residential": 25, "unclassified": 25, "living_street": 15, "service": 15, "unknown": 20,
}
LINK_MPH = 35
FRONTAGE_MPH = 40
SNAP_MAX_FT = 600.0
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
    """Create table `areas` (area_id, name, kind, area, geometry) from COH civic clubs + super neighbourhoods."""
    con.execute(f"""
    CREATE OR REPLACE TABLE areas AS
    SELECT 'cc-' || CivicID::BIGINT::VARCHAR AS area_id, CivicName AS name, 'civic_club' AS kind,
           ST_Area(ST_Transform(geometry, 'EPSG:4326', '{CRS_FT}', always_xy := true)) AS area, geometry::GEOMETRY AS geometry
    FROM '{BRONZE / "coh_civic_clubs.parquet"}' WHERE geometry IS NOT NULL
    UNION ALL
    SELECT 'sn-' || coalesce(POLYID::BIGINT::VARCHAR, OBJECTID::BIGINT::VARCHAR), SNBNAME, 'super_neighborhood',
           ST_Area(ST_Transform(geometry, 'EPSG:4326', '{CRS_FT}', always_xy := true)), geometry::GEOMETRY
    FROM '{BRONZE / "coh_super_neighborhoods.parquet"}' WHERE geometry IS NOT NULL
    """)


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
    CREATE TABLE sb AS SELECT block_id, {tr('geometry')} AS g FROM '{SILVER / "blocks.parquet"}'
      WHERE road_class NOT IN ('motorway', 'trunk');
    CREATE TABLE hp AS SELECT id, {tr('geometry')} AS g FROM homes1;
    CREATE TABLE snap AS
    SELECT hp.id, arg_min(sb.block_id, ST_Distance(hp.g, sb.g)) AS block_id,
           min(ST_Distance(hp.g, sb.g)) AS snap_ft,
           arg_min(ST_LineLocatePoint(sb.g, hp.g), ST_Distance(hp.g, sb.g)) AS t
    FROM hp JOIN sb ON ST_DWithin(hp.g, sb.g, {SNAP_MAX_FT})
    GROUP BY hp.id;
    """)
    homes = con.execute("""SELECT h.id, h.number, h.street, h.postcode, h.area_id,
                                  ST_X(h.geometry) AS lon, ST_Y(h.geometry) AS lat, s.block_id, s.t, s.snap_ft
                           FROM homes1 h LEFT JOIN snap s USING (id) ORDER BY h.id""").df()
    log.info("homes: %d (snapped %d)", len(homes), homes.block_id.notna().sum())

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

    routes, route_of = {}, {}
    for h in homes.itertuples():
        if not isinstance(h.block_id, str):
            continue
        b = B.loc[h.block_id]
        if b.is_target:
            seq = [(h.block_id, None)]
        else:
            opts = []
            if b.fwd_ok and b.to_node in dist:
                opts.append(((1 - h.t) * b.cost + dist[b.to_node], b.to_node))
            if b.bwd_ok and b.from_node in dist:
                opts.append((h.t * b.cost + dist[b.from_node], b.from_node))
            if not opts:
                continue
            _, start = min(opts)
            rest, _ = chain(start)
            seq = [(h.block_id, None)] + rest
        key = tuple(bid for bid, _ in seq)
        rid = "r" + hashlib.sha1("|".join(key).encode()).hexdigest()[:10]
        if rid not in routes:
            tb, entry = seq[-1]
            routes[rid] = {"route_id": rid, "blocks": list(key), "exit_block": tb, "entry_node": entry}
        route_of[h.id] = rid
    homes["route_id"] = homes.id.map(route_of)
    log.info("routes: %d distinct for %d homes with a route (%.1f%%)", len(routes), homes.route_id.notna().sum(),
             100 * homes.route_id.notna().mean())

    # ---- exits (the target block that ends each route) and route geometry/length, in SQL
    rb = pd.DataFrame([(rid, i, bid) for rid, r in routes.items() for i, bid in enumerate(r["blocks"])],
                      columns=["route_id", "seq", "block_id"])
    rt = pd.DataFrame([{k: v for k, v in r.items() if k != "blocks"} for r in routes.values()])
    con.register("rb_df", rb)
    con.register("rt_df", rt)
    con.register("homes_df", homes)
    con.execute(f"""
    CREATE TABLE route_blocks AS SELECT * FROM rb_df;
    CREATE TABLE bl AS SELECT * FROM '{SILVER / "blocks.parquet"}';
    CREATE TABLE exits AS
    WITH e AS (
      SELECT rt.route_id, rt.exit_block, rt.entry_node, bl.name, bl.highway, bl.is_frontage, bl.geometry,
             -- the named street the route arrives from (for ramp names)
             (SELECT b2.name FROM route_blocks r2 JOIN bl b2 ON b2.block_id = r2.block_id
              WHERE r2.route_id = rt.route_id AND b2.name <> '' AND b2.block_id <> rt.exit_block
              ORDER BY r2.seq DESC LIMIT 1) AS from_street
      FROM rt_df rt JOIN bl ON bl.block_id = rt.exit_block
    )
    SELECT e.*, c.geometry AS entry_geom,
           regexp_replace(list_aggregate(list_filter(string_split(e.highway, ';'), lambda x: x <> 'Hardy Toll Road'), 'string_agg', ' / '), '^$', '') AS hw
    FROM e LEFT JOIN '{BRONZE / "overture_connectors.parquet"}' c ON c.id = e.entry_node;
    """)
    ex = con.execute("""
      SELECT route_id, exit_block, hw AS highway,
             CASE WHEN is_frontage THEN name || ' (' || hw || ' feeder)'
                  ELSE hw || ' on-ramp' || coalesce(' from ' || from_street, '') END AS exit_name,
             coalesce(ST_X(entry_geom), ST_X(ST_StartPoint(geometry))) AS lon,
             coalesce(ST_Y(entry_geom), ST_Y(ST_StartPoint(geometry))) AS lat
      FROM exits""").df()
    rlen = con.execute("""SELECT r.route_id, sum(b.length_ft) AS length_ft FROM route_blocks r
                          JOIN bl b USING (block_id) GROUP BY 1""").df()
    rt = rt.merge(ex, on=["route_id", "exit_block"]).merge(rlen, on="route_id")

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
