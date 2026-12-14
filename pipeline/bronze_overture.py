"""Bronze: Overture segments, connectors, addresses, places and infrastructure poles for the bbox
(buildings only for the pilot extent)."""
from __future__ import annotations

import argparse

from .common import BBOX, EXTENT, PLACES_BBOX, BRONZE, OVERTURE_RELEASE, OVERTURE_S3, connect, ensure_dirs, log, need, setup_logging


def _bbox_filter(b=BBOX) -> str:
    w, s, e, n = b
    return f"bbox.xmin <= {e} AND bbox.xmax >= {w} AND bbox.ymin <= {n} AND bbox.ymax >= {s}"


QUERIES = {
    "overture_segments": f"""
        SELECT id, names.primary AS name, subtype, class, subclass, subclass_rules,
               connectors, routes, road_flags, level_rules, access_restrictions,
               sources[1].dataset AS source_dataset, geometry
        FROM read_parquet('{OVERTURE_S3}/theme=transportation/type=segment/*', hive_partitioning=1)
        WHERE {_bbox_filter()} AND subtype = 'road'
    """,
    "overture_connectors": f"""
        SELECT id, geometry
        FROM read_parquet('{OVERTURE_S3}/theme=transportation/type=connector/*', hive_partitioning=1)
        WHERE {_bbox_filter()}
    """,
    "overture_addresses": f"""
        SELECT id, number, street, unit, postcode, postal_city,
               address_levels, sources[1].dataset AS source_dataset, geometry
        FROM read_parquet('{OVERTURE_S3}/theme=addresses/type=address/*', hive_partitioning=1)
        WHERE {_bbox_filter()} AND country = 'US'
    """,
    "overture_poles": f"""
        SELECT id, subtype, class, sources[1].dataset AS source_dataset,
               sources[1].record_id AS record_id, geometry
        FROM read_parquet('{OVERTURE_S3}/theme=base/type=infrastructure/*', hive_partitioning=1)
        WHERE {_bbox_filter()} AND class IN ('utility_pole', 'power_pole')
    """,
    "overture_buildings": f"""
        SELECT id, subtype, class, height, num_floors, geometry
        FROM read_parquet('{OVERTURE_S3}/theme=buildings/type=building/*', hive_partitioning=1)
        WHERE {_bbox_filter()}
    """,
    "overture_places": f"""
        SELECT id, names.primary AS name, taxonomy.primary AS category, basic_category,
               confidence, operating_status, addresses[1].freeform AS address,
               addresses[1].locality AS locality, brand.names.primary AS brand, geometry
        FROM read_parquet('{OVERTURE_S3}/theme=places/type=place/*', hive_partitioning=1)
        WHERE {_bbox_filter(PLACES_BBOX)}
          AND (taxonomy.primary IN ('gas_station', 'truck_gas_station', 'fueling_station', 'supermarket',
                                   'grocery_store', 'food_and_beverage_store', 'discount_store',
                                   'department_store', 'superstore', 'hypermarket', 'specialty_foods_store',
                                   'shopping', 'warehouse_club', 'wholesale_store')
               OR taxonomy.primary LIKE '%grocery_store'
               OR basic_category IN ('gas_station', 'fueling_station'))
    """,
}


def run(refresh: bool = False) -> None:
    ensure_dirs()
    con = None
    for name, sql in QUERIES.items():
        if name == "overture_buildings" and EXTENT == "city":
            continue  # the city build uses the basemap's building layer for 3D (DECISIONS D146)
        out = BRONZE / f"{name}.parquet"
        if not need(out, refresh):
            continue
        con = con or connect(s3=True)
        log.info("Overture %s: %s -> %s", OVERTURE_RELEASE, name, out.name)
        tmp = out.with_suffix(".tmp.parquet")
        con.execute(f"COPY ({sql}) TO '{tmp}' (FORMAT parquet, COMPRESSION zstd)")
        tmp.rename(out)
        n = con.execute(f"SELECT count(*) FROM '{out}'").fetchone()[0]
        log.info("  %s rows", n)


if __name__ == "__main__":
    setup_logging()
    p = argparse.ArgumentParser()
    p.add_argument("--refresh", action="store_true")
    run(p.parse_args().refresh)
