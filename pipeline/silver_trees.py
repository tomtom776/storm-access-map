"""Silver step 2: canopy (raster work in Python/rasterio; the rest stays in SQL).

1. Cell-reach tree exposure per block: a canopy cell of height h (>= CANOPY_MIN_HEIGHT_M)
   "reaches" a block if the cell is within h metres of the block line. Exposure is the number of
   reaching cells (~1 m^2 each) per 100 ft of block. This is exposure, not a prediction.
2. Countable trees: crown tops = local maxima of the lightly smoothed canopy height model
   (>= CANOPY_MIN_HEIGHT_M, one per TREE_WINDOW_M neighbourhood). Used for "N trees along
   your route" counts.

City scale: the raster is processed in CHUNK_PX x CHUNK_PX pixel chunks on 4 processes. A block
belongs to the chunk holding the centre of its bounding box and is computed on its own window
(bounds + reach pad), exactly as before; crown tops are found on the chunk plus a margin and kept
only inside the chunk core, so results do not depend on the chunking. Only scored blocks (in the
scoring extent) get a value.

Outputs: data/silver/<extent>/block_tree.parquet (block_id, tree_cells), trees.parquet
"""
from __future__ import annotations

import math
import multiprocessing as mp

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
CHUNK_PX = 4096
PAD_PX = 72              # > tallest reach (CHM max ~70 m) in pixels
CROWN_MARGIN_PX = 16


def _raster():
    vrt = BRONZE / "canopy_meta_v2.vrt"
    return vrt if vrt.exists() else BRONZE / "canopy_meta_v2.tif"


def _px_m(src) -> float:
    lat_c = (src.bounds.bottom + src.bounds.top) / 2
    lat_deg = math.degrees(2 * math.atan(math.exp(lat_c / 6378137.0)) - math.pi / 2)
    return src.transform.a * math.cos(math.radians(lat_deg))


def _read(src, r0, c0, r1, c1):
    """Heights >= min height (others 0) for rows r0..r1, cols c0..c1 (boundless, 0 outside)."""
    a = src.read(1, window=Window(c0, r0, c1 - c0, r1 - r0), boundless=True, fill_value=0).astype(np.float32)
    a[a < CANOPY_MIN_HEIGHT_M] = 0
    return a


def _chunk(args):
    ci, cj, blocks = args  # blocks: list of (block_id, wkb) in the raster CRS
    import shapely
    out_ids, out_cells = [], []
    with rasterio.open(_raster()) as src:
        tr, H, W = src.transform, src.height, src.width
        px_m = _px_m(src)
        inv = ~tr
        # ---- cell reach per block (window = block bounds + pad)
        if blocks:
            geoms = shapely.from_wkb([b for _, b in blocks])
            bnds = shapely.bounds(geoms)
            cols0, rows0 = inv * (bnds[:, 0], bnds[:, 3])
            cols1, rows1 = inv * (bnds[:, 2], bnds[:, 1])
            R0 = max(int(np.floor(rows0.min())) - PAD_PX, 0); C0 = max(int(np.floor(cols0.min())) - PAD_PX, 0)
            R1 = min(int(np.ceil(rows1.max())) + PAD_PX + 1, H); C1 = min(int(np.ceil(cols1.max())) + PAD_PX + 1, W)
            tall = _read(src, R0, C0, R1, C1) if R1 > R0 and C1 > C0 else np.zeros((0, 0), np.float32)
            pad = PAD_PX
            for (bid, _), geom, c0, r0, c1, r1 in zip(blocks, geoms, cols0, rows0, cols1, rows1):
                a0, b0 = max(int(r0) - pad, 0), max(int(c0) - pad, 0)
                a1, b1 = min(int(r1) + pad + 1, H), min(int(c1) + pad + 1, W)
                out_ids.append(bid)
                if a1 <= a0 or b1 <= b0:
                    out_cells.append(0); continue
                wtr = rasterio.windows.transform(Window(b0, a0, b1 - b0, a1 - a0), tr)
                line = rasterio.features.rasterize([(mapping(geom), 1)], out_shape=(a1 - a0, b1 - b0),
                                                   transform=wtr, all_touched=True, dtype=np.uint8)
                h = tall[a0 - R0:a1 - R0, b0 - C0:b1 - C0]
                if not line.any() or not h.any():
                    out_cells.append(0); continue
                dist_m = ndimage.distance_transform_edt(line == 0) * px_m
                out_cells.append(int(((h > 0) & (dist_m <= h)).sum()))
        # ---- crown tops in the chunk core
        r0c, c0c = ci * CHUNK_PX, cj * CHUNK_PX
        r1c, c1c = min(r0c + CHUNK_PX, H), min(c0c + CHUNK_PX, W)
        m = CROWN_MARGIN_PX
        t = _read(src, r0c - m, c0c - m, r1c + m, c1c + m)
        crowns = np.zeros((0, 3))
        if (t >= CANOPY_MIN_HEIGHT_M).any():
            sm = ndimage.gaussian_filter(t, TREE_SMOOTH_SIGMA_PX)
            size = max(3, int(round(TREE_WINDOW_M / px_m)) | 1)
            mx = ndimage.maximum_filter(sm, size=size)
            peaks = (sm == mx) & (t >= CANOPY_MIN_HEIGHT_M) & (sm >= CANOPY_MIN_HEIGHT_M)
            lab, n = ndimage.label(peaks)  # plateaus -> one crown
            if n:
                idx = np.arange(1, n + 1)
                cent = np.array(ndimage.center_of_mass(peaks, lab, idx)).reshape(-1, 2)
                hts = np.asarray(ndimage.maximum(t, lab, idx), dtype=float)
                keep = (cent[:, 0] >= m) & (cent[:, 0] < m + (r1c - r0c)) & (cent[:, 1] >= m) & (cent[:, 1] < m + (c1c - c0c))
                rows = cent[keep, 0] + r0c - m
                cols = cent[keep, 1] + c0c - m
                xs, ys = rasterio.transform.xy(tr, rows, cols)
                crowns = np.column_stack([np.asarray(xs), np.asarray(ys), hts[keep]])
    return out_ids, out_cells, crowns


def run() -> None:
    import shapely
    with rasterio.open(_raster()) as src:
        crs, tr, H, W = src.crs, src.transform, src.height, src.width
        px_m = _px_m(src)
    log.info("canopy %s: %d x %d px, %.3f m ground/px, chunks of %d px", _raster().name, W, H, px_m, CHUNK_PX)
    blocks = gpd.read_parquet(SILVER / "blocks.parquet", columns=["block_id", "scored", "geometry"])
    blocks = blocks[blocks.scored].to_crs(crs)
    b = shapely.bounds(blocks.geometry.values)
    cc, rr = ~tr * ((b[:, 0] + b[:, 2]) / 2, (b[:, 1] + b[:, 3]) / 2)
    blocks["ci"] = np.clip((np.asarray(rr) // CHUNK_PX).astype(int), 0, (H - 1) // CHUNK_PX)
    blocks["cj"] = np.clip((np.asarray(cc) // CHUNK_PX).astype(int), 0, (W - 1) // CHUNK_PX)
    wkb = shapely.to_wkb(blocks.geometry.values)
    groups: dict = {}
    for bid, ci, cj, w in zip(blocks.block_id.values, blocks.ci.values, blocks.cj.values, wkb):
        groups.setdefault((int(ci), int(cj)), []).append((bid, w))
    # every chunk with blocks; crowns also only where blocks are (the scoring extent)
    jobs = [(ci, cj, groups[(ci, cj)]) for ci, cj in sorted(groups)]
    ids, cells, crowns = [], [], []
    with mp.get_context("fork").Pool(4) as pool:
        for k, (i_, c_, cr) in enumerate(pool.imap(_chunk, jobs)):
            ids += i_; cells += c_; crowns.append(cr)
            if k % 20 == 19:
                log.info("  chunks %d / %d", k + 1, len(jobs))
    pd.DataFrame({"block_id": ids, "tree_cells": cells}).sort_values("block_id").to_parquet(
        SILVER / "block_tree.parquet", index=False)
    log.info("tree cell-reach computed for %d blocks", len(ids))
    cr = np.vstack(crowns) if crowns else np.zeros((0, 3))
    trees = gpd.GeoDataFrame({"tree_id": np.arange(len(cr)), "height_m": cr[:, 2]},
                             geometry=gpd.points_from_xy(cr[:, 0], cr[:, 1]), crs=crs).to_crs("EPSG:4326")
    trees.to_parquet(SILVER / "trees.parquet")
    log.info("crown tops (local maxima): %d trees, median height %.1f m", len(trees),
             float(np.median(cr[:, 2])) if len(cr) else 0)


if __name__ == "__main__":
    from .common import setup_logging
    setup_logging()
    run()
