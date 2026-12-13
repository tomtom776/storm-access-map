"""Silver step 3: poles from OSM (Overpass), Overture infrastructure and (optionally) Mapillary,
deduplicated, with a corner flag. DuckDB spatial SQL.

corner = pole within CORNER_DIST_FT of an intersection (a connector shared by >= 3 block ends).
Poles never affect routing.

Output: data/silver/poles.parquet (pole_id, source, source_id, corner, geometry)
"""
from __future__ import annotations

from pathlib import Path

from .common import BRONZE, CORNER_DIST_FT, CRS_FT, SILVER, connect, log

DEDUP_FT = 10.0  # poles from different sources closer than this are the same pole


def run(mapillary: Path | None = None) -> None:
    con = connect()
    parts = []
    osm = BRONZE / "osm_poles.parquet"
    if osm.exists():
        parts.append(f"SELECT 'osm' AS source, id AS source_id, 'n' || osm_id::VARCHAR AS osm_key, 1 AS prio, ST_GeomFromWKB(ST_AsWKB(geometry)) AS geometry FROM read_parquet('{osm}')")
    else:
        log.warning("no OSM poles in bronze (Overpass unreachable?) - continuing with other sources")
    ov = BRONZE / "overture_poles.parquet"
    if ov.exists():
        parts.append(f"""SELECT 'overture' AS source, id AS source_id,
            CASE WHEN source_dataset = 'OpenStreetMap' THEN split_part(record_id, '@', 1) END AS osm_key,
            2 AS prio, ST_GeomFromWKB(ST_AsWKB(geometry)) AS geometry FROM read_parquet('{ov}')""")
    mp = mapillary or (BRONZE / "mapillary_poles.parquet")
    if mp and Path(mp).exists():
        log.info("using Mapillary poles from %s", mp)
        parts.append(f"SELECT 'mapillary' AS source, id::VARCHAR AS source_id, NULL AS osm_key, 3 AS prio, ST_GeomFromWKB(ST_AsWKB(geometry)) AS geometry FROM read_parquet('{mp}')")
    else:
        log.info("no Mapillary poles file (%s); run pipeline/pull_mapillary_poles.py with MAPILLARY_TOKEN to add them", mp)
    # Sources tag lon/lat differently (EPSG:4326 vs OGC:CRS84); strip the tag so they union.
    con.execute(f"CREATE TABLE raw AS {' UNION ALL '.join(parts)}")
    con.execute(f"""
    ALTER TABLE raw ADD COLUMN g GEOMETRY;
    UPDATE raw SET g = ST_Transform(geometry, 'EPSG:4326', '{CRS_FT}', always_xy := true);
    -- 1) same OSM node seen via OSM and Overture: keep the higher-priority source
    CREATE TABLE r1 AS SELECT * FROM raw
      QUALIFY osm_key IS NULL OR row_number() OVER (PARTITION BY osm_key ORDER BY prio) = 1;
    CREATE TABLE r1b AS SELECT *, row_number() OVER (ORDER BY prio, source_id) AS rid FROM r1;
    -- 2) spatial dedupe across sources: drop a pole if a higher-ranked one lies within DEDUP_FT
    CREATE TABLE poles AS
    SELECT a.* FROM r1b a
    WHERE NOT EXISTS (SELECT 1 FROM r1b b WHERE b.rid < a.rid AND ST_DWithin(a.g, b.g, {DEDUP_FT}));
    """)
    blocks = SILVER / "blocks.parquet"
    con.execute(f"""
    CREATE TABLE ends AS SELECT from_node AS node, block_id FROM '{blocks}' UNION ALL SELECT to_node, block_id FROM '{blocks}';
    CREATE TABLE inter AS
      SELECT c.id AS node, ST_Transform(c.geometry, 'EPSG:4326', '{CRS_FT}', always_xy := true) AS g
      FROM read_parquet('{BRONZE / "overture_connectors.parquet"}') c
      JOIN (SELECT node FROM ends GROUP BY node HAVING count(DISTINCT block_id) >= 3) i ON i.node = c.id;
    CREATE TABLE out AS
    SELECT source || ':' || source_id AS pole_id, source, source_id,
           EXISTS (SELECT 1 FROM inter i WHERE ST_DWithin(p.g, i.g, {CORNER_DIST_FT})) AS corner,
           geometry
    FROM poles p;
    """)
    out = SILVER / "poles.parquet"
    con.execute(f"COPY (SELECT * FROM out ORDER BY pole_id) TO '{out}' (FORMAT parquet)")
    for r in con.execute("SELECT source, count(*), sum(corner::INT) FROM out GROUP BY 1").fetchall():
        log.info("  poles %-9s n=%d corner=%d", *r)
    log.info("intersections: %d", con.execute("SELECT count(*) FROM inter").fetchone()[0])


if __name__ == "__main__":
    from .common import setup_logging
    setup_logging()
    run()
