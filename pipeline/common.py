"""Shared config and helpers for the storm-access-map pipeline."""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"

# Extent: "city" (default, all of the City of Houston) or "pilot" (Lindale Park, the original build).
# Set by `pipeline.run --extent` through the STORM_EXTENT environment variable before the step
# modules are imported. Each extent has its own bronze/silver folders so both stay runnable.
EXTENT = os.environ.get("STORM_EXTENT", "city")
if EXTENT not in ("city", "pilot"):
    raise SystemExit(f"STORM_EXTENT must be city or pilot, not {EXTENT!r}")
BRONZE = DATA / "bronze" / EXTENT
SILVER = DATA / "silver" / EXTENT
WEB_DATA = ROOT / "web" / "data"
WEB_PRIVATE = ROOT / "web" / "private"
# Gold v2 output: the city build is the site (web/data/); a pilot build goes to data/gold/pilot/
# so it never overwrites the published files.
GOLD = WEB_DATA if EXTENT == "city" else DATA / "gold" / "pilot"

OVERTURE_RELEASE = "2026-11-18.0"
OVERTURE_S3 = f"s3://overturemaps-us-west-2/release/{OVERTURE_RELEASE}"

# Pilot area (civic club name as in COH_Civic_Clubs_view.CivicName, matched case-insensitively)
DEFAULT_AREA = "Lindale Park"

# City of Houston = union of the 88 COH super neighborhoods; its bbox (computed from
# coh_super_neighborhoods.parquet, 2026-12-13) is W-95.7712 S29.5234 E-95.0753 N30.1107.
CITY_BBOX = (-95.7712, 29.5234, -95.0753, 30.1107)
if EXTENT == "city":
    # Network / download bbox = city bbox + ~10 km (0.104 deg lon, 0.090 deg lat at 29.8 N), so
    # homes at the city edge can reach a freeway entry outside it (the SH-99 Grand Parkway ramps
    # north-east of Lake Houston, ~1 km beyond the old +3 km box). report.py proves the box is
    # wide enough: no home's route takes longer than driving to the box edge at the top speed
    # (DECISIONS D172).
    BBOX = (-95.875, 29.433, -94.971, 30.201)
else:
    # Lindale Park is roughly -95.379..-95.352, 29.803..29.820; this box adds ~2-3 km so the graph
    # reaches the I-45, IH-610, US-59/I-69 and I-10 ramps and frontage roads around it.
    BBOX = (-95.405, 29.772, -95.325, 29.845)
# Hazards (flood, canopy) and scoring cover the city polygon with its holes (enclaves such as
# Bellaire, West University Place) filled, plus this buffer; in the pilot, the whole BBOX.
SCORING_BUFFER_FT = 4921.0   # 1.5 km

# Places (gas, supermarkets) are pulled from a wider box (~5 km more on each side) because
# full-size supermarkets are farther apart than corner stores.
PLACES_BBOX = (BBOX[0] - 0.05, BBOX[1] - 0.045, BBOX[2] + 0.05, BBOX[3] + 0.045)

# Thomas's call (2026-12-13): MAAPNext flood zone polygons are published on the site while HCFCD
# terms are pending. False moves flood.pmtiles back to web/private/ (never public).
PUBLISH_FLOOD_POLYGONS = True

# Local projected CRS in feet: NAD83 / Texas South Central (ftUS)
CRS_FT = "EPSG:2278"

# Scoring parameters (see docs/DECISIONS.md)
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
    # Citywide joins outgrow RAM on a 15 GB machine shared with other jobs: cap DuckDB and let it spill.
    con.execute(f"SET memory_limit = '{os.environ.get('STORM_DUCKDB_MEM', '7GB')}'")
    (ROOT / 'data' / 'tmp' / 'duckdb').mkdir(parents=True, exist_ok=True)
    con.execute(f"SET temp_directory = '{ROOT / 'data' / 'tmp' / 'duckdb'}'")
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
    for d in (BRONZE, SILVER, GOLD, WEB_PRIVATE):
        d.mkdir(parents=True, exist_ok=True)


def need(path: Path, refresh: bool) -> bool:
    """True if the bronze file must be (re)downloaded."""
    if path.exists() and not refresh:
        log.info("cached: %s", path.relative_to(ROOT))
        return False
    return True


def extent_sql(con) -> None:
    """Create tables `city` (homes extent, WGS84) and `scoring_ext` (hazard + scoring extent, WGS84).

    city: union of the COH super neighborhoods (pilot: unused, homes come from the civic club).
    scoring_ext: city with its holes filled (enclaves like Bellaire and West University Place are
    driven through) buffered by SCORING_BUFFER_FT; in the pilot, the whole BBOX.
    """
    if EXTENT == "pilot":
        con.execute(f"CREATE OR REPLACE TABLE scoring_ext AS SELECT ST_GeomFromText('{bbox_wkt()}') AS g")
        con.execute("CREATE OR REPLACE TABLE city AS SELECT g FROM scoring_ext")
        return
    sn = BRONZE / "coh_super_neighborhoods.parquet"
    con.execute(f"""
    CREATE OR REPLACE TABLE city AS SELECT ST_Union_Agg(geometry::GEOMETRY) AS g FROM '{sn}' WHERE geometry IS NOT NULL;
    CREATE OR REPLACE TABLE scoring_ext AS
    WITH parts AS (SELECT unnest(ST_Dump(ST_Transform(g, 'EPSG:4326', '{CRS_FT}', always_xy := true))).geom AS p FROM city)
    SELECT ST_Transform(ST_Buffer(ST_Union_Agg(ST_MakePolygon(ST_ExteriorRing(p))), {SCORING_BUFFER_FT}, 8),
                        '{CRS_FT}', 'EPSG:4326', always_xy := true) AS g
    FROM parts WHERE ST_GeometryType(p) = 'POLYGON';
    """)


def scoring_extent_shape():
    """The scoring extent as a shapely geometry (WGS84)."""
    import shapely
    con = connect()
    extent_sql(con)
    return shapely.from_wkb(bytes(con.execute("SELECT ST_AsWKB(g) FROM scoring_ext").fetchone()[0]))


# Gold v2 shard grid (docs/contract.md "v2 citywide"): fixed for both extents so cell keys match.
# cell of (lon, lat): cx = floor((lon - GRID_LON0) / GRID_D), cy = floor((lat - GRID_LAT0) / GRID_D),
# key "<cx>_<cy>". 0.025 deg is ~2.4 km east-west by ~2.8 km north-south here.
GRID_LON0, GRID_LAT0, GRID_D = -95.803, 29.496, 0.025
