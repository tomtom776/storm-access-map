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
M_TO_FT = 3.280839895


def run() -> None:
    con = connect()
    con.execute("SET preserve_insertion_order = false")
    tr = lambda col: f"ST_Transform({col}, 'EPSG:4326', '{CRS_FT}', always_xy := true)"  # noqa: E731
    con.execute(f"""
    CREATE TABLE b AS SELECT block_id, length_ft, {tr('geometry')} AS g FROM '{SILVER / "blocks.parquet"}';
    CREATE TABLE fz AS
      SELECT zone, weight, CASE zone WHEN 'Extreme' THEN 1 WHEN 'High' THEN 2 WHEN 'Moderate' THEN 3 ELSE 4 END AS prio,
             {tr('geometry')} AS g
      FROM '{BRONZE / "flood_maapnext.parquet"}';
    """)
    # ---- flood: intersection pieces, then exclusive length per zone by priority
    con.execute("""
    CREATE TABLE pieces AS
      SELECT b.block_id, fz.prio, ST_Intersection(b.g, fz.g) AS g
      FROM b JOIN fz ON ST_Intersects(b.g, fz.g);
    -- cumulative union of everything with priority <= k  (k = 1..4)
    CREATE TABLE cum AS
      SELECT p.block_id, k.k, ST_Length(ST_Union_Agg(p.g)) AS len
      FROM pieces p JOIN (SELECT unnest([1,2,3,4]) AS k) k ON p.prio <= k.k
      GROUP BY ALL;
    CREATE TABLE block_flood_zone AS
      SELECT c.block_id, ['Extreme','High','Moderate','Community'][c.k] AS zone,
             greatest(c.len - coalesce(prev.len, 0), 0) AS feet
      FROM cum c LEFT JOIN cum prev ON prev.block_id = c.block_id AND prev.k = c.k - 1;
    DELETE FROM block_flood_zone WHERE feet < 0.01;
    CREATE TABLE flood AS
      SELECT block_id,
             sum(feet * CASE zone WHEN 'Extreme' THEN 3 WHEN 'High' THEN 2 ELSE 1 END) AS wfeet
      FROM block_flood_zone GROUP BY 1;
    """)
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
      SELECT b.block_id, t.tree_id FROM b JOIN t ON ST_DWithin(b.g, t.g, 100.0)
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
      FROM '{SILVER / "blocks.parquet"}' bl
      LEFT JOIN '{SILVER / "block_tree.parquet"}' bt USING (block_id)
      LEFT JOIN flood fl USING (block_id)
      LEFT JOIN poles po USING (block_id)
    ), y AS (
      SELECT *, least(flood_exp, 3.0) AS flood_exp_c,
             100 * percent_rank() OVER (ORDER BY tree_exp) AS tree_pct,
             100 * percent_rank() OVER (ORDER BY least(flood_exp, 3.0)) AS flood_pct,
             100 * percent_rank() OVER (ORDER BY pole_exp) AS pole_pct
      FROM x
    )
    SELECT * EXCLUDE (flood_exp, flood_exp_c), flood_exp_c AS flood_exp,
           {WEIGHTS['tree']} * tree_pct + {WEIGHTS['flood']} * flood_pct + {WEIGHTS['pole']} * pole_pct AS total_pct
    FROM y;
    ALTER TABLE scored ADD COLUMN total_level VARCHAR;
    UPDATE scored SET total_level = CASE WHEN total_pct < {lo} THEN 'low' WHEN total_pct < {hi} THEN 'moderate' ELSE 'high' END;
    """)
    for name in ("block_flood_zone", "block_poles", "block_trees"):
        con.execute(f"COPY {name} TO '{SILVER / (name + '.parquet')}' (FORMAT parquet)")
    con.execute(f"COPY (SELECT * FROM scored ORDER BY block_id) TO '{SILVER / 'blocks_scored.parquet'}' (FORMAT parquet)")
    for f in ("tree_exp", "flood_exp", "pole_exp", "total_pct"):
        r = con.execute(f"SELECT min({f}), median({f}), max({f}), avg(({f} > 0)::INT) FROM scored").fetchone()
        log.info("  %-9s min=%.3f median=%.3f max=%.3f share>0=%.2f", f, *r)
    log.info("  levels: %s", con.execute("SELECT total_level, count(*) FROM scored GROUP BY 1 ORDER BY 1").fetchall())


if __name__ == "__main__":
    from .common import setup_logging
    setup_logging()
    run()
