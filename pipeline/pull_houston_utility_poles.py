# /// script
# requires-python = ">=3.10"
# dependencies = ["geopandas>=1.0", "mapbox-vector-tile", "mercantile", "numpy", "pyarrow", "requests", "shapely>=2"]
# ///
"""Pull Mapillary utility poles for every Houston Super Neighborhood and merge duplicates.

Boundaries come from the City of Houston (COH_Super_Neighborhoods_view).
Needs a Mapillary client token in the MAPILLARY_TOKEN environment variable.

    uv run --script pipeline/pull_houston_utility_poles.py

Outputs (EPSG:4326) in datasets/:
    houston_super_neighborhoods.parquet        boundaries
    houston_utility_poles_15m.parquet          duplicates within 15 m merged
    houston_utility_poles_raw.parquet          every detection (gitignored)
"""
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import geopandas as gpd
import mapbox_vector_tile
import mercantile
import numpy as np
import requests
from shapely.geometry import Point, box

TILE_URL = "https://tiles.mapillary.com/maps/vtp/mly_map_feature_point/2/{z}/{x}/{y}"
ZOOM = 14  # map feature points are served at z14
OUT = Path(__file__).resolve().parents[1] / "datasets"
BOUNDARY_URL = ("https://services.arcgis.com/NummVBqZSIJKUeVR/arcgis/rest/services/"
                "COH_Super_Neighborhoods_view/FeatureServer/3/query")
VALUE = "object--support--utility-pole"
TOLERANCE = 15  # meters


def decode_tile(content, tile):
    """Return (props, lon, lat) for each point feature in a z14 tile."""
    layers = mapbox_vector_tile.decode(content, default_options={"y_coord_down": True})
    bounds = mercantile.xy_bounds(tile)  # web mercator meters
    out = []
    for layer in layers.values():
        extent = layer.get("extent", 4096)
        for f in layer["features"]:
            geom = f["geometry"]
            if geom["type"] != "Point":
                continue
            px, py = geom["coordinates"]
            mx = bounds.left + px / extent * (bounds.right - bounds.left)
            my = bounds.top - py / extent * (bounds.top - bounds.bottom)
            lon, lat = mercantile.lnglat(mx, my)
            out.append((f["properties"], lon, lat))
    return out


def load_boundaries():
    path = OUT / "houston_super_neighborhoods.parquet"
    if not path.exists():
        r = requests.get(BOUNDARY_URL, timeout=120, params={
            "where": "1=1", "outFields": "*", "outSR": 4326, "f": "geojson"})
        r.raise_for_status()
        data = r.json()
        if data.get("properties", {}).get("exceededTransferLimit"):
            sys.exit("Boundary service returned only part of the layer.")
        gpd.GeoDataFrame.from_features(data["features"], crs=4326).to_parquet(path)
    return gpd.read_parquet(path)


def fetch(tile, token):
    """Return (rows, error) for one tile."""
    url = TILE_URL.format(z=tile.z, x=tile.x, y=tile.y)
    error = None
    for attempt in range(5):
        try:
            r = requests.get(url, params={"access_token": token}, timeout=60)
        except requests.RequestException as exc:
            error = type(exc).__name__  # the message would include the token
        else:
            if r.status_code == 204 or (r.status_code == 200 and not r.content):
                return [], None
            if r.status_code == 200:
                return [{
                    "id": str(p.get("id")),
                    "value": p.get("value"),
                    "first_seen": p.get("first_seen_at"),
                    "last_seen": p.get("last_seen_at"),
                    "geometry": Point(lon, lat),
                } for p, lon, lat in decode_tile(r.content, tile) if p.get("value") == VALUE], None
            error = f"HTTP {r.status_code}"
            if r.status_code < 500 and r.status_code != 429:
                break
        time.sleep(2 ** attempt)
    return [], error


def merge_close(poles, tolerance):
    """Keep the most recently seen pole, drop others within `tolerance` meters, repeat."""
    meters = poles.to_crs(poles.estimate_utm_crs()).geometry
    near = meters.sindex.query(meters, predicate="dwithin", distance=tolerance)
    neighbors = [[] for _ in range(len(poles))]
    for i, j in zip(*near):
        neighbors[i].append(j)
    free = np.ones(len(poles), bool)
    keep = np.zeros(len(poles), bool)
    seen = poles["last_seen"].fillna(poles["last_seen"].min()).values
    for i in np.argsort(seen, kind="stable")[::-1]:
        if free[i]:
            keep[i] = True
            free[neighbors[i]] = False
    return poles[keep]


def main():
    token = os.environ.get("MAPILLARY_TOKEN")
    if not token:
        sys.exit("Set the MAPILLARY_TOKEN environment variable first.")

    OUT.mkdir(exist_ok=True)
    hoods = load_boundaries()
    area = hoods.union_all()
    tiles = [t for t in mercantile.tiles(*area.bounds, ZOOM)
             if area.intersects(box(*mercantile.bounds(t)))]
    print(f"{len(hoods)} super neighborhoods, {len(tiles)} tiles")

    rows, failed = [], []
    with ThreadPoolExecutor(8) as pool:
        results = pool.map(lambda t: fetch(t, token), tiles)
        for i, (tile, (found, error)) in enumerate(zip(tiles, results), 1):
            rows.extend(found)
            if error:
                failed.append((tile, error))
            if i % 100 == 0:
                print(f"  {i}/{len(tiles)} tiles, {len(rows):,} detections")
    if failed:
        sys.exit(f"{len(failed)} tiles failed ({failed[0][1]}); nothing written. Run again.")
    if not rows:
        sys.exit("No utility poles returned.")

    poles = gpd.GeoDataFrame(rows, crs=4326).drop_duplicates("id")
    name_col = next(c for c in hoods.columns if c.upper() in ("SNBNAME", "NAME", "SNBR_NAME"))
    id_col = next((c for c in hoods.columns if c.upper() in ("POLYID", "SNBR", "SNBNO")), None)
    keep_cols = [c for c in (id_col, name_col) if c] + ["geometry"]
    # Clip to the neighborhoods and tag each pole; a pole on a shared edge is kept once.
    poles = gpd.sjoin(poles, hoods[keep_cols], predicate="within").drop(columns="index_right")
    poles = poles.drop_duplicates("id").reset_index(drop=True)
    poles = poles.rename(columns={name_col: "super_neighborhood", id_col: "super_neighborhood_id"})
    for col in ("first_seen", "last_seen"):
        poles[col] = gpd.pd.to_datetime(poles[col], unit="ms", errors="coerce")

    merged = merge_close(poles, TOLERANCE)
    poles.to_parquet(OUT / "houston_utility_poles_raw.parquet", write_covering_bbox=True)
    merged.to_parquet(OUT / "houston_utility_poles_15m.parquet", write_covering_bbox=True)
    print(f"raw: {len(poles):,}  merged within {TOLERANCE} m: {len(merged):,}")


if __name__ == "__main__":
    main()
