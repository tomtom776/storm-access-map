"""Self-check: row counts, score ranges, homes/routes, route-end sanity, road hierarchy by street."""
from __future__ import annotations

import json

from .common import BRONZE, CRS_FT, ROOT, SILVER, WEB_DATA, WEB_PRIVATE, connect


def _p(title, rows, header=None):
    print(f"\n## {title}")
    if header:
        print("  " + " | ".join(header))
    for r in rows:
        print("  " + " | ".join("" if v is None else (f"{v:.3f}" if isinstance(v, float) else str(v)) for v in r))


def run(area: str) -> None:
    con = connect()
    print("\n================ SELF-CHECK ================")
    rows = []
    for d in (BRONZE, SILVER):
        for f in sorted(d.glob("*.parquet")):
            rows.append((str(f.relative_to(ROOT)), con.execute(f"SELECT count(*) FROM '{f}'").fetchone()[0],
                         f"{f.stat().st_size / 1e6:.2f} MB"))
    _p("Row counts (bronze, silver)", rows, ["file", "rows", "size"])

    rows = []
    for f in sorted(list(WEB_DATA.glob("*")) + list(WEB_PRIVATE.glob("*"))):
        n = ""
        if f.suffix in (".geojson",):
            n = len(json.loads(f.read_text())["features"])
        elif f.name == "routes.json":
            n = len(json.loads(f.read_text())["routes"])
        elif f.name == "addresses.json":
            n = len(json.loads(f.read_text())["addresses"])
        rows.append((str(f.relative_to(ROOT)), n, f"{f.stat().st_size / 1e6:.2f} MB",
                     "OK" if f.stat().st_size < 100 * 2**20 else "TOO BIG"))
    _p("Gold files", rows, ["file", "features/rows", "size", "<100MB"])

    s = SILVER / "blocks_scored.parquet"
    rows = [(f,) + con.execute(f"SELECT min({f}), median({f}), max({f}), avg(({f} > 0)::INT) FROM '{s}'").fetchone()
            for f in ("tree_exp", "flood_exp", "pole_exp", "tree_pct", "flood_pct", "pole_pct", "total_pct")]
    _p("Score ranges over the scoring extent", rows, ["factor", "min", "median", "max", "share>0"])
    _p("Levels", con.execute(f"SELECT total_level, count(*), round(100*count(*)/sum(count(*)) over (),1) FROM '{s}' GROUP BY 1 ORDER BY 1").fetchall(),
       ["level", "blocks", "%"])
    _p("Road hierarchy (crit_rank)", con.execute(f"SELECT crit_rank, crit_label, count(*), round(sum(length_ft)/5280,1) FROM '{s}' GROUP BY ALL ORDER BY 1").fetchall(),
       ["rank", "label", "blocks", "miles"])

    h = SILVER / "homes.parquet"
    homes, with_route, routes = con.execute(
        f"SELECT count(*), count(route_id), count(DISTINCT route_id) FROM '{h}'").fetchone()
    print(f"\n## Homes and routes\n  homes: {homes}\n  homes with a route: {with_route} ({100 * with_route / max(homes, 1):.1f}%)"
          f"\n  distinct routes: {routes}")
    _p("Homes by assigned area", con.execute(f"SELECT area_id, count(*) FROM '{h}' GROUP BY 1 ORDER BY 2 DESC").fetchall())
    bad = con.execute(f"""
      SELECT count(*) FROM '{SILVER / "routes.parquet"}' r
      JOIN (SELECT route_id, arg_max(block_id, seq) AS last FROM '{SILVER / "route_blocks.parquet"}' GROUP BY 1) l USING (route_id)
      JOIN '{SILVER / "blocks.parquet"}' b ON b.block_id = l.last
      WHERE NOT (b.is_target AND b.crit_rank = 5)""").fetchone()[0]
    print(f"\n## Route-end sanity\n  routes whose last block is NOT a freeway-access target block: {bad}"
          f"  -> {'PASS' if bad == 0 else 'FAIL'}")
    _p("Route exits used (by highway)", con.execute(f"""
      SELECT highway, count(*) AS routes FROM '{SILVER / "routes.parquet"}' GROUP BY 1 ORDER BY 2 DESC""").fetchall())
    rj = json.loads((WEB_DATA / "routes.json").read_text())["routes"]
    import statistics as st
    for k in ("trees", "poles"):
        v = [r["counts"][k] for r in rj.values()]
        print(f"  route {k}: min {min(v)} median {st.median(v)} max {max(v)}")
    fw = {}
    for r in rj.values():
        fw[r["counts"]["flood_worst"]] = fw.get(r["counts"]["flood_worst"], 0) + 1
    print(f"  route flood_worst: {fw}")
    lens = [r["length_ft"] for r in rj.values()]
    print(f"  route length ft: min {min(lens)} median {st.median(lens)} max {max(lens)}")

    # ---- round-1 review checks
    print("\n## Round-1 checks")
    bfz = SILVER / "block_flood_zone.parquet"
    n_over = con.execute(f"""SELECT count(*) FROM (SELECT block_id, sum(feet) f FROM '{bfz}' GROUP BY 1) z
                             JOIN '{s}' b USING (block_id) WHERE z.f > b.length_ft + 1e-6""").fetchone()[0]
    r_over = sum(sum(r["counts"]["flood_ft"].values()) > r["length_ft"] + 1 for r in rj.values())
    print(f"  [1] blocks with zone feet > length: {n_over}; routes with flood feet > length (+1 ft rounding): {r_over}")
    for fn in ("areas.geojson", "all_areas.geojson"):
        ids = [f["properties"]["area_id"] for f in json.loads((WEB_DATA / fn).read_text())["features"]]
        print(f"  [2] {fn}: {len(ids)} ids, {len(set(ids))} unique, {sum(i is None for i in ids)} null")
    rt = SILVER / "routes.parquet"
    print("  [3] first leg ft: min/median/max = %s; share of route length that is first leg: %.1f%%" % (
        con.execute(f"SELECT round(min(first_leg_ft)), round(median(first_leg_ft)), round(max(first_leg_ft)) FROM '{rt}'").fetchone(),
        con.execute(f"SELECT 100 * sum(first_leg_ft) / sum(length_ft) FROM '{rt}'").fetchone()[0]))
    print("  [3] routes starting on a feeder (no driving needed): %d" % con.execute(f"SELECT count(*) FROM '{rt}' WHERE dir = 'none'").fetchone()[0])
    print("  [4] boulevard blocks (crit_label='Boulevard'): %s" % (con.execute(
        f"SELECT count(*), round(sum(length_ft)) FROM '{s}' WHERE crit_label = 'Boulevard'").fetchone(),))
    print("  [4] Avenue of Oaks / Lindale St one-way carriageways in Overture: %s" % con.execute(f"""
        SELECT list(DISTINCT name || ': ' || CASE WHEN fwd_ok AND bwd_ok THEN 'two-way centerline' ELSE 'one-way' END)
        FROM '{s}' WHERE name IN ('Avenue of Oaks Street', 'Lindale Street')""").fetchone()[0])
    off = con.execute(f"""
      WITH c AS (SELECT id, ST_Transform(geometry, 'EPSG:4326', '{CRS_FT}', always_xy := true) AS g
                 FROM '{BRONZE / "overture_connectors.parquet"}'),
           b AS (SELECT from_node, to_node, ST_Transform(geometry, 'EPSG:4326', '{CRS_FT}', always_xy := true) AS g FROM '{s}')
      SELECT max(greatest(ST_Distance(ST_StartPoint(b.g), c0.g), ST_Distance(ST_EndPoint(b.g), c1.g)))
      FROM b JOIN c c0 ON c0.id = b.from_node JOIN c c1 ON c1.id = b.to_node""").fetchone()[0]
    print(f"  [6] max block-end to connector offset: {off:.4f} ft")
    print("  [7] blocks < 50 ft: %.1f%%" % con.execute(f"SELECT 100 * avg((length_ft < 50)::INT) FROM '{s}'").fetchone()[0])
    print("  [8] homes snapped to a block of a different street: %d of %d" % con.execute(
        f"SELECT sum((NOT same_street OR same_street IS NULL)::INT), count(*) FROM '{h}'").fetchone())

    rbp = SILVER / "route_blocks.parquet"
    print("  [R3] driven blocks that are freeway-entry targets (should be 0): %d" % con.execute(f"""
        SELECT count(*) FROM '{rbp}' r JOIN '{SILVER / "blocks.parquet"}' b USING (block_id)
        WHERE r.driven AND NOT r.partial AND b.is_target""").fetchone()[0])
    print("  [R3] routes whose last listed block != exit_id: %d" % sum(
        (r["blocks"][-1] if r["blocks"] else r["first_block"]) != r["exit_id"] for r in rj.values()))
    print("  [R3] boulevard blocks by street: %s" % con.execute(
        f"SELECT list(name || ' ' || n) FROM (SELECT name, count(*) n FROM '{s}' WHERE crit_label='Boulevard' GROUP BY 1 ORDER BY 2 DESC)").fetchone()[0])

    # ---- redesign checks
    ad = json.loads((WEB_DATA / "addresses.json").read_text())["addresses"]
    print("\n## Redesign checks")
    print("  homes with 3 gas stations: %d / %d; with >= 1 supermarket: %d; with 2: %d" % (
        sum(len(a["nearest"].get("gas", [])) == 3 for a in ad), len(ad),
        sum(len(a["nearest"].get("grocery", [])) >= 1 for a in ad), sum(len(a["nearest"].get("grocery", [])) == 2 for a in ad)))
    pl = json.loads((WEB_DATA / "places.geojson").read_text())["features"]
    print("  places: %s; supermarket brands: %s" % (
        {k: sum(f["properties"]["kind"] == k for f in pl) for k in ("gas", "grocery")},
        sorted({f["properties"]["brand"] for f in pl if f["properties"]["kind"] == "grocery"})))
    rtg = json.loads((WEB_DATA / "route_trees.geojson").read_text())["features"]
    print("  route_trees.geojson: %d crowns; sum over routes of counts = %d (routes.json sum %d)" % (
        len(rtg), sum(len(f["properties"]["route_ids"]) for f in rtg), sum(r["counts"]["trees"] for r in rj.values())))
    rpg = json.loads((WEB_DATA / "route_poles.geojson").read_text())["features"]
    per_route: dict = {}
    for f in rpg:
        for r_ in f["properties"]["route_ids"]:
            per_route[r_] = per_route.get(r_, 0) + 1
    print("  route_poles.geojson: %d poles; routes whose pole features != counts.poles: %d" % (
        len(rpg), sum(per_route.get(k, 0) != r["counts"]["poles"] for k, r in rj.items())))
    print("  route_trees tree_id all strings: %s" % all(isinstance(f["properties"]["tree_id"], str) for f in rtg))
    gas_sets = [{(g["lon"], g["lat"]) for g in a["nearest"].get("gas", [])} for a in ad]
    print("  homes whose 3 gas stations are 3 distinct points: %d / %d" % (sum(len(x) == 3 for x in gas_sets), len(ad)))
    import math
    gpts = [f["geometry"]["coordinates"] for f in pl if f["properties"]["kind"] == "gas"]
    close = sum(1 for i in range(len(gpts)) for j in range(i + 1, len(gpts))
                if math.hypot((gpts[i][0] - gpts[j][0]) * 96400, (gpts[i][1] - gpts[j][1]) * 111000) < 40)
    print("  gas pairs within 40 m: %d" % close)
    print("  flood.pmtiles in web/data: %s; in web/private: %s" % (
        (WEB_DATA / "flood.pmtiles").exists(), (WEB_PRIVATE / "flood.pmtiles").exists()))

    # Thomas's check by eye: road hierarchy of named streets inside the pilot area
    con.execute(f"""CREATE TABLE pilot AS SELECT ST_Union_Agg(geometry::GEOMETRY) g FROM '{BRONZE / "coh_civic_clubs.parquet"}'
                    WHERE lower(CivicName) LIKE '%{area.lower()}%'""")
    _p(f"Named streets in/around {area} by road hierarchy (blocks within ~1,500 ft of the club polygon)", con.execute(f"""
      SELECT crit_rank, crit_label, name, string_agg(DISTINCT road_class, ',') AS classes, count(*) AS blocks,
             round(sum(length_ft)) AS feet, round(avg(total_pct), 1) AS avg_total_pct
      FROM '{s}' b, pilot
      WHERE name <> '' AND ST_DWithin(b.geometry::GEOMETRY, pilot.g, 0.005)
      GROUP BY ALL HAVING sum(length_ft) > 300 ORDER BY crit_rank DESC, feet DESC""").fetchall(),
       ["rank", "label", "street", "overture class", "blocks", "feet", "avg total_pct"])
