"""Silver step 5: homes, neighbourhood assignment, the next-hop routing graph, places.

- Homes = Overture addresses inside the City of Houston (union of the super neighbourhoods; pilot:
  the pilot civic club), one per (number, street, postcode).
- Area = the smallest civic club or super neighbourhood polygon that contains the home (SQL).
- Each home snaps to a drivable, non-freeway block (SQL): its own street within SNAP_NAME_FT,
  else the nearest block within SNAP_MAX_FT.
- ONE multi-source reverse Dijkstra from every freeway entry (silver_blocks is_target) over the
  directed block graph (one-way streets respected; cost = travel time at default speeds) gives
  every node its distance and next hop. A home drives from its snapped point toward whichever
  end of its block is faster, then follows next hops to the first entry block. Hazards never
  change routes; nothing is ever closed.
- Places: gas stations and full-size supermarkets (nearest ones are computed in the browser).

Outputs (data/silver/<extent>/): homes.parquet, nodes.parquet (dist, next hop, driven length and
exit per node), block_route.parquet (homes routed through each block), exits.parquet, places.parquet
"""
from __future__ import annotations

import heapq

import pandas as pd
from pathlib import Path

from .common import BRONZE, CRS_FT, EXTENT, SILVER, connect, extent_sql, log

SPEED_MPH = {  # default speeds (no usable speed_limits in Overture here)
    "motorway": 60, "trunk": 50, "primary": 40, "secondary": 35, "tertiary": 30,
    "residential": 25, "unclassified": 25, "living_street": 15, "service": 15, "unknown": 20,
}
LINK_MPH = 35
FRONTAGE_MPH = 40
SNAP_MAX_FT = 600.0
SNAP_NAME_FT = 197.0  # ~60 m: prefer the address street within this distance
GAS = ("gas_station", "truck_gas_station", "fueling_station")
PLACE_MIN_CONF = 0.6
GROCERY_MIN_CONF = 0.5
PLACE_DEDUP_FT = 650.0  # ~200 m: one supermarket per brand per spot (Overture lists some twice)
GAS_DEDUP_FT = 131.0    # 40 m: one gas station per spot, any name (Overture lists the store and the brand)
N_GAS, N_GROCERY = 3, 2
CONFIG = Path(__file__).resolve().parent / "config"
GROCERY_BRANDS_CSV = CONFIG / "grocery_brands.csv"
GAS_BRANDS_CSV = CONFIG / "gas_brands.csv"
GAS_EXCLUDE_CSV = CONFIG / "gas_exclude.csv"
GROCERY_EXCLUDE_CSV = CONFIG / "grocery_exclude.csv"  # D191
PLACES_EXCLUDE_CSV = CONFIG / "places_exclude.csv"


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



def places_sql(con) -> None:
    """Create table `places` (gas + full-size supermarkets) from the bronze Overture places."""
    tr = lambda col: f"ST_Transform({col}, 'EPSG:4326', '{CRS_FT}', always_xy := true)"  # noqa: E731
    # ---- places (SQL). gas: Overture gas categories minus non-stations (config/gas_exclude.csv, name
    # regex), name = brand label from config/gas_brands.csv (name first, then Overture brand), one per
    # 40 m spot (branded first, then confidence). grocery: FULL-SIZE supermarkets only, by brand or
    # name pattern from config/grocery_brands.csv; same label within PLACE_DEDUP_FT or at the same
    # address collapse to one. config/places_exclude.csv drops listed place_ids (wrong locations).
    con.execute(f"""
    CREATE TABLE brands AS SELECT * FROM read_csv('{GROCERY_BRANDS_CSV}', header = true, quote = '"',
        columns = {{'pattern': 'VARCHAR', 'label': 'VARCHAR'}});
    CREATE TABLE gbrands AS SELECT row_number() OVER () AS ord, * FROM read_csv('{GAS_BRANDS_CSV}', header = true,
        quote = '"', columns = {{'pattern': 'VARCHAR', 'label': 'VARCHAR'}});
    CREATE TABLE grexcl AS SELECT * FROM read_csv('{GROCERY_EXCLUDE_CSV}', header = true, quote = '"',
        columns = {{'pattern': 'VARCHAR', 'reason': 'VARCHAR'}});
    CREATE TABLE gexcl AS SELECT * FROM read_csv('{GAS_EXCLUDE_CSV}', header = true, quote = '"',
        columns = {{'pattern': 'VARCHAR', 'reason': 'VARCHAR', 'scope': 'VARCHAR'}});
    CREATE TABLE pexcl AS SELECT * FROM read_csv('{PLACES_EXCLUDE_CSV}', header = true, quote = '"',
        columns = {{'place_id': 'VARCHAR', 'reason': 'VARCHAR'}});
    -- address key for duplicates: lower case, no punctuation, street words abbreviated (D176, D181)
    CREATE OR REPLACE MACRO akey(x) AS trim(regexp_replace(
      regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(regexp_replace(
        regexp_replace(regexp_replace(lower(coalesce(x, '')), '[^a-z0-9 ]', ' ', 'g'),
        '\\broad\\b', 'rd', 'g'), '\\bstreet\\b', 'st', 'g'), '\\bdrive\\b', 'dr', 'g'),
        '\\bboulevard\\b', 'blvd', 'g'), '\\bavenue\\b', 'ave', 'g'), '\\b(freeway|fwy)\\b', 'fwy', 'g'),
        '\\blane\\b', 'ln', 'g'), '\\bparkway\\b', 'pkwy', 'g'),
      '\\s+', ' ', 'g'));
    CREATE TABLE p0 AS
    SELECT p.*, {tr('geometry')} AS g,
           CASE WHEN category IN {GAS} OR basic_category IN ('gas_station','fueling_station') THEN 'gas' END AS gas_kind,
           (SELECT min(b.label) FROM brands b
             WHERE regexp_matches(lower(coalesce(p.brand, '')), b.pattern)
                OR regexp_matches(lower(coalesce(p.name, '')), b.pattern)) AS grocery_label,
           coalesce((SELECT arg_min(b.label, b.ord) FROM gbrands b WHERE regexp_matches(lower(p.name), b.pattern)),
                    (SELECT arg_min(b.label, b.ord) FROM gbrands b
                      WHERE regexp_matches(lower(coalesce(p.brand, '')), b.pattern))) AS gas_label,
           -- scope 'all': any name; 'unbranded': only places without a gas brand label (D190)
           (SELECT min(x.reason) FROM gexcl x WHERE x.scope = 'all' AND regexp_matches(lower(p.name), x.pattern)) AS gas_excl_all,
           (SELECT min(x.reason) FROM gexcl x WHERE x.scope = 'unbranded' AND regexp_matches(lower(p.name), x.pattern)) AS gas_excl_unb,
           (SELECT min(x.reason) FROM grexcl x WHERE regexp_matches(lower(p.name), x.pattern)) AS grocery_excluded
    FROM '{BRONZE / "overture_places.parquet"}' p
    WHERE coalesce(operating_status, 'open') NOT IN ('closed', 'permanently_closed', 'temporarily_closed')
      AND name IS NOT NULL AND id NOT IN (SELECT place_id FROM pexcl);
    ALTER TABLE p0 ADD COLUMN gas_excluded VARCHAR;
    UPDATE p0 SET gas_excluded = coalesce(gas_excl_all, CASE WHEN gas_label IS NULL THEN gas_excl_unb END);
    CREATE TABLE gas0 AS
    SELECT id AS place_id, coalesce(gas_label, name) AS name, coalesce(address, '') AS address, 'gas' AS kind,
           coalesce(gas_label, brand, '') AS brand, category, confidence, geometry, g,
           (gas_label IS NOT NULL)::INT AS known,
           akey(address) AS akey
    FROM p0 WHERE gas_kind = 'gas' AND coalesce(confidence, 0) >= {PLACE_MIN_CONF} AND gas_excluded IS NULL;
    CREATE TABLE groc0 AS
    SELECT id AS place_id, grocery_label AS name, coalesce(address, '') AS address, 'grocery' AS kind,
           grocery_label AS brand, category, confidence, geometry, g, 1 AS known, akey(address) AS akey
    FROM p0 WHERE grocery_label IS NOT NULL AND gas_kind IS NULL AND coalesce(confidence, 0) >= {GROCERY_MIN_CONF}
      AND grocery_excluded IS NULL;
    CREATE TABLE places AS
    SELECT place_id, name, address, kind, brand, category, confidence, geometry, g FROM gas0 a
    WHERE NOT EXISTS (SELECT 1 FROM gas0 b WHERE (ST_DWithin(a.g, b.g, {GAS_DEDUP_FT})
                                                  OR (a.akey <> '' AND a.akey = b.akey AND lower(a.brand) = lower(b.brand)))
                      AND b.place_id <> a.place_id
                      AND (b.known, b.confidence, a.place_id) > (a.known, a.confidence, b.place_id))
    UNION ALL
    SELECT place_id, name, address, kind, brand, category, confidence, geometry, g FROM groc0 a
    WHERE NOT EXISTS (SELECT 1 FROM groc0 b WHERE b.brand = a.brand AND b.place_id <> a.place_id
                      AND (ST_DWithin(a.g, b.g, {PLACE_DEDUP_FT})
                           OR (a.akey <> '' AND b.akey = a.akey))
                      AND (b.confidence > a.confidence OR (b.confidence = a.confidence AND b.place_id < a.place_id)));
    """)
    for reason, n in con.execute("""SELECT gas_excluded, count(*) FROM p0 WHERE gas_kind = 'gas'
                                     AND coalesce(confidence, 0) >= ? AND gas_excluded IS NOT NULL
                                     GROUP BY 1 ORDER BY 1""", [PLACE_MIN_CONF]).fetchall():
        log.info("  gas dropped (%s): %d", reason, n)
    for reason, n in con.execute("""SELECT grocery_excluded, count(*) FROM p0 WHERE grocery_label IS NOT NULL AND gas_kind IS NULL
                                     AND coalesce(confidence, 0) >= ? AND grocery_excluded IS NOT NULL
                                     GROUP BY 1 ORDER BY 1""", [GROCERY_MIN_CONF]).fetchall():
        log.info("  supermarket dropped (%s): %d", reason, n)
    log.info("  gas merged within %.0f ft: %d -> %d; places_exclude.csv rows: %d", GAS_DEDUP_FT,
             con.execute("SELECT count(*) FROM gas0").fetchone()[0],
             con.execute("SELECT count(*) FROM places WHERE kind = 'gas'").fetchone()[0],
             con.execute("SELECT count(*) FROM pexcl").fetchone()[0])
    min_gap = con.execute(f"""SELECT min(ST_Distance(a.g, b.g)) FROM places a JOIN places b
                              ON a.kind = 'gas' AND b.kind = 'gas' AND a.place_id < b.place_id
                              AND ST_DWithin(a.g, b.g, 1000)""").fetchone()[0]
    log.info("  closest two gas stations after merge: %.0f ft", min_gap)


def _exit_name(name: str, highway: str | None, is_frontage: bool) -> str:
    hw = " / ".join((highway or "").split(";"))
    if is_frontage:
        return f"{name} ({hw} feeder)" if name else f"{hw} feeder"
    return f"{hw} on-ramp"


def run(area: str) -> None:
    import numpy as np
    con = connect()
    area_sql(con)
    extent_sql(con)
    tr = lambda col: f"ST_Transform({col}, 'EPSG:4326', '{CRS_FT}', always_xy := true)"  # noqa: E731
    if EXTENT == "pilot":
        pilot = con.execute("SELECT area_id, name FROM areas WHERE kind='civic_club' AND lower(name) LIKE ?",
                            [f"%{area.lower()}%"]).fetchall()
        if not pilot:
            raise SystemExit(f"No civic club matching {area!r}")
        log.info("pilot civic club(s): %s", pilot)
        ids = ",".join(f"'{a}'" for a, _ in pilot)
        con.execute(f"CREATE TABLE home_ext AS SELECT ST_Union_Agg(geometry) AS g FROM areas WHERE area_id IN ({ids})")
    else:
        # one row per super neighbourhood: a spatial join on the parts is fast; ST_Intersects against
        # the single unioned city polygon ran out of memory at 1.7 M addresses
        con.execute("CREATE TABLE home_ext AS SELECT geometry AS g FROM areas WHERE kind = 'super_neighborhood'")
    con.execute("SET preserve_insertion_order = false")

    # ---- homes: addresses in the extent, one per (number, street, postcode); area = smallest polygon
    con.execute(f"""
    CREATE TABLE a0 AS
    SELECT id, number, street, postcode, unit, geometry::GEOMETRY AS geometry
    FROM '{BRONZE / "overture_addresses.parquet"}' WHERE number IS NOT NULL AND street IS NOT NULL;
    CREATE TABLE a_in AS SELECT DISTINCT a0.id FROM a0 JOIN home_ext ON ST_Intersects(a0.geometry, home_ext.g);
    CREATE TABLE homes0 AS
    SELECT a.* FROM a0 a SEMI JOIN a_in USING (id)
    QUALIFY row_number() OVER (PARTITION BY a.number, upper(a.street), coalesce(a.postcode, '')
                               ORDER BY a.unit NULLS FIRST, a.id) = 1;
    CREATE TABLE ha AS
    SELECT h.id, arg_min(ar.area_id, ar.area) AS area_id
    FROM homes0 h JOIN areas ar ON ST_Intersects(h.geometry, ar.geometry) GROUP BY h.id;
    CREATE TABLE homes1 AS
    SELECT h.id, h.number, h.street, coalesce(h.postcode, '') AS postcode, h.geometry, ha.area_id
    FROM homes0 h LEFT JOIN ha USING (id);
    """)
    # ---- graph + one multi-source reverse Dijkstra from all freeway entries
    blocks = pd.read_parquet(SILVER / "blocks.parquet",
                             columns=["block_id", "from_node", "to_node", "name", "road_class", "subclass",
                                      "fwd_ok", "bwd_ok", "length_ft", "is_frontage", "is_target", "highway"])
    mph = blocks.road_class.map(SPEED_MPH).fillna(20.0)
    mph = np.where(blocks.subclass == "link", LINK_MPH, mph)
    mph = np.where(blocks.is_frontage, FRONTAGE_MPH, mph)
    blocks["cost"] = blocks.length_ft / (mph * 5280 / 3600)  # seconds
    radj: dict[str, list] = {}   # reverse adjacency: node b -> [(a, block_id, cost)] for edges a->b
    dist: dict[str, float] = {}
    nxt: dict[str, tuple] = {}   # node -> (block_id, next_node or None if the block is the entry)
    for bid, fn, tn, fwd, bwd, tgt, cost in zip(blocks.block_id, blocks.from_node, blocks.to_node, blocks.fwd_ok,
                                                blocks.bwd_ok, blocks.is_target, blocks.cost):
        dirs = ([(fn, tn)] if fwd else []) + ([(tn, fn)] if bwd else [])
        for a, b in dirs:
            if tgt:
                if cost < dist.get(a, float("inf")):
                    dist[a] = cost
                    nxt[a] = (bid, None)
            else:
                radj.setdefault(b, []).append((a, bid, cost))
    heap = [(d, n) for n, d in dist.items()]
    heapq.heapify(heap)
    done: dict[str, int] = {}   # node -> pop order (distance order)
    while heap:
        d, n = heapq.heappop(heap)
        if n in done:
            continue
        done[n] = len(done)
        for a, bid, c in radj.get(n, []):
            nd = d + c
            if nd < dist.get(a, float("inf")):
                dist[a] = nd
                nxt[a] = (bid, n)
                heapq.heappush(heap, (nd, a))
    all_nodes = set(blocks.from_node) | set(blocks.to_node)
    log.info("graph: %d blocks, %d entry blocks, %d of %d nodes can reach a freeway entry", len(blocks),
             int(blocks.is_target.sum()), len(dist), len(all_nodes))

    # blocks a home can start on and still reach an entry (D174): the block is an entry, or one of
    # its allowed directions leads to a node that reaches one
    routable = blocks.is_target | (blocks.fwd_ok & blocks.to_node.isin(dist.keys())) \
        | (blocks.bwd_ok & blocks.from_node.isin(dist.keys()))
    con.register("routable_df", pd.DataFrame({"block_id": blocks.block_id[routable]}))
    log.info("  blocks a route can start on: %d of %d", int(routable.sum()), len(blocks))

    # ---- snap: own street within SNAP_NAME_FT, else the nearest non-freeway block within SNAP_MAX_FT.
    # Two passes (200 ft, then 600 ft for homes with nothing closer) keep the candidate join small;
    # the result is the same as one 600 ft pass.
    con.execute(f"""
    CREATE TABLE sb AS SELECT block_id, upper(trim(name)) AS uname, {tr('geometry')} AS g FROM '{SILVER / "blocks.parquet"}'
      WHERE road_class NOT IN ('motorway', 'trunk') AND block_id IN (SELECT block_id FROM routable_df);
    CREATE TABLE hp AS SELECT id, upper(trim(street)) AS ustreet, {tr('geometry')} AS g FROM homes1;
    CREATE TABLE cand AS
    SELECT hp.id, sb.block_id, ST_Distance(hp.g, sb.g) AS d, (sb.uname = hp.ustreet) AS same_street, hp.g AS hg, sb.g AS bg
    FROM hp JOIN sb ON ST_DWithin(hp.g, sb.g, 200.0);
    INSERT INTO cand
    SELECT hp.id, sb.block_id, ST_Distance(hp.g, sb.g), (sb.uname = hp.ustreet), hp.g, sb.g
    FROM (SELECT * FROM hp WHERE id NOT IN (SELECT id FROM cand)) hp JOIN sb ON ST_DWithin(hp.g, sb.g, {SNAP_MAX_FT});
    CREATE TABLE snap AS
    SELECT id, block_id, d AS snap_ft, ST_LineLocatePoint(bg, hg) AS t, same_street FROM cand
    QUALIFY row_number() OVER (PARTITION BY id ORDER BY (same_street AND d <= {SNAP_NAME_FT}) DESC, d, block_id) = 1;
    """)
    homes = con.execute("""SELECT h.id, h.number, h.street, h.postcode, h.area_id,
                                  ST_X(h.geometry) AS lon, ST_Y(h.geometry) AS lat, s.block_id, s.t, s.snap_ft, s.same_street
                           FROM homes1 h LEFT JOIN snap s USING (id) ORDER BY h.id""").df()
    log.info("homes: %d (snapped %d; %.1f%% snapped to a block of a different street; no area: %d)", len(homes),
             homes.block_id.notna().sum(), 100 * (1 - homes.same_street.fillna(False).astype(bool).mean()),
             homes.area_id.isna().sum())

    # driven length to the entry and exit block per node, in distance order (next node first)
    blen = dict(zip(blocks.block_id, blocks.length_ft))
    order = sorted(done, key=done.get)
    len_to, exit_of, hops = {}, {}, {}
    for n in order:
        bid, n2 = nxt[n]
        if n2 is None:
            len_to[n], exit_of[n], hops[n] = 0.0, bid, 0
        else:
            len_to[n], exit_of[n], hops[n] = blen[bid] + len_to[n2], exit_of[n2], hops[n2] + 1

    # ---- each home: start direction (faster total, one-way respected), first leg, route length
    B = blocks.set_index("block_id")
    dirs, starts, legs, rlen, exits, nhops = [], [], [], [], [], []
    for bid, t in zip(homes.block_id, homes.t):
        if not isinstance(bid, str):
            dirs.append(None); starts.append(None); legs.append(None); rlen.append(None); exits.append(None); nhops.append(None)
            continue
        b = B.loc[bid]
        if b.is_target:  # the home is already on a feeder / ramp
            dirs.append(0); starts.append(None); legs.append(0.0); rlen.append(0.0); exits.append(bid); nhops.append(0)
            continue
        opts = []
        if b.fwd_ok and b.to_node in dist:
            opts.append(((1 - t) * b.cost + dist[b.to_node], 1, b.to_node, (1 - t) * b.length_ft))
        if b.bwd_ok and b.from_node in dist:
            opts.append((t * b.cost + dist[b.from_node], -1, b.from_node, t * b.length_ft))
        if not opts:
            dirs.append(None); starts.append(None); legs.append(None); rlen.append(None); exits.append(None); nhops.append(None)
            continue
        _, d_, start, leg = min(opts)
        dirs.append(d_); starts.append(start); legs.append(leg); rlen.append(leg + len_to[start])
        exits.append(exit_of[start]); nhops.append(hops[start])
    homes["t"] = homes.t.astype(float)
    homes["dir"] = pd.array(dirs, dtype="Int8")
    homes["start_node"] = starts
    homes["first_leg_ft"] = legs
    homes["route_ft"] = rlen
    homes["exit_block"] = exits
    homes["n_driven"] = pd.array(nhops, dtype="Int32")
    ok = homes.dir.notna()
    log.info("routes: %d of %d homes have a route (%.2f%%); on an entry already: %d", ok.sum(), len(homes),
             100 * ok.mean(), (homes.dir == 0).sum())

    # ---- homes routed through each block (driven blocks: first block when dir != 0, then next hops)
    cnt: dict[str, int] = {}
    through: dict[str, int] = {}
    for bid, d_, s_ in zip(homes.block_id, homes.dir, homes.start_node):
        if pd.notna(d_) and d_ != 0:
            through[bid] = through.get(bid, 0) + 1
            cnt[s_] = cnt.get(s_, 0) + 1
    for n in reversed(order):
        c = cnt.get(n)
        if not c:
            continue
        bid, n2 = nxt[n]
        if n2 is not None:
            through[bid] = through.get(bid, 0) + c
            cnt[n2] = cnt.get(n2, 0) + c
    br = pd.DataFrame({"block_id": list(through), "homes_out": list(through.values())}).sort_values("block_id")
    br.to_parquet(SILVER / "block_route.parquet", index=False)
    nodes = pd.DataFrame({"node": order, "dist_s": [dist[n] for n in order],
                          "next_block": [nxt[n][0] for n in order], "next_node": [nxt[n][1] for n in order],
                          "len_ft": [len_to[n] for n in order], "exit_block": [exit_of[n] for n in order],
                          "hops": [hops[n] for n in order]}).sort_values("node")
    nodes.to_parquet(SILVER / "nodes.parquet", index=False)

    # ---- exits: every entry block with its display name (ramps: "<hw> on-ramp", the client adds
    # " from <last named street on the route>"; feeders: "<name> (<hw> feeder)")
    ex = blocks[blocks.is_target][["block_id", "name", "highway", "is_frontage"]].copy()
    ex["exit_name"] = [_exit_name(n, h, f) for n, h, f in zip(ex.name, ex.highway, ex.is_frontage)]
    ex["kind"] = np.where(ex.is_frontage, "feeder", "ramp")
    ex.sort_values("block_id").to_parquet(SILVER / "exits.parquet", index=False)

    homes.to_parquet(SILVER / "homes.parquet", index=False)
    log.info("  homes through blocks: %d blocks driven by some route; max %d homes on one block",
             len(br), int(br.homes_out.max()) if len(br) else 0)

    write_places(con)


def write_places(con=None) -> None:
    """places.parquet only (gas + supermarkets); routes do not depend on it, so it can be rebuilt alone."""
    con = con or connect()
    places_sql(con)
    con.execute(f"COPY (SELECT place_id, name, address, kind, brand, category, geometry FROM places ORDER BY place_id) TO '{SILVER / 'places.parquet'}' (FORMAT parquet)")
    log.info("places: %s", con.execute("SELECT kind, count(*) FROM places GROUP BY 1").fetchall())
