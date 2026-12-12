"""Silver step 2: canopy (raster work in Python/rasterio; the rest stays in SQL).

1. Cell-reach tree exposure per block: a canopy cell of height h (>= CANOPY_MIN_HEIGHT_M)
   "reaches" a block if the cell is within h metres of the block line. Exposure is the number of
   reaching cells (~1 m^2 each) per 100 ft of block. This is exposure, not a prediction.
2. Countable trees: crown tops = local maxima of the lightly smoothed canopy height model
   (>= CANOPY_MIN_HEIGHT_M, one per TREE_WINDOW_M neighbourhood). Used for "N trees along
   your route" counts.

Outputs: data/silver/block_tree.parquet (block_id, tree_cells), data/silver/trees.parquet
"""
from __future__ import annotations

import math

import geopandas as gpd
import numpy as np
import pandas as pd
import rasterio
import rasterio.features
from rasterio.windows import Window
from scipy import ndimage
from shapely.geometry import mapping

from .common import BRONZE, CANOPY_MIN_HEIGHT_M, SILVER, log

TREE_WINDOW_M = 7.0      # local-maximum neighbourhood for crown tops (~ a small urban crown)
TREE_SMOOTH_SIGMA_PX = 1.0


def run() -> None:
    tif = BRONZE / "canopy_meta_v2.tif"
    with rasterio.open(tif) as src:
        chm = src.read(1).astype(np.float32)
        tr = src.transform
        crs = src.crs
        lat_c = (src.bounds.bottom + src.bounds.top) / 2
    # Web Mercator pixel -> ground metres at this latitude
    lat_deg = math.degrees(2 * math.atan(math.exp(lat_c / 6378137.0)) - math.pi / 2)
    k = math.cos(math.radians(lat_deg))
    px_m = tr.a * k
    log.info("canopy %s px, %.3f m ground/px, cells >= %.1f m: %d", chm.shape, px_m,
             CANOPY_MIN_HEIGHT_M, int((chm >= CANOPY_MIN_HEIGHT_M).sum()))
    tall = np.where(chm >= CANOPY_MIN_HEIGHT_M, chm, 0).astype(np.float32)
    max_h = float(tall.max())
    pad = int(math.ceil(max_h / px_m)) + 2

    blocks = gpd.read_parquet(SILVER / "blocks.parquet", columns=["block_id", "geometry"]).to_crs(crs)
    H, W = chm.shape
    inv = ~tr
    out_ids, out_cells = [], []
    for bid, geom in zip(blocks.block_id.values, blocks.geometry.values):
        minx, miny, maxx, maxy = geom.bounds
        c0, r0 = inv * (minx, maxy)
        c1, r1 = inv * (maxx, miny)
        c0, r0 = max(int(c0) - pad, 0), max(int(r0) - pad, 0)
        c1, r1 = min(int(c1) + pad + 1, W), min(int(r1) + pad + 1, H)
        if c1 <= c0 or r1 <= r0:
            out_ids.append(bid); out_cells.append(0); continue
        win = Window(c0, r0, c1 - c0, r1 - r0)
        wtr = rasterio.windows.transform(win, tr)
        line = rasterio.features.rasterize([(mapping(geom), 1)], out_shape=(r1 - r0, c1 - c0),
                                           transform=wtr, all_touched=True, dtype=np.uint8)
        if not line.any():
            out_ids.append(bid); out_cells.append(0); continue
        dist_m = ndimage.distance_transform_edt(line == 0) * px_m
        h = tall[r0:r1, c0:c1]
        out_ids.append(bid)
        out_cells.append(int(((h > 0) & (dist_m <= h)).sum()))
    pd.DataFrame({"block_id": out_ids, "tree_cells": out_cells}).to_parquet(SILVER / "block_tree.parquet")
    log.info("tree cell-reach computed for %d blocks", len(out_ids))

    # ---- countable crowns
    sm = ndimage.gaussian_filter(tall, TREE_SMOOTH_SIGMA_PX)
    size = max(3, int(round(TREE_WINDOW_M / px_m)) | 1)
    mx = ndimage.maximum_filter(sm, size=size)
    peaks = (sm == mx) & (tall >= CANOPY_MIN_HEIGHT_M) & (sm >= CANOPY_MIN_HEIGHT_M)
    lab, n = ndimage.label(peaks)  # plateaus -> one crown
    cent = ndimage.center_of_mass(peaks, lab, range(1, n + 1))
    rows = np.array([c[0] for c in cent]); cols = np.array([c[1] for c in cent])
    hts = ndimage.maximum(tall, lab, range(1, n + 1))
    xs, ys = rasterio.transform.xy(tr, rows, cols)
    trees = gpd.GeoDataFrame({"tree_id": np.arange(n), "height_m": np.asarray(hts, dtype=float)},
                             geometry=gpd.points_from_xy(xs, ys), crs=crs).to_crs("EPSG:4326")
    trees.to_parquet(SILVER / "trees.parquet")
    log.info("crown tops (local maxima, %d px window): %d trees, median height %.1f m",
             size, n, float(np.median(hts)) if n else 0)


if __name__ == "__main__":
    from .common import setup_logging
    setup_logging()
    run()
