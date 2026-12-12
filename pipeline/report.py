"""Self-check: row counts, score ranges, homes/routes, route-end sanity, criticality by street."""
from __future__ import annotations

import json

from .common import BRONZE, ROOT, SILVER, WEB_DATA, WEB_PRIVATE, connect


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
    _p("Criticality", con.execute(f"SELECT crit_rank, crit_label, count(*), round(sum(length_ft)/5280,1) FROM '{s}' GROUP BY ALL ORDER BY 1").fetchall(),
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

    # Thomas's check by eye: criticality of named streets inside the pilot area
    con.execute(f"""CREATE TABLE pilot AS SELECT ST_Union_Agg(geometry::GEOMETRY) g FROM '{BRONZE / "coh_civic_clubs.parquet"}'
                    WHERE lower(CivicName) LIKE '%{area.lower()}%'""")
    _p(f"Named streets in/around {area} by criticality (blocks within ~1,500 ft of the club polygon)", con.execute(f"""
      SELECT crit_rank, crit_label, name, string_agg(DISTINCT road_class, ',') AS classes, count(*) AS blocks,
             round(sum(length_ft)) AS feet, round(avg(total_pct), 1) AS avg_total_pct
      FROM '{s}' b, pilot
      WHERE name <> '' AND ST_DWithin(b.geometry::GEOMETRY, pilot.g, 0.005)
      GROUP BY ALL HAVING sum(length_ft) > 300 ORDER BY crit_rank DESC, feet DESC""").fetchall(),
       ["rank", "label", "street", "overture class", "blocks", "feet", "avg total_pct"])
