"""Shared config and helpers for the storm-access-map pipeline."""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
BRONZE = DATA / "bronze"
SILVER = DATA / "silver"
WEB_DATA = ROOT / "web" / "data"
WEB_PRIVATE = ROOT / "web" / "private"

OVERTURE_RELEASE = "2026-11-18.0"
OVERTURE_S3 = f"s3://overturemaps-us-west-2/release/{OVERTURE_RELEASE}"

# Pilot area (civic club name as in COH_Civic_Clubs_view.CivicName, matched case-insensitively)
DEFAULT_AREA = "Lindale Park"

# Download / scoring bbox (WGS84: west, south, east, north). Lindale Park is roughly
# -95.379..-95.352, 29.803..29.820; this box adds ~2-3 km so the graph reaches the
# I-45, IH-610, US-59/I-69 and I-10 ramps and frontage roads around it.
BBOX = (-95.405, 29.772, -95.325, 29.845)

# Places (gas, supermarkets) are pulled from a wider box (~5 km more on each side) because
# full-size supermarkets are farther apart than corner stores.
PLACES_BBOX = (BBOX[0] - 0.05, BBOX[1] - 0.045, BBOX[2] + 0.05, BBOX[3] + 0.045)

# Thomas's call (2026-12-13): MAAPNext flood zone polygons are published on the site while HCFCD
# terms are pending. False moves flood.pmtiles back to web/private/ (never public).
PUBLISH_FLOOD_POLYGONS = True

# Local projected CRS in feet: NAD83 / Texas South Central (ftUS)
CRS_FT = "EPSG:2278"

# Scoring parameters (see DECISIONS.md)
POLE_REACH_FT = 35.0
CORNER_BUMP = 1.25
CORNER_DIST_FT = 50.0          # pole within this distance of an intersection node = corner pole
CANOPY_MIN_HEIGHT_M = 3.0      # canopy cells shorter than this are ignored (shrubs/noise)
LEVEL_CUTS = (40.0, 70.0)      # total_pct < 40 low, < 70 moderate, else high
WEIGHTS = {"tree": 0.45, "flood": 0.45, "pole": 0.10}

FLOOD_CLASSES = {  # MAAPNext raster value -> (zone label, weight)
    2: ("Extreme", 3),
    1: ("High", 2),
    3: ("Moderate", 1),
    4: ("Community", 1),
}

log = logging.getLogger("pipeline")


def setup_logging() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        datefmt="%H:%M:%S")


def _ext_path(name: str) -> str:
    import importlib
    mod = importlib.import_module(f"duckdb_extension_{name}")
    base = Path(mod.__file__).parent
    found = list(base.rglob(f"{name}.duckdb_extension"))
    if not found:
        raise RuntimeError(f"{name}.duckdb_extension not found under {base}")
    return str(found[0])


def connect(s3: bool = False, db: str = ":memory:") -> duckdb.DuckDBPyConnection:
    """DuckDB connection with spatial (and optionally httpfs + anonymous S3) loaded."""
    con = duckdb.connect(db)
    for ext in ["spatial"] + (["httpfs"] if s3 else []):
        try:
            con.execute(f"LOAD {ext}")
        except duckdb.Error:
            con.execute(f"INSTALL '{_ext_path(ext)}'")
            con.execute(f"LOAD {ext}")
    con.execute("SET geometry_always_xy = true")  # lon/lat axis order everywhere
    if s3:
        # Anonymous read: the container has unrelated AWS creds in env that break public reads.
        con.execute("CREATE OR REPLACE SECRET anon (TYPE s3, KEY_ID '', SECRET '', REGION 'us-west-2')")
        con.execute("SET s3_region='us-west-2'")
    return con


def bbox_wkt(b=BBOX) -> str:
    w, s, e, n = b
    return f"POLYGON(({w} {s},{e} {s},{e} {n},{w} {n},{w} {s}))"


def write_json(path: Path, obj, indent=None, sort_keys=False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as f:
        json.dump(obj, f, indent=indent, separators=(",", ":") if indent is None else None, sort_keys=sort_keys)


def ensure_dirs() -> None:
    for d in (BRONZE, SILVER, WEB_DATA, WEB_PRIVATE):
        d.mkdir(parents=True, exist_ok=True)


def need(path: Path, refresh: bool) -> bool:
    """True if the bronze file must be (re)downloaded."""
    if path.exists() and not refresh:
        log.info("cached: %s", path.relative_to(ROOT))
        return False
    return True
