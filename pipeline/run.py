"""Run the whole pipeline: bronze -> silver -> gold -> self-check.

    uv run python -m pipeline.run --area "Lindale Park" [--refresh] [--mapillary PATH]

Bronze downloads are cached in data/bronze/ and skipped when the file exists (unless --refresh).
Silver and gold are always rebuilt (fast, deterministic).
"""
from __future__ import annotations

import argparse
import time
from pathlib import Path

from . import (bronze_overture, bronze_sources, gold, report, silver_blocks, silver_exposure,
               silver_poles, silver_routes, silver_trees)
from .common import DEFAULT_AREA, ensure_dirs, log, setup_logging


def main(argv=None) -> None:
    setup_logging()
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--area", default=DEFAULT_AREA, help="civic club name (pilot area)")
    p.add_argument("--refresh", action="store_true", help="re-download bronze sources")
    p.add_argument("--mapillary", type=Path, default=None,
                   help="GeoParquet from pull_mapillary_poles.py (default: data/bronze/mapillary_poles.parquet if present)")
    p.add_argument("--skip-bronze", action="store_true", help="use bronze files as they are")
    a = p.parse_args(argv)
    ensure_dirs()
    steps = []
    if not a.skip_bronze:
        steps += [("bronze: Overture", lambda: bronze_overture.run(a.refresh)),
                  ("bronze: COH, OSM, canopy, MAAPNext", lambda: bronze_sources.run(a.refresh))]
    steps += [
        ("silver: blocks + road hierarchy", silver_blocks.run),
        ("silver: canopy reach + crowns", silver_trees.run),
        ("silver: poles", lambda: silver_poles.run(a.mapillary)),
        ("silver: exposure + percentiles", silver_exposure.run),
        ("silver: homes + routes", lambda: silver_routes.run(a.area)),
        ("gold: web/data + web/private", lambda: gold.run(a.area)),
        ("self-check", lambda: report.run(a.area)),
    ]
    for name, fn in steps:
        t = time.time()
        log.info("=== %s", name)
        fn()
        log.info("=== %s done in %.1fs", name, time.time() - t)


if __name__ == "__main__":
    main()
