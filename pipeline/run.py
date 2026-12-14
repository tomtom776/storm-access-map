"""Run the whole pipeline: bronze -> silver -> gold (contract v2) -> self-check.

    uv run python -m pipeline.run [--extent city|pilot] [--area "Lindale Park"] [--refresh]
                                  [--skip-bronze] [--from STEP] [--mapillary PATH]

--extent city (default): all of the City of Houston; gold goes to web/data/.
--extent pilot: the original Lindale Park build (bbox around the civic club); gold goes to
data/gold/pilot/ so it can be compared with the city build without touching the site.
Bronze downloads are cached in data/bronze/<extent>/ and skipped when the file exists (unless
--refresh). Silver and gold are always rebuilt (deterministic). Times per step are printed.
"""
from __future__ import annotations

import argparse
import importlib
import os
import time
from pathlib import Path

STEPS = ["bronze-overture", "bronze-sources", "blocks", "trees", "poles", "exposure", "routes", "gold", "check"]


def main(argv=None) -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--extent", choices=["city", "pilot"], default="city")
    p.add_argument("--area", default="Lindale Park", help="pilot civic club name (pilot extent only)")
    p.add_argument("--refresh", action="store_true", help="re-download bronze sources")
    p.add_argument("--mapillary", type=Path, default=None,
                   help="Mapillary poles GeoParquet (default: datasets/houston_utility_poles_15m.parquet, "
                        "made by pipeline/pull_houston_utility_poles.py)")
    p.add_argument("--skip-bronze", action="store_true", help="use bronze files as they are")
    p.add_argument("--from", dest="start", choices=STEPS, default=None, help="start at this step")
    a = p.parse_args(argv)
    os.environ["STORM_EXTENT"] = a.extent  # read by pipeline.common at import time
    common = importlib.import_module("pipeline.common")
    common.setup_logging()
    from . import (bronze_overture, bronze_sources, gold, report, silver_blocks, silver_exposure,
                   silver_poles, silver_routes, silver_trees)
    common.ensure_dirs()
    steps = [
        ("bronze-overture", lambda: bronze_overture.run(a.refresh)),
        ("bronze-sources", lambda: bronze_sources.run(a.refresh)),
        ("blocks", silver_blocks.run),
        ("trees", silver_trees.run),
        ("poles", lambda: silver_poles.run(a.mapillary)),
        ("exposure", silver_exposure.run),
        ("routes", lambda: silver_routes.run(a.area)),
        ("gold", lambda: gold.run(a.area)),
        ("check", lambda: report.run(a.area)),
    ]
    if a.skip_bronze:
        steps = steps[2:]
    if a.start:
        steps = steps[[n for n, _ in steps].index(a.start):]
    common.log.info("extent %s: bronze %s, silver %s, gold %s", a.extent, common.BRONZE.relative_to(common.ROOT),
                    common.SILVER.relative_to(common.ROOT), common.GOLD.relative_to(common.ROOT))
    times = []
    for name, fn in steps:
        t = time.time()
        common.log.info("=== %s", name)
        fn()
        times.append((name, time.time() - t))
        common.log.info("=== %s done in %.1fs", name, times[-1][1])
    common.log.info("step times: %s", ", ".join(f"{n} {s:.0f}s" for n, s in times))


if __name__ == "__main__":
    main()
