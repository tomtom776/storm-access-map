"""Silver step 1: blocks (Overture road segments split at every connector), road hierarchy (criticality),
freeway-access flags and direction, all in DuckDB spatial SQL.

Output: data/silver/blocks.parquet
"""
from __future__ import annotations

from pathlib import Path

from .common import BRONZE, CRS_FT, SILVER, connect, log

# Classes that are not part of the drivable network (excluded from blocks and routing)
NON_DRIVABLE = ("footway", "cycleway", "path", "steps", "track", "pedestrian", "bridleway")
EXCLUDED_SERVICE_SUBCLASSES = ("driveway", "parking_aisle")

# Mainline name -> highway label. Frontage roads in Overture appear as class=secondary with
# names like "North Freeway Frontage Road"; the prefix identifies the freeway.
FREEWAY_NAMES = {
    "North Freeway": "I-45", "Gulf Freeway": "I-45",
    "Eastex Freeway": "I-69/US-59", "Southwest Freeway": "I-69/US-59",
    "US 59 (Eastex Freeway) HOV/HOT lane": "I-69/US-59",
    "North Loop": "I-610", "North Loop East": "I-610", "North Loop West": "I-610",
    "East Loop": "I-610", "West Loop": "I-610", "South Loop": "I-610",
    "East Loop North": "I-610", "West Loop North": "I-610",
    "Katy Freeway": "I-10", "East Freeway": "I-10",
    "Hardy Toll Road": "Hardy Toll Road",
}
ROUTE_REFS = {"45": "I-45", "610": "I-610", "10": "I-10", "59": "I-69/US-59", "69": "I-69/US-59"}
TARGET_HIGHWAYS = ("I-45", "I-610", "I-10", "I-69/US-59")
BOULEVARDS_CSV = Path(__file__).resolve().parent / "config" / "boulevards.csv"
BOULEVARD_DIST_FT = 82.0
BOULEVARD_MIN_PAIRED_FT = 150.0  # min length of a carriageway that runs alongside its opposite pair  # ~25 m between the two carriageways of a divided street


def _values(d: dict) -> str:
    return ",".join(f"('{k.replace(chr(39), chr(39)*2)}','{v}')" for k, v in d.items())


def run() -> None:
    con = connect()
    seg = BRONZE / "overture_segments.parquet"
    con.execute(f"CREATE TABLE fw_names(name VARCHAR, highway VARCHAR); INSERT INTO fw_names VALUES {_values(FREEWAY_NAMES)}")
    con.execute(f"CREATE TABLE fw_refs(ref VARCHAR, highway VARCHAR); INSERT INTO fw_refs VALUES {_values(ROUTE_REFS)}")
    nd = ",".join(f"'{c}'" for c in NON_DRIVABLE)
    ex = ",".join(f"'{c}'" for c in EXCLUDED_SERVICE_SUBCLASSES)

    # --- 1. drivable segments with segment-level attributes
    con.execute(f"""
    CREATE TABLE seg AS
    SELECT s.*,
      -- whole-segment flags (between IS NULL) for construction / abandonment
      coalesce(list_bool_or([f.between IS NULL AND (list_contains(f.values, 'is_under_construction')
                              OR list_contains(f.values, 'is_abandoned')) FOR f IN road_flags]), false) AS dead,
      coalesce(list_bool_or([a.access_type = 'designated' AND list_contains(a."when".mode, 'hov')
                             FOR a IN access_restrictions]), false) OR coalesce(name ILIKE '%HOV%', false) AS is_hov,
      (SELECT min(h.highway) FROM (SELECT unnest(s.routes).ref AS ref) r JOIN fw_refs h USING (ref)) AS route_highway
    FROM read_parquet('{seg}') s
    WHERE class NOT IN ({nd}) AND NOT (class = 'service' AND coalesce(subclass, '') IN ({ex}))
    """)
    con.execute("DELETE FROM seg WHERE dead")

    # --- 2. split each segment at real intersections -> blocks
    # Split points: the segment's two end connectors, plus any interior connector that another
    # drivable segment also uses (a crossing / T-junction). Connectors used only by this segment
    # (shape points, former OSM way splits, crossings with footways) do not split.
    con.execute(f"""
    CREATE TABLE conn_use AS
      SELECT c.connector_id, count(DISTINCT id) AS n_seg
      FROM (SELECT id, unnest(connectors) AS c FROM seg) GROUP BY 1;
    CREATE TABLE parts AS
    WITH c AS (
      SELECT id, unnest(connectors) AS c, generate_subscripts(connectors, 1) AS k, len(connectors) AS nk FROM seg
    ), keep AS (
      SELECT c.id, c.k, c.c.connector_id AS node, c.c.at AS pos
      FROM c JOIN conn_use u ON u.connector_id = c.c.connector_id
      WHERE c.k = 1 OR c.k = c.nk OR u.n_seg >= 2
    ), p AS (
      SELECT id, k, node AS from_node, pos AS at0,
             lead(node) OVER w AS to_node, lead(pos) OVER w AS at1
      FROM keep WINDOW w AS (PARTITION BY id ORDER BY pos, k)
    )
    SELECT id AS segment_id, row_number() OVER (PARTITION BY id ORDER BY at0) - 1 AS part,
           from_node, to_node, at0, at1
    FROM p WHERE to_node IS NOT NULL AND at1 > at0
    """)
    # Overture's `at` is a fraction of true length, so cut on the projected (feet) geometry,
    # not on lon/lat, then project the piece back to WGS84.
    con.execute(f"""
    ALTER TABLE seg ADD COLUMN geom_ft GEOMETRY;
    UPDATE seg SET geom_ft = ST_Transform(geometry, 'EPSG:4326', '{CRS_FT}', always_xy := true);
    CREATE TABLE blocks0 AS
    SELECT p.segment_id || ':' || p.part AS block_id, p.segment_id, p.part, p.from_node, p.to_node,
           p.at0, p.at1, coalesce(s.name, '') AS name, s.class AS road_class,
           coalesce(s.subclass, '') AS subclass, s.is_hov, s.route_highway,
           -- direction: Overture encodes one-way as access 'denied' with heading forward/backward
           NOT coalesce(list_bool_or([a.access_type = 'denied' AND a."when".heading = 'forward'
                 AND (a."when".mode IS NULL OR list_has_any(a."when".mode, ['motor_vehicle','vehicle','car']))
                 AND (a.between IS NULL OR (a.between[1] <= (p.at0+p.at1)/2 AND (p.at0+p.at1)/2 <= a.between[2]))
                 FOR a IN s.access_restrictions]), false) AS fwd_ok,
           NOT coalesce(list_bool_or([a.access_type = 'denied' AND a."when".heading = 'backward'
                 AND (a."when".mode IS NULL OR list_has_any(a."when".mode, ['motor_vehicle','vehicle','car']))
                 AND (a.between IS NULL OR (a.between[1] <= (p.at0+p.at1)/2 AND (p.at0+p.at1)/2 <= a.between[2]))
                 FOR a IN s.access_restrictions]), false) AS bwd_ok,
           ST_LineSubstring(s.geom_ft, p.at0, p.at1) AS geom_ft
    FROM parts p JOIN seg s ON s.id = p.segment_id
    """)
    con.execute(f"""
    ALTER TABLE blocks0 ADD COLUMN geometry GEOMETRY;
    UPDATE blocks0 SET geometry = ST_Transform(geom_ft, '{CRS_FT}', 'EPSG:4326', always_xy := true);
    ALTER TABLE blocks0 ADD COLUMN length_ft DOUBLE;
    UPDATE blocks0 SET length_ft = ST_Length(geom_ft);
    DELETE FROM blocks0 WHERE length_ft < 0.01;
    """)
    # split-point check: block ends vs their connectors (feet)
    off = con.execute(f"""
      WITH c AS (SELECT id, ST_Transform(geometry, 'EPSG:4326', '{CRS_FT}', always_xy := true) AS g
                 FROM '{BRONZE / "overture_connectors.parquet"}')
      SELECT max(greatest(ST_Distance(ST_StartPoint(b.geom_ft), c0.g), ST_Distance(ST_EndPoint(b.geom_ft), c1.g))),
             quantile_cont(greatest(ST_Distance(ST_StartPoint(b.geom_ft), c0.g), ST_Distance(ST_EndPoint(b.geom_ft), c1.g)), 0.99)
      FROM blocks0 b JOIN c c0 ON c0.id = b.from_node JOIN c c1 ON c1.id = b.to_node""").fetchone()
    log.info("  split check: block end to connector offset max %.3f ft, p99 %.3f ft", *off)

    # --- 2b. boulevard rule: a residential/unclassified street drawn as a divided roadway
    # (two one-way carriageways with the same name, opposite travel directions, parallel within
    # BOULEVARD_DIST_FT). Applied per segment, inherited by its blocks.
    con.execute(f"""
    CREATE TABLE ow AS
    SELECT id, name, class,
           -- travel direction vector (start -> end in the allowed direction)
           CASE WHEN fwd THEN 1 ELSE -1 END *
             (ST_X(ST_EndPoint(geom_ft)) - ST_X(ST_StartPoint(geom_ft))) AS dx,
           CASE WHEN fwd THEN 1 ELSE -1 END *
             (ST_Y(ST_EndPoint(geom_ft)) - ST_Y(ST_StartPoint(geom_ft))) AS dy,
           geom_ft, ST_LineInterpolatePoint(geom_ft, 0.5) AS mid
    FROM (
      SELECT s.*, NOT coalesce(list_bool_or([a.access_type = 'denied' AND a."when".heading = 'forward'
                    AND a.between IS NULL FOR a IN s.access_restrictions]), false) AS fwd,
                  NOT coalesce(list_bool_or([a.access_type = 'denied' AND a."when".heading = 'backward'
                    AND a.between IS NULL FOR a IN s.access_restrictions]), false) AS bwd
      FROM seg s WHERE s.name IS NOT NULL
        AND s.class IN ('residential', 'unclassified', 'living_street', 'tertiary', 'secondary', 'primary')
    ) WHERE fwd <> bwd;
    CREATE TABLE boulevard_seg AS
    SELECT id FROM (
      SELECT a.id,
             -- paired length: how far the two carriageways run alongside each other (the shorter of
             -- a-near-b and b-near-a, so a long cul-de-sac loop next to a stub does not count)
             least(ST_Length(ST_Intersection(a.geom_ft, ST_Buffer(b.geom_ft, {BOULEVARD_DIST_FT}))),
                   ST_Length(ST_Intersection(b.geom_ft, ST_Buffer(a.geom_ft, {BOULEVARD_DIST_FT})))) AS paired_ft
      FROM ow a JOIN ow b
        ON a.name = b.name AND a.id <> b.id
       AND ST_DWithin(a.mid, b.geom_ft, {BOULEVARD_DIST_FT})
       -- opposite travel directions: angle between direction vectors > 120 degrees
       AND (a.dx * b.dx + a.dy * b.dy) < -0.5 * sqrt(a.dx*a.dx + a.dy*a.dy) * sqrt(b.dx*b.dx + b.dy*b.dy)
      WHERE a.class IN ('residential', 'unclassified', 'living_street')
    )
    GROUP BY id
    -- cul-de-sac bulbs and short entrance medians fall below the minimum
    HAVING max(paired_ft) >= {BOULEVARD_MIN_PAIRED_FT};
    """)

    # --- 2c. explicit boulevard override list (pipeline/config/boulevards.csv: name, area_id, note).
    # A residential/unclassified/living_street block with the same street name inside that area
    # polygon becomes a Boulevard. Ships empty; filled from local knowledge.
    from .silver_routes import area_sql
    area_sql(con)
    con.execute(f"""
    CREATE TABLE blv_csv AS SELECT * FROM read_csv('{BOULEVARDS_CSV}', header = true,
        columns = {{'name': 'VARCHAR', 'area_id': 'VARCHAR', 'note': 'VARCHAR'}});
    CREATE TABLE boulevard_list AS
    SELECT DISTINCT b.block_id FROM blocks0 b
    JOIN blv_csv c ON upper(trim(b.name)) = upper(trim(c.name))
    JOIN areas a ON a.area_id = trim(c.area_id) AND ST_Intersects(b.geometry, a.geometry)
    WHERE b.road_class IN ('residential', 'unclassified', 'living_street');
    """)
    n_rows = con.execute("SELECT count(*) FROM blv_csv").fetchone()[0]
    bad = con.execute("SELECT list(area_id) FROM blv_csv WHERE trim(area_id) NOT IN (SELECT area_id FROM areas)").fetchone()[0]
    if bad:
        log.warning("  boulevards.csv: unknown area_id(s) %s", bad)
    log.info("  boulevards.csv: %d rows -> %d blocks", n_rows,
             con.execute("SELECT count(*) FROM boulevard_list").fetchone()[0])

    # --- 3. highway association: mainline by name/route ref; frontage roads by name prefix
    con.execute("""
    CREATE TABLE hw AS
    SELECT b.block_id,
      CASE
        WHEN b.road_class IN ('motorway','trunk') AND b.subclass <> 'link'
          THEN coalesce(fn.highway, b.route_highway)
        WHEN b.name ILIKE '% Frontage Road' OR b.name ILIKE '% Service Road' OR b.name ILIKE '% Feeder%'
          THEN ff.highway
      END AS highway,
      (b.name ILIKE '% Frontage Road' OR b.name ILIKE '% Service Road' OR b.name ILIKE '% Feeder%')
        AND ff.highway IS NOT NULL AS is_frontage
    FROM blocks0 b
    LEFT JOIN fw_names fn ON fn.name = b.name
    LEFT JOIN fw_names ff ON ff.name = regexp_replace(b.name, ' (Frontage|Service) Road$| Feeder.*$', '')
    """)
    # motorway/trunk links inherit the highway(s) they connect to: flood-fill through chains of links
    con.execute("""
    CREATE TABLE links AS SELECT b.block_id, b.from_node, b.to_node FROM blocks0 b
    WHERE b.road_class IN ('motorway','trunk') AND b.subclass = 'link';
    CREATE TABLE link_hw AS
    WITH RECURSIVE reach(block_id, node, depth) AS (
      SELECT block_id, from_node, 0 FROM links UNION SELECT block_id, to_node, 0 FROM links
      UNION
      SELECT r.block_id, CASE WHEN l.from_node = r.node THEN l.to_node ELSE l.from_node END, r.depth + 1
      FROM reach r JOIN links l ON (l.from_node = r.node OR l.to_node = r.node)
      WHERE r.depth < 25
    )
    SELECT DISTINCT r.block_id, h.highway
    FROM reach r
    JOIN blocks0 b ON (b.from_node = r.node OR b.to_node = r.node)
    JOIN hw h ON h.block_id = b.block_id AND h.highway IS NOT NULL
    """)

    # --- 4. final blocks table with road hierarchy + route-target flag
    tgt = ",".join(f"'{h}'" for h in TARGET_HIGHWAYS)
    con.execute(f"""
    CREATE TABLE blocks AS
    SELECT b.block_id, b.segment_id, b.part, b.from_node, b.to_node, b.name, b.road_class, b.subclass,
           b.fwd_ok, b.bwd_ok, b.length_ft, b.is_hov,
           coalesce(h.is_frontage, false) AS is_frontage,
           CASE WHEN b.subclass = 'link' AND b.road_class IN ('motorway','trunk')
                THEN (SELECT string_agg(DISTINCT lh.highway, ';' ORDER BY lh.highway) FROM link_hw lh WHERE lh.block_id = b.block_id)
                ELSE h.highway END AS highway,
           CASE
             WHEN b.road_class IN ('motorway','trunk') OR coalesce(h.is_frontage, false) THEN 5
             WHEN b.road_class = 'primary' THEN 4
             WHEN b.road_class = 'secondary' THEN 3
             WHEN b.road_class = 'tertiary' THEN 2
             WHEN b.segment_id IN (SELECT id FROM boulevard_seg) OR b.block_id IN (SELECT block_id FROM boulevard_list) THEN 2
             ELSE 1 END AS crit_rank,
           b.segment_id IN (SELECT id FROM boulevard_seg) OR b.block_id IN (SELECT block_id FROM boulevard_list) AS is_boulevard,
           b.geometry, b.geom_ft
    FROM blocks0 b LEFT JOIN hw h USING (block_id)
    """)
    con.execute(f"""
    ALTER TABLE blocks ADD COLUMN crit_label VARCHAR;
    UPDATE blocks SET crit_label = CASE WHEN crit_rank = 2 AND is_boulevard THEN 'Boulevard'
        ELSE ['Residential','Tertiary','Secondary','Primary','Freeway access'][crit_rank] END;
    -- route targets: ramps (motorway/trunk links) and frontage roads tied to I-45, I-610, I-10, I-69/US-59.
    -- Mainline lanes are not targets (you can only enter them via a ramp). HOV ramps excluded.
    ALTER TABLE blocks ADD COLUMN is_target BOOLEAN;
    UPDATE blocks SET is_target = NOT is_hov AND highway IS NOT NULL
        AND list_has_any(string_split(highway, ';'), [{tgt}])
        AND ((road_class IN ('motorway','trunk') AND subclass = 'link') OR is_frontage);
    """)
    out = SILVER / "blocks.parquet"
    con.execute(f"COPY (SELECT * EXCLUDE (geom_ft) FROM blocks ORDER BY block_id) TO '{out}' (FORMAT parquet)")
    log.info("  boulevards (divided residential streets): %s", con.execute(
        "SELECT name, count(*) FROM blocks WHERE is_boulevard GROUP BY 1 ORDER BY 2 DESC").fetchall())
    log.info("  blocks < 50 ft: %.1f%%", con.execute("SELECT 100*avg((length_ft < 50)::INT) FROM blocks").fetchone()[0])
    for r in con.execute("""SELECT crit_rank, crit_label, count(*), round(sum(length_ft)/5280,1) AS miles,
                            sum(is_target::INT) FROM blocks GROUP BY ALL ORDER BY 1""").fetchall():
        log.info("  crit %s %-14s blocks=%6d miles=%7.1f targets=%d", *r)
    log.info("blocks: %d -> %s", con.execute("SELECT count(*) FROM blocks").fetchone()[0], out.name)
