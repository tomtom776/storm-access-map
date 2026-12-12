"""Pull utility poles detected in Mapillary street-level imagery (map features API v4).

Usage:
    export MAPILLARY_TOKEN=MLY|...            # client access token; read from env only
    uv run python -m pipeline.pull_mapillary_poles [--bbox W S E N] [--out data/bronze/mapillary_poles.parquet]
    bash pipeline/run.sh                      # the pole step picks the file up automatically

Output GeoParquet (EPSG:4326) with columns: id, value, first_seen, last_seen, geometry
  id          Mapillary map feature id (string)
  value       object value, e.g. 'object--support--utility-pole'
  first_seen  / last_seen  UTC timestamps of the first / last image that saw the feature
  geometry    Point

The token is sent in the Authorization header (never in the URL), and is never printed or logged.
The API returns at most ~2000 features per request, so the bbox is split into cells and any cell
that hits the cap is split again.
"""
from __future__ import annotations

import argparse
import logging
import os
import sys
import time
from pathlib import Path

import geopandas as gpd
import pandas as pd
import requests
from shapely.geometry import Point

from .common import BBOX, BRONZE

API = "https://graph.mapillary.com/map_features"
VALUES = ["object--support--utility-pole"]  # Mapillary's class for utility (power/telephone) poles
CELL_DEG = 0.01
CAP = 2000
log = logging.getLogger("mapillary")


def _query(sess: requests.Session, bbox: tuple[float, float, float, float]) -> list[dict]:
    params = {"fields": "id,object_value,first_seen_at,last_seen_at,geometry",
              "bbox": ",".join(f"{v:.6f}" for v in bbox), "object_values": ",".join(VALUES), "limit": CAP}
    for i in range(5):
        r = sess.get(API, params=params, timeout=60)
        if r.status_code in (429, 500, 502, 503, 504):
            time.sleep(2 ** i)
            continue
        if r.status_code in (401, 403):
            raise SystemExit("Mapillary rejected the token (HTTP %d). Check MAPILLARY_TOKEN." % r.status_code)
        r.raise_for_status()
        data = r.json().get("data", [])
        if len(data) >= CAP and (bbox[2] - bbox[0]) > 0.0005:  # split and retry
            w, s, e, n = bbox
            mx, my = (w + e) / 2, (s + n) / 2
            out = []
            for b in [(w, s, mx, my), (mx, s, e, my), (w, my, mx, n), (mx, my, e, n)]:
                out += _query(sess, b)
            return out
        return data
    raise RuntimeError("Mapillary API kept failing for bbox %s" % (bbox,))


def pull(bbox, out: Path) -> gpd.GeoDataFrame:
    token = os.environ.get("MAPILLARY_TOKEN")
    if not token:
        raise SystemExit("MAPILLARY_TOKEN is not set. Export it in your shell (never commit it).")
    sess = requests.Session()
    sess.headers["Authorization"] = f"OAuth {token}"
    w, s, e, n = bbox
    feats: dict[str, dict] = {}
    x = w
    while x < e:
        y = s
        while y < n:
            cell = (x, y, min(x + CELL_DEG, e), min(y + CELL_DEG, n))
            for f in _query(sess, cell):
                feats[str(f["id"])] = f
            y += CELL_DEG
        x += CELL_DEG
    log.info("Mapillary utility poles: %d", len(feats))
    rows = []
    for fid, f in feats.items():
        lon, lat = f["geometry"]["coordinates"][:2]
        rows.append({
            "id": fid, "value": f.get("object_value"),
            "first_seen": pd.to_datetime(f.get("first_seen_at"), unit="ms", utc=True),
            "last_seen": pd.to_datetime(f.get("last_seen_at"), unit="ms", utc=True),
            "geometry": Point(lon, lat),
        })
    gdf = gpd.GeoDataFrame(rows, columns=["id", "value", "first_seen", "last_seen", "geometry"],
                           geometry="geometry", crs="EPSG:4326")
    out.parent.mkdir(parents=True, exist_ok=True)
    gdf.to_parquet(out)
    log.info("wrote %s", out)
    return gdf


def main(argv=None) -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--bbox", nargs=4, type=float, default=list(BBOX), metavar=("W", "S", "E", "N"))
    p.add_argument("--out", type=Path, default=BRONZE / "mapillary_poles.parquet")
    a = p.parse_args(argv)
    pull(tuple(a.bbox), a.out)


if __name__ == "__main__":
    main(sys.argv[1:])
