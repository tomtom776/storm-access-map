"""Silver step 4: per-block exposure factors, percentiles and total score (DuckDB spatial SQL).

- flood_exp: weighted share of block length by MAAPNext zone, max weight where zones overlap
  (Extreme 3, High 2, Moderate 1, Community 1) -> 0..3
- tree_exp : canopy cells (>= min height) whose height reaches the block, per 100 ft
- pole_exp : poles within POLE_REACH_FT, corner poles x CORNER_BUMP, per 100 ft
- *_pct    : percent_rank * 100 over all blocks in the scored extent (the whole bronze bbox)
- total_pct = 0.45 tree_pct + 0.45 flood_pct + 0.10 pole_pct; level by LEVEL_CUTS

Per-100-ft rates use max(length_ft, MIN_RATE_LEN_FT) so 3-ft slivers between two connectors
cannot explode the rate.

Outputs: data/silver/blocks_scored.parquet, block_flood_zone.parquet (block x zone feet,
exclusive by priority), block_trees.parquet (block x countable tree), block_poles.parquet
"""
from __future__ import annotations

from .common import (BRONZE, CORNER_BUMP, CRS_FT, LEVEL_CUTS, POLE_REACH_FT, SILVER, WEIGHTS,
                     connect, log)

MIN_RATE_LEN_FT = 50.0
TREE_PREFILTER_FT = 150.0  # countable trees: search radius before the height test (taller than any crown here)
M_TO_FT = 3.280839895


def run() -> None:
    con = connect()
    con.execute("SET preserve_insertion_order = false")
    # city flood polygons come in disjoint 4 km chunks (bronze_sources.pull_flood_city): overlaps
    # can only occur within a chunk. The pilot file has no chunk column (one chunk).
    cols = [r[0] for r in con.execute(f"DESCRIBE SELECT * FROM '{BRONZE / 'flood_maapnext.parquet'}'").fetchall()]
    chunk = "chunk" if "chunk" in cols else "0"
    tr = lambda col: f"ST_Transform({col}, 'EPSG:4326', '{CRS_FT}', always_xy := true)"  # noqa: E731
    con.execute(f"""
    CREATE TABLE b AS SELECT block_id, length_ft, {tr('geometry')} AS g FROM '{SILVER / "blocks.parquet"}' WHERE scored;
    CREATE TABLE fz AS
      SELECT zone, weight, CASE zone WHEN 'Extreme' THEN 1 WHEN 'High' THEN 2 WHEN 'Moderate' THEN 3 ELSE 4 END AS prio,
             {chunk} AS chunk, {tr('geometry')} AS g
      FROM '{BRONZE / "flood_maapnext.parquet"}';
    """)
    # ---- flood: make the zones mutually exclusive FIRST (polygon priority = max weight wins:
    # Extreme > High > Moderate > Community; within a zone, earlier polygon wins), then intersect.
    # Each piece of a block then belongs to exactly one zone, so zone feet never exceed length.
    con.execute("""
    CREATE TABLE fz2 AS SELECT row_number() OVER (ORDER BY prio, ST_Area(g) DESC, ST_XMin(g), ST_YMin(g)) AS ord, * FROM fz;
    CREATE TABLE fx (ord BIGINT, zone VARCHAR, weight DOUBLE, prio INTEGER, g GEOMETRY);
    """)
    # one chunk at a time: the citywide self-join in one statement ran out of memory (D143)
    for (c,) in con.execute("SELECT DISTINCT chunk FROM fz2 ORDER BY 1").fetchall():
        con.execute(f"""
        CREATE OR REPLACE TEMP TABLE fc AS SELECT * FROM fz2 WHERE chunk = {c};
        CREATE OR REPLACE TEMP TABLE ovl AS
          SELECT a.ord, b.g FROM fc a JOIN fc b ON ST_Intersects(a.g, b.g) WHERE b.ord < a.ord;
        INSERT INTO fx
          SELECT a.ord, a.zone, a.weight, a.prio,
                 CASE WHEN count(o.ord) = 0 THEN any_value(a.g)
                      ELSE ST_Difference(any_value(a.g), ST_Union_Agg(o.g)) END AS g
          FROM fc a LEFT JOIN ovl o ON o.ord = a.ord
          GROUP BY a.ord, a.zone, a.weight, a.prio;
        """)
    con.execute("""
    DELETE FROM fx WHERE ST_IsEmpty(g);
    CREATE TABLE pieces_g AS
      SELECT b.block_id, fx.zone, fx.weight, ST_Intersection(b.g, fx.g) AS g
      FROM b JOIN fx ON ST_Intersects(b.g, fx.g);
    CREATE TABLE pieces AS SELECT block_id, zone, weight, ST_Length(g) AS feet FROM pieces_g;
    CREATE TABLE block_flood_zone AS
      SELECT p.block_id, p.zone, sum(p.feet) AS feet
      FROM pieces p JOIN b USING (block_id) GROUP BY 1, 2 HAVING sum(p.feet) >= 0.01;
    CREATE TABLE flood AS
      SELECT block_id,
             sum(feet * CASE zone WHEN 'Extreme' THEN 3 WHEN 'High' THEN 2 ELSE 1 END) AS wfeet,
             sum(feet) AS flood_feet
      FROM block_flood_zone GROUP BY 1;
    """)
    over = con.execute("""SELECT count(*), max(f.flood_feet - b.length_ft) FROM flood f JOIN b USING (block_id)
                          WHERE f.flood_feet > b.length_ft + 1e-6""").fetchone()
    log.info("  flood check: blocks with zone feet > length: %d (max excess %s)", *over)
    con.execute(f"COPY (SELECT zone, weight, ST_Transform(g, '{CRS_FT}', 'EPSG:4326', always_xy := true) AS geometry FROM fx) "
                f"TO '{SILVER / 'flood_exclusive.parquet'}' (FORMAT parquet)")
    # ---- poles within reach
    con.execute(f"""
    CREATE TABLE p AS SELECT pole_id, corner, {tr('geometry')} AS g FROM '{SILVER / "poles.parquet"}';
    CREATE TABLE block_poles AS
      SELECT b.block_id, p.pole_id, p.corner FROM b JOIN p ON ST_DWithin(b.g, p.g, {POLE_REACH_FT});
    CREATE TABLE poles AS
      SELECT block_id, count(*) AS n_poles, sum(CASE WHEN corner THEN {CORNER_BUMP} ELSE 1 END) AS wpoles
      FROM block_poles GROUP BY 1;
    """)
    # ---- countable trees whose height reaches the block (for route counts)
    con.execute(f"""
    CREATE TABLE t AS SELECT tree_id, height_m * {M_TO_FT} AS h_ft, {tr('geometry')} AS g FROM '{SILVER / "trees.parquet"}';
    CREATE TABLE block_trees AS
      SELECT b.block_id, t.tree_id FROM b JOIN t ON ST_DWithin(b.g, t.g, {TREE_PREFILTER_FT})
      WHERE ST_Distance(b.g, t.g) <= t.h_ft;
    """)
    # ---- assemble + percentiles
    lo, hi = LEVEL_CUTS
    con.execute(f"""
    CREATE TABLE scored AS
    WITH x AS (
      SELECT bl.*, coalesce(bt.tree_cells, 0) AS tree_cells, coalesce(po.n_poles, 0) AS n_poles,
             coalesce(bt.tree_cells, 0) * 100.0 / greatest(bl.length_ft, {MIN_RATE_LEN_FT}) AS tree_exp,
             coalesce(fl.wfeet, 0) / bl.length_ft AS flood_exp,
             coalesce(po.wpoles, 0) * 100.0 / greatest(bl.length_ft, {MIN_RATE_LEN_FT}) AS pole_exp,
             (SELECT count(*) FROM block_trees k WHERE k.block_id = bl.block_id) AS n_trees
      FROM (SELECT * FROM '{SILVER / "blocks.parquet"}' WHERE scored) bl
      LEFT JOIN '{SILVER / "block_tree.parquet"}' bt USING (block_id)
      LEFT JOIN flood fl USING (block_id)
      LEFT JOIN poles po USING (block_id)
    ), y AS (
      SELECT *, round(least(flood_exp, 3.0), 4) AS flood_exp_c,
             -- rank on values rounded to 4 decimals so float noise cannot split ties
             100 * percent_rank() OVER (ORDER BY round(tree_exp, 4)) AS tree_pct,
             100 * percent_rank() OVER (ORDER BY round(least(flood_exp, 3.0), 4)) AS flood_pct,
             100 * percent_rank() OVER (ORDER BY round(pole_exp, 4)) AS pole_pct
      FROM x
    )
    SELECT * EXCLUDE (flood_exp, flood_exp_c), flood_exp_c AS flood_exp,
           -- stored at 1 decimal (as published) so the level always agrees with the shown total (D182)
           round({WEIGHTS['tree']} * tree_pct + {WEIGHTS['flood']} * flood_pct + {WEIGHTS['pole']} * pole_pct, 1) AS total_pct
    FROM y;
    -- routing-only blocks outside the scoring extent: no hazard numbers (NULL)
    INSERT INTO scored BY NAME SELECT * FROM '{SILVER / "blocks.parquet"}' WHERE NOT scored;
    ALTER TABLE scored ADD COLUMN total_level VARCHAR;
    UPDATE scored SET total_level = CASE WHEN total_pct IS NULL THEN NULL WHEN total_pct < {lo} THEN 'low' WHEN total_pct < {hi} THEN 'moderate' ELSE 'high' END;
    """)
    # street pieces by exclusive flood zone (lines only; for the map's flood step)
    con.execute(f"""
    COPY (
      SELECT block_id, zone, ST_Transform(ST_LineMerge(ST_Union_Agg(ST_CollectionExtract(g, 2))), '{CRS_FT}', 'EPSG:4326', always_xy := true) AS geometry
      FROM pieces_g WHERE ST_Length(g) >= 0.5 GROUP BY block_id, zone ORDER BY block_id, zone
    ) TO '{SILVER / 'flood_pieces.parquet'}' (FORMAT parquet)""")
    # flood intervals along each block: [t0, t1] fractions of its length (start = from_node end) per zone
    con.execute(f"""
    COPY (
      WITH parts AS (SELECT block_id, zone, unnest(ST_Dump(ST_CollectionExtract(g, 2))).geom AS p FROM pieces_g)
      SELECT parts.block_id, parts.zone,
             least(ST_LineLocatePoint(b.g, ST_StartPoint(p)), ST_LineLocatePoint(b.g, ST_EndPoint(p))) AS t0,
             greatest(ST_LineLocatePoint(b.g, ST_StartPoint(p)), ST_LineLocatePoint(b.g, ST_EndPoint(p))) AS t1,
             ST_Length(p) AS feet
      FROM parts JOIN b USING (block_id) WHERE ST_Length(p) > 0
      ORDER BY 1, 3, 2
    ) TO '{SILVER / 'block_flood_iv.parquet'}' (FORMAT parquet)""")
    for name in ("block_flood_zone", "block_poles", "block_trees"):
        con.execute(f"COPY {name} TO '{SILVER / (name + '.parquet')}' (FORMAT parquet)")
    con.execute(f"COPY (SELECT * FROM scored ORDER BY block_id) TO '{SILVER / 'blocks_scored.parquet'}' (FORMAT parquet)")
    for f in ("tree_exp", "flood_exp", "pole_exp", "total_pct"):
        r = con.execute(f"SELECT min({f}), median({f}), max({f}), avg(({f} > 0)::INT) FROM scored WHERE scored").fetchone()
        log.info("  %-9s min=%.3f median=%.3f max=%.3f share>0=%.2f", f, *r)
    log.info("  levels: %s", con.execute("SELECT total_level, count(*) FROM scored WHERE scored GROUP BY 1 ORDER BY 1").fetchall())


if __name__ == "__main__":
    from .common import setup_logging
    setup_logging()
    run()
