"""Silver step 1: blocks (Overture road segments split at every connector), road hierarchy (criticality),
freeway-access flags and direction, all in DuckDB spatial SQL.

Output: data/silver/blocks.parquet
"""
from __future__ import annotations

from pathlib import Path

from .common import BRONZE, CRS_FT, EXTENT, SILVER, connect, extent_sql, log

# Classes that are not part of the drivable network (excluded from blocks and routing)
NON_DRIVABLE = ("footway", "cycleway", "path", "steps", "track", "pedestrian", "bridleway")
EXCLUDED_SERVICE_SUBCLASSES = ("driveway", "parking_aisle")

FRONTAGE_DIST_FT = 230.0    # ~70 m from a freeway carriageway line
FRONTAGE_SHARE = 0.6        # share of the block's length that must lie that close
FRONTAGE_MAX_ANGLE = 30.0   # degrees between the block and the carriageway (travel direction)
FRONTAGE_NAMED_DIST_FT = 500.0  # a street named "... Frontage Road/Service Road/Feeder" this close (~150 m) to a freeway
# Freeway name stem: the name without direction and road-type words, so "West Sam Houston Parkway
# North" (feeder) and "Sam Houston Tollway" (mainline) both give "Sam Houston" (D170).
FEEDER_EXCEPTIONS_CSV = Path(__file__).resolve().parent / "config" / "feeder_exceptions.csv"
STEM_RE = (r"(?i)\b(north|south|east|west|frontage|service|feeder|toll|tollway|parkway|freeway|"
           r"expressway|highway|road|mctra|hctra)\b")


def label_rank(lbl: str) -> int:
    """Preference of a highway label (lower = better): I-x, US-x, Beltway, SH-x, SH-x Toll, named toll road, Spur."""
    best = 9
    for part in lbl.split("/"):
        r = (1 if part.startswith("I-") else 2 if part.startswith("US-") else 3 if part.startswith("Beltway")
             else 5 if part.startswith("SH-") and part.endswith("Toll") else 4 if part.startswith("SH-")
             else 7 if part.startswith("Spur") else 6)
        best = min(best, r)
    return best

# (pilot rule, superseded by D141; kept for reference) Mainline name -> highway label. Frontage roads in Overture appear as class=secondary with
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
                             FOR a IN access_restrictions]), false) OR coalesce(name ILIKE '%HOV%', false) AS is_hov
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
           coalesce(s.subclass, '') AS subclass, s.is_hov,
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

    # --- 3. freeways from road data (DECISIONS D141), no list of freeway names:
    #  * freeway mainline = class motorway (not a link), or a connected run of class trunk blocks
    #    (not links) that is grade-separated (all its nodes touch only motorway/trunk blocks) and
    #    joins a motorway; at-grade trunks such as Main Street are arterials and rank 4;
    #  * highway label from the mainline's Overture route refs (I-x and US-x, else the best of
    #    Beltway / SH / toll road name / spur), else its street name;
    #  * ramps = motorway/trunk links; a link chain's highways = the labels of the mainline blocks
    #    its connected link component touches;
    #  * frontage road / feeder = a non-freeway, non-link street block with >= FRONTAGE_SHARE of its
    #    length within FRONTAGE_DIST_FT of a freeway mainline block and running parallel to it
    #    (one-way: same direction as that carriageway within FRONTAGE_MAX_ANGLE; two-way: either way),
    #    one-way, and named after this freeway (contains its name or route name, e.g. "North Sam
    #    Houston Parkway East" next to Beltway 8); OR any block named "... Frontage Road / Service
    #    Road / Feeder" within FRONTAGE_NAMED_DIST_FT of a freeway mainline (curves at interchanges).
    con.execute("""
    CREATE TABLE node_fw AS
    SELECT node, bool_and(road_class IN ('motorway', 'trunk')) AS only_fw
    FROM (SELECT from_node AS node, road_class FROM blocks0 UNION ALL SELECT to_node, road_class FROM blocks0)
    GROUP BY node;
    CREATE TABLE trunk_ml AS
    SELECT block_id, from_node, to_node FROM blocks0 WHERE road_class = 'trunk' AND subclass <> 'link' AND NOT is_hov;
    """)
    # a trunk counts as freeway only where a whole connected run of trunk blocks is grade-separated
    # (every node touches only motorway/trunk blocks) and joins a motorway mainline
    import pandas as pd
    # Runs are split at at-grade nodes (D175): a block with an at-grade end is not mainline, and the
    # rest of a long trunk stays freeway even if it meets a traffic light far away (with whole runs, the
    # SH-99 east of Lake Houston flipped between freeway and arterial with the size of the download box).
    tr_rows = con.execute("""SELECT t.block_id, t.from_node, t.to_node FROM trunk_ml t
                             JOIN node_fw a ON a.node = t.from_node JOIN node_fw b ON b.node = t.to_node
                             WHERE a.only_fw AND b.only_fw ORDER BY t.block_id""").fetchall()
    tparent: dict = {}

    def tfind(x):
        while tparent.setdefault(x, x) != x:
            tparent[x] = tparent[tparent[x]]
            x = tparent[x]
        return x
    for _, a_, b_ in tr_rows:
        ra, rb_ = tfind(a_), tfind(b_)
        if ra != rb_:
            tparent[max(ra, rb_)] = min(ra, rb_)
    con.register("tcomp_df", pd.DataFrame([(bid, tfind(a_), a_, b_) for bid, a_, b_ in tr_rows],
                                          columns=["block_id", "comp", "n0", "n1"]))
    con.execute("""
    CREATE TABLE motor_nodes AS SELECT from_node AS node FROM blocks0 WHERE road_class = 'motorway' AND subclass <> 'link'
                             UNION SELECT to_node FROM blocks0 WHERE road_class = 'motorway' AND subclass <> 'link';
    CREATE TABLE tcomp_ok AS
    SELECT comp FROM (SELECT comp, unnest([n0, n1]) AS node FROM tcomp_df) t JOIN node_fw USING (node)
    GROUP BY comp HAVING bool_and(only_fw) AND bool_or(node IN (SELECT node FROM motor_nodes));
    CREATE TABLE mainline AS
    SELECT block_id FROM blocks0 WHERE road_class = 'motorway' AND subclass <> 'link' AND NOT is_hov
    UNION SELECT block_id FROM tcomp_df WHERE comp IN (SELECT comp FROM tcomp_ok);
    """)
    con.execute(r"""
    CREATE TABLE seg_lbl AS
    WITH r AS (
      SELECT DISTINCT s.id, s.name,
        CASE WHEN r.network = 'US:I' AND r.ref IS NOT NULL THEN 'I-' || r.ref
             WHEN r.network = 'US:US' AND r.ref IS NOT NULL THEN 'US-' || r.ref
             WHEN r.network = 'US:TX:Beltway' AND r.ref IS NOT NULL THEN 'Beltway ' || r.ref
             WHEN r.network = 'US:TX' AND r.ref IS NOT NULL THEN 'SH-' || r.ref
             WHEN r.network = 'US:TX:Toll' AND r.ref IS NOT NULL THEN 'SH-' || r.ref || ' Toll'
             WHEN r.network LIKE 'US:TX:%:%' AND r.name IS NOT NULL THEN r.name
             WHEN r.network = 'US:TX:Spur' AND r.ref IS NOT NULL THEN 'Spur ' || r.ref
             -- managed toll lanes of an interstate (Katy Tollway = I-10), other Texas state
             -- networks such as US:TX:NASA (State Highway NASA 1 = the NASA Bypass), D179
             WHEN r.network = 'US:I:Toll' AND r.ref IS NOT NULL THEN 'I-' || r.ref
             WHEN r.network LIKE 'US:TX:%' AND len(string_split(r.network, ':')) = 3 AND r.ref IS NOT NULL
               THEN 'SH-' || string_split(r.network, ':')[3] || ' ' || r.ref
        END AS lbl,
        CASE WHEN r.network IN ('US:I', 'US:I:Toll') THEN 1 WHEN r.network = 'US:US' THEN 2 WHEN r.network = 'US:TX:Beltway' THEN 3
             WHEN r.network = 'US:TX' THEN 4 WHEN r.network = 'US:TX:Toll' THEN 5
             WHEN r.network LIKE 'US:TX:%:%' THEN 6 ELSE 7 END AS prio
      FROM (SELECT id, name, unnest(routes) AS r FROM seg WHERE class IN ('motorway', 'trunk')) s
    ), best AS (SELECT id, min(prio) AS p FROM r WHERE lbl IS NOT NULL GROUP BY id)
    SELECT r.id, string_agg(DISTINCT r.lbl, '/' ORDER BY r.lbl) AS lbl FROM r JOIN best USING (id)
    WHERE r.lbl IS NOT NULL AND (r.prio <= 2 AND best.p <= 2 OR r.prio = best.p)
    GROUP BY r.id;
    -- I-x before US-x ("I-69/US-59")
    UPDATE seg_lbl SET lbl = array_to_string(list_sort(string_split(lbl, '/'), 'ASC'), '/');
    -- mainline names without direction words (segment name + its route names), for frontage names
    CREATE TABLE seg_names AS
    SELECT id, list_distinct(list_filter(list_transform([name] || [r.name FOR r IN coalesce(routes, [])],
             lambda x: trim(regexp_replace(x, '^(North|South|East|West) | (North|South|East|West)$', '', 'g'))),
             lambda x: x IS NOT NULL AND length(x) >= 5)) AS mnames
    FROM seg WHERE class IN ('motorway', 'trunk');
    CREATE TABLE ml AS
    SELECT b.block_id, b.from_node, b.to_node, b.name, l.lbl, sn.mnames, b.fwd_ok, b.bwd_ok, b.geom_ft
    FROM blocks0 b JOIN mainline m USING (block_id) LEFT JOIN seg_lbl l ON l.id = b.segment_id
    LEFT JOIN seg_names sn ON sn.id = b.segment_id;
    -- unlabeled mainline pieces take the most common label of mainline blocks with the same name
    CREATE TABLE name_lbl AS SELECT name, mode(lbl) AS lbl FROM ml WHERE lbl IS NOT NULL AND name <> '' GROUP BY name;
    ALTER TABLE ml ADD COLUMN highway VARCHAR;
    UPDATE ml SET highway = coalesce(ml.lbl, (SELECT n.lbl FROM name_lbl n WHERE n.name = ml.name), nullif(ml.name, ''), 'freeway');
    ALTER TABLE ml ADD COLUMN from_ref BOOLEAN;
    UPDATE ml SET from_ref = lbl IS NOT NULL OR name IN (SELECT name FROM name_lbl);
    ALTER TABLE ml ADD COLUMN mstems VARCHAR[];
    UPDATE ml SET mstems = list_distinct(list_filter(list_transform([name] || coalesce(mnames, []),
        lambda x: trim(regexp_replace(regexp_replace(x, '{STEM_RE}', ' ', 'g'), '\s+', ' ', 'g'))),
        lambda x: x IS NOT NULL AND (length(x) >= 4 OR (length(x) = 3 AND regexp_matches(x, '^[0-9]+$')))));
    """.replace("{STEM_RE}", STEM_RE.replace("'", "''")))
    _clean_labels(con)
    # ramps: connected components of motorway/trunk links (union-find over their nodes)
    links = con.execute("""SELECT block_id, from_node, to_node FROM blocks0
                           WHERE road_class IN ('motorway','trunk') AND subclass = 'link' AND NOT is_hov
                           ORDER BY block_id""").fetchall()
    parent: dict = {}

    def find(x):
        while parent.setdefault(x, x) != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    for _, a_, b_ in links:
        ra, rb_ = find(a_), find(b_)
        if ra != rb_:
            parent[max(ra, rb_)] = min(ra, rb_)
    lk = pd.DataFrame([(bid, find(a_)) for bid, a_, _ in links], columns=["block_id", "comp"])
    nodes = pd.DataFrame([(n, find(n)) for n in list(parent)], columns=["node", "comp"])
    con.register("lk_df", lk)
    con.register("lnode_df", nodes)
    con.execute("""
    CREATE TABLE link_hw AS
    SELECT lk.block_id, string_agg(DISTINCT ml.highway, ';' ORDER BY ml.highway) AS highway
    FROM lk_df lk JOIN lnode_df n USING (comp)
    JOIN ml ON ml.from_node = n.node OR ml.to_node = n.node
    GROUP BY lk.block_id;
    """)
    _ramp_labels(con)
    # frontage roads: geometry next to a mainline carriageway, parallel (and same way if one-way)
    con.execute(f"""CREATE TABLE fexc AS SELECT * FROM read_csv('{FEEDER_EXCEPTIONS_CSV}', header = true, quote = '"',
                       columns = {{'name': 'VARCHAR', 'corridor_label': 'VARCHAR', 'note': 'VARCHAR'}})""")
    bad = con.execute("SELECT list(name || ' / ' || corridor_label) FROM fexc WHERE corridor_label NOT IN (SELECT highway FROM ml)").fetchone()[0]
    if bad:
        log.warning("  feeder_exceptions.csv: corridor label not on any mainline: %s", bad)
    con.execute(f"""
    CREATE TABLE fr_cand AS
    SELECT block_id, name, regexp_matches(name, '(?i)(frontage|service) road|feeder') AS fr_word,
           trim(regexp_replace(regexp_replace(name, '{STEM_RE.replace("'", "''")}', ' ', 'g'), '\\s+', ' ', 'g')) AS stem,
           fwd_ok, bwd_ok, length_ft, geom_ft FROM blocks0
    WHERE (regexp_matches(name, '(?i)(frontage|service) road|feeder')
           OR (fwd_ok <> bwd_ok AND road_class IN ('primary','secondary','tertiary','unclassified','unknown','residential','trunk')))
      AND road_class NOT IN ('motorway') AND subclass <> 'link' AND NOT is_hov AND length_ft >= 1
      AND block_id NOT IN (SELECT block_id FROM mainline);
    CREATE TABLE fr_pairs AS
    WITH p AS (
      SELECT c.block_id, ml.highway, ml.from_ref, c.length_ft,
             ST_Length(ST_Intersection(c.geom_ft, ST_Buffer(ml.geom_ft, {FRONTAGE_DIST_FT}, 4))) AS near_ft,
             -- travel direction of each (start -> end, flipped when only the backward way is open)
             (ST_X(ST_EndPoint(c.geom_ft)) - ST_X(ST_StartPoint(c.geom_ft))) AS cx,
             (ST_Y(ST_EndPoint(c.geom_ft)) - ST_Y(ST_StartPoint(c.geom_ft))) AS cy,
             (ST_X(ST_EndPoint(ml.geom_ft)) - ST_X(ST_StartPoint(ml.geom_ft))) * CASE WHEN ml.fwd_ok THEN 1 ELSE -1 END AS mx,
             (ST_Y(ST_EndPoint(ml.geom_ft)) - ST_Y(ST_StartPoint(ml.geom_ft))) * CASE WHEN ml.fwd_ok THEN 1 ELSE -1 END AS my,
             c.fwd_ok, c.bwd_ok, c.fr_word, ml.fwd_ok <> ml.bwd_ok AS ml_oneway,
             -- named like a feeder, or named after this freeway ("North Sam Houston Parkway East"
             -- next to the Sam Houston Parkway / Beltway 8 mainline, "Tomball Parkway" next to SH-249)
             c.fr_word OR coalesce(list_bool_or([contains(c.name, m) FOR m IN ml.mnames]), false)
               -- or a ONE-WAY street whose name stem is one of this freeway corridor's stems
               -- ("Tomball Parkway" next to "MCTRA 249 Tollway", corridor Tomball/249), D170
               OR ((c.fwd_ok <> c.bwd_ok)
                   AND coalesce(list_bool_or([contains(' ' || c.stem || ' ', ' ' || m || ' ') FOR m IN ml.mstems]), false))
               -- or listed in config/feeder_exceptions.csv for this corridor (one-way only, D178)
               OR ((c.fwd_ok <> c.bwd_ok)
                   AND EXISTS (SELECT 1 FROM fexc WHERE fexc.name = c.name AND fexc.corridor_label = ml.highway)) AS name_ok,
             ST_Distance(ST_LineInterpolatePoint(c.geom_ft, 0.5), ml.geom_ft) AS mid_ft
      FROM fr_cand c JOIN ml ON ST_DWithin(c.geom_ft, ml.geom_ft, {FRONTAGE_NAMED_DIST_FT})
    )
    SELECT *, (cx * mx + cy * my) / nullif(sqrt(cx*cx + cy*cy) * sqrt(mx*mx + my*my), 0) AS cosang FROM p;
    CREATE TABLE frontage AS
    -- nearest mainline, but one with a route ref before a piece without one (managed-lane
    -- connectors, stubs: their label is borrowed, D171)
    SELECT block_id, arg_min(highway, (NOT from_ref)::INT * 1e7 + mid_ft) AS highway FROM fr_pairs
    WHERE fr_word OR (near_ft >= {FRONTAGE_SHARE} * length_ft AND name_ok
      AND CASE WHEN fwd_ok AND bwd_ok THEN abs(cosang) >= cos(radians({FRONTAGE_MAX_ANGLE}))
               WHEN NOT ml_oneway THEN abs(cosang) >= cos(radians({FRONTAGE_MAX_ANGLE}))
               WHEN fwd_ok THEN cosang >= cos(radians({FRONTAGE_MAX_ANGLE}))
               ELSE -cosang >= cos(radians({FRONTAGE_MAX_ANGLE})) END)
    GROUP BY block_id;
    """)

    # --- 4. final blocks table with road hierarchy + route-target (freeway entry) flag
    con.execute(f"""
    CREATE TABLE blocks AS
    SELECT b.block_id, b.segment_id, b.part, b.from_node, b.to_node, b.name, b.road_class, b.subclass,
           b.fwd_ok, b.bwd_ok, b.length_ft, b.is_hov,
           f.block_id IS NOT NULL AS is_frontage,
           m.block_id IS NOT NULL AS is_mainline,
           CASE WHEN m.block_id IS NOT NULL THEN ml.highway
                WHEN b.subclass = 'link' AND b.road_class IN ('motorway','trunk') THEN lh.highway
                ELSE f.highway END AS highway,
           CASE
             WHEN m.block_id IS NOT NULL OR f.block_id IS NOT NULL THEN 5
             WHEN b.road_class = 'motorway' THEN 5
             WHEN b.road_class = 'trunk' AND b.subclass = 'link' AND lh.highway IS NOT NULL THEN 5
             WHEN b.road_class IN ('trunk', 'primary') THEN 4
             WHEN b.road_class = 'secondary' THEN 3
             WHEN b.road_class = 'tertiary' THEN 2
             WHEN b.segment_id IN (SELECT id FROM boulevard_seg) OR b.block_id IN (SELECT block_id FROM boulevard_list) THEN 2
             ELSE 1 END AS crit_rank,
           b.segment_id IN (SELECT id FROM boulevard_seg) OR b.block_id IN (SELECT block_id FROM boulevard_list) AS is_boulevard,
           b.geometry, b.geom_ft
    FROM blocks0 b LEFT JOIN frontage f USING (block_id) LEFT JOIN mainline m USING (block_id)
    LEFT JOIN ml USING (block_id) LEFT JOIN link_hw lh USING (block_id)
    """)
    con.execute("""
    ALTER TABLE blocks ADD COLUMN crit_label VARCHAR;
    UPDATE blocks SET crit_label = CASE WHEN crit_rank = 2 AND is_boulevard THEN 'Boulevard'
        ELSE ['Residential','Tertiary','Secondary','Primary','Freeway access'][crit_rank] END;
    -- freeway entries (route targets): ramps (motorway/trunk links whose link chain touches a freeway
    -- mainline) and frontage roads. Mainline lanes are not entries; HOV/HOT ramps excluded.
    ALTER TABLE blocks ADD COLUMN is_target BOOLEAN;
    UPDATE blocks SET is_target = NOT is_hov AND highway IS NOT NULL AND NOT is_mainline
        AND ((road_class IN ('motorway','trunk') AND subclass = 'link') OR is_frontage);
    """)
    log.info("  freeway mainline blocks: %d; labels: %s", con.execute("SELECT count(*) FROM ml").fetchone()[0],
             con.execute("SELECT list(highway || ' ' || n) FROM (SELECT highway, count(*) n FROM ml GROUP BY 1 ORDER BY 2 DESC LIMIT 40)").fetchone()[0])
    log.info("  frontage blocks: %d; by name (top): %s", con.execute("SELECT count(*) FROM frontage").fetchone()[0],
             con.execute("""SELECT list(name || ' ' || n) FROM (SELECT b.name, count(*) n FROM frontage JOIN blocks0 b USING (block_id)
                            GROUP BY 1 ORDER BY 2 DESC LIMIT 40)""").fetchone()[0])
    # scored = the block touches the scoring extent (city with enclaves + 1.5 km; pilot: the bbox).
    # Hazards are computed and percentiles ranked over scored blocks only; others are routing-only.
    extent_sql(con)
    con.execute("""ALTER TABLE blocks ADD COLUMN scored BOOLEAN;
                   UPDATE blocks SET scored = ST_Intersects(geometry, (SELECT g FROM scoring_ext));""")
    if EXTENT == "pilot":  # pilot: every block in the download, as before
        con.execute("UPDATE blocks SET scored = true")
    log.info("  scored blocks (in the scoring extent): %d of %d", *con.execute(
        "SELECT sum(scored::INT), count(*) FROM blocks").fetchone())
    out = SILVER / "blocks.parquet"
    con.execute(f"COPY (SELECT * EXCLUDE (geom_ft) FROM blocks ORDER BY block_id) TO '{out}' (FORMAT parquet)")
    log.info("  boulevards (divided residential streets): %s", con.execute(
        "SELECT name, count(*) FROM blocks WHERE is_boulevard GROUP BY 1 ORDER BY 2 DESC").fetchall())
    log.info("  blocks < 50 ft: %.1f%%", con.execute("SELECT 100*avg((length_ft < 50)::INT) FROM blocks").fetchone()[0])
    for r in con.execute("""SELECT crit_rank, crit_label, count(*), round(sum(length_ft)/5280,1) AS miles,
                            sum(is_target::INT) FROM blocks GROUP BY ALL ORDER BY 1""").fetchall():
        log.info("  crit %s %-14s blocks=%6d miles=%7.1f targets=%d", *r)
    log.info("blocks: %d -> %s", con.execute("SELECT count(*) FROM blocks").fetchone()[0], out.name)


def _clean_labels(con) -> None:
    """Make mainline labels consistent per corridor (D170, D171), in table `ml` (column highway).

    1. Corridor: mainline blocks whose names share a stem ("Sam Houston" for Sam Houston Tollway and
       Sam Houston Parkway) take the corridor's preferred route label (label_rank, then length), so
       the same road is not "Sam Houston Tollway on-ramp" in one place and "Beltway 8 feeder" next door.
       Interstate/US labels are never replaced.
    2. Mainline pieces without a route ref (labelled by their own name or 'freeway', e.g. the South
       Post Oak Road stub) take the label of the referenced mainline they connect to through ramps
       and other unreferenced pieces (most touching blocks, then label_rank).
    """
    import pandas as pd
    ml = con.execute("""SELECT block_id, from_node, to_node, highway, from_ref, mstems, ST_Length(geom_ft) AS len
                        FROM ml ORDER BY block_id""").df()
    # 1. corridors: stems that occur together in one block's name/route names are one corridor
    #    ("Tomball Tollway" with route "249 Tollway" links Tomball and 249)
    sp: dict = {}

    def sfind(x):
        while sp.setdefault(x, x) != x:
            sp[x] = sp[sp[x]]
            x = sp[x]
        return x
    for st in ml.mstems:
        st = list(st) if st is not None else []
        for x in st[1:]:
            ra, rb = sfind(st[0]), sfind(x)
            if ra != rb:
                sp[max(ra, rb)] = min(ra, rb)
        if st:
            sfind(st[0])
    members: dict = {}
    for x in sorted(sp):
        members.setdefault(sfind(x), []).append(x)
    ml["mstems"] = [sorted({m for x in (st if st is not None else []) for m in members[sfind(x)]})
                    for st in ml.mstems]
    tot: dict = {}
    for hw, st, ln, ref in zip(ml.highway, ml.mstems, ml.len, ml.from_ref):
        if not ref:
            continue
        for stem in st:
            tot.setdefault(stem, {}).setdefault(hw, 0.0)
            tot[stem][hw] += ln
    canon = {stem: min(d, key=lambda h: (label_rank(h), -d[h], h)) for stem, d in tot.items()}
    new = []
    for hw, st, ref in zip(ml.highway, ml.mstems, ml.from_ref):
        if ref and label_rank(hw) > 2:
            # the corridor's label wins over a worse-or-equal one ("Fort Bend Toll Road" and "Fort Bend
            # Parkway Toll Road" are one road, D179); Interstate/US labels stay as they are
            cands = [canon[x] for x in st if x in canon and label_rank(canon[x]) <= label_rank(hw)]
            if cands:
                hw = min(cands, key=lambda h: (label_rank(h), h))
        new.append(hw)
    changed = int((ml.highway != pd.Series(new)).sum())
    ml["highway"] = new
    # 2. unreferenced pieces: union-find over links + unreferenced mainline blocks
    links = con.execute("""SELECT from_node, to_node FROM blocks0
                           WHERE road_class IN ('motorway','trunk') AND subclass = 'link' AND NOT is_hov
                           ORDER BY block_id""").fetchall()
    parent: dict = {}

    def find(x):
        while parent.setdefault(x, x) != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)
    for a, b in links:
        union(a, b)
    unref = ~ml.from_ref
    for a, b in zip(ml.from_node[unref], ml.to_node[unref]):
        union(a, b)
    touch: dict = {}
    for a, b, hw in zip(ml.from_node[~unref], ml.to_node[~unref], ml.highway[~unref]):
        for n in (a, b):
            if n in parent:
                c = touch.setdefault(find(n), {})
                c[hw] = c.get(hw, 0) + 1
    fixed = 0
    hws = list(ml.highway)
    for i in ml.index[unref]:
        c = touch.get(find(ml.from_node[i]))
        if c:
            hws[i] = min(c, key=lambda h: (-c[h], label_rank(h), h))
            fixed += 1
    ml["highway"] = hws
    con.register("ml_hw", ml[["block_id", "highway", "mstems"]])
    con.execute("UPDATE ml SET highway = h.highway, mstems = h.mstems FROM ml_hw h WHERE ml.block_id = h.block_id")
    con.unregister("ml_hw")
    log.info("  mainline labels: %d relabelled to their corridor's label; %d unreferenced pieces labelled "
             "from the freeway they connect to", changed, fixed)


def _ramp_labels(con, max_labels: int = 2) -> None:
    """Label each ramp by the freeway it leads ONTO (D180), in table link_hw (column highway).

    From each link block, follow the link chain in travel direction to the first mainline carriageway
    it merges into (a mainline block whose travel starts at the chain's node); labels found at the
    smallest depth, best label_rank first, at most `max_labels`. Ramps whose chain reaches no mainline
    start (off-ramps, odd geometry) keep the labels of the mainlines their link component touches,
    best first, also capped. So the downtown interchange ramps read "I-45 on-ramp" instead of
    "I-45 / I-69/US-59 / SH-288 / Spur 5 on-ramp".
    """
    import pandas as pd
    links = con.execute("""SELECT b.block_id, b.from_node, b.to_node, b.fwd_ok, b.bwd_ok FROM blocks0 b
                           JOIN link_hw USING (block_id) ORDER BY b.block_id""").fetchall()
    starts: dict = {}
    for fn, tn, fwd, bwd, hw in con.execute("SELECT from_node, to_node, fwd_ok, bwd_ok, highway FROM ml ORDER BY block_id").fetchall():
        if fwd:
            starts.setdefault(fn, set()).add(hw)
        if bwd:
            starts.setdefault(tn, set()).add(hw)
    out_of: dict = {}   # node -> exit nodes of link blocks entered there
    dirs: dict = {}
    for bid, fn, tn, fwd, bwd in links:
        d = ([(fn, tn)] if fwd else []) + ([(tn, fn)] if bwd else [])
        dirs[bid] = d
        for a, b in d:
            out_of.setdefault(a, []).append(b)
    old = dict(con.execute("SELECT block_id, highway FROM link_hw").fetchall())

    def best(labels):
        return sorted(set(labels), key=lambda h: (label_rank(h), h))[:max_labels]
    rows = []
    for bid, *_ in links:
        frontier, seen, found = [b for _, b in dirs[bid]], set(), []
        for _depth in range(40):
            found = [h for n in frontier for h in starts.get(n, ())]
            if found or not frontier:
                break
            seen.update(frontier)
            frontier = sorted({b for n in frontier for b in out_of.get(n, []) if b not in seen})
        parts = [p for h in found for p in h.split(";")] if found else old[bid].split(";")
        rows.append((bid, ";".join(best(parts))))
    con.register("ramp_df", pd.DataFrame(rows, columns=["block_id", "highway"]))
    con.execute("UPDATE link_hw SET highway = r.highway FROM ramp_df r WHERE link_hw.block_id = r.block_id")
    con.unregister("ramp_df")
    n_onto = sum(1 for b, h in rows if h != ";".join(best(old[b].split(";"))))
    log.info("  ramp labels: %d link blocks, %d labelled by the freeway they lead onto (differs from the "
             "component's labels)", len(rows), n_onto)
