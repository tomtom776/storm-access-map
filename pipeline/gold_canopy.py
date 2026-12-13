"""Gold: canopy height raster -> web/data/canopy.pmtiles (PNG raster tiles, z12-16, BBOX only).

One green (#4F7A3A) with an alpha ramp by canopy height: cells below CANOPY_MIN_HEIGHT_M are fully
transparent; 3 m starts faint and opacity grows to its maximum at ~25 m. Source: Meta/WRI canopy
height v2 (CC BY 4.0), already clipped to BBOX in bronze. Tiles are written in tile-id order with
the `pmtiles` package; empty tiles are skipped. Output is deterministic (byte-stable reruns).
"""
from __future__ import annotations

import math
import warnings

import numpy as np
import rasterio
import rasterio.errors
from rasterio.enums import Resampling
from rasterio.io import MemoryFile
from rasterio.windows import from_bounds
from pmtiles.tile import Compression, TileType, zxy_to_tileid
from pmtiles.writer import Writer

from .common import BBOX, BRONZE, CANOPY_MIN_HEIGHT_M, ROOT, WEB_DATA, log

RGB = (79, 122, 58)
ALPHA_MIN, ALPHA_MAX, H_FULL = 70, 210, 25.0
ZMIN, ZMAX = 12, 16
ORIGIN = 20037508.342789244


def _tile_range(z):
    w, s, e, n = BBOX
    def xy(lon, lat):
        n2 = 2 ** z
        x = int((lon + 180) / 360 * n2)
        la = math.radians(lat)
        y = int((1 - math.log(math.tan(la) + 1 / math.cos(la)) / math.pi) / 2 * n2)
        return x, y
    x0, y0 = xy(w, n)
    x1, y1 = xy(e, s)
    return range(x0, x1 + 1), range(y0, y1 + 1)


def _bounds(z, x, y):
    size = 2 * ORIGIN / 2 ** z
    return (-ORIGIN + x * size, ORIGIN - (y + 1) * size, -ORIGIN + (x + 1) * size, ORIGIN - y * size)


def _png(rgba: np.ndarray) -> bytes:
    warnings.filterwarnings("ignore", category=rasterio.errors.NotGeoreferencedWarning)
    with MemoryFile() as mem:
        with mem.open(driver="PNG", width=256, height=256, count=4, dtype="uint8", ZLEVEL=9) as dst:
            dst.write(rgba)
        return mem.read()


def run() -> None:
    out = WEB_DATA / "canopy.pmtiles"
    tiles = []
    with rasterio.open(BRONZE / "canopy_meta_v2.tif") as src:
        for z in range(ZMIN, ZMAX + 1):
            xs, ys = _tile_range(z)
            for x in xs:
                for y in ys:
                    win = from_bounds(*_bounds(z, x, y), transform=src.transform)
                    h = src.read(1, window=win, out_shape=(256, 256), boundless=True, fill_value=0,
                                 resampling=Resampling.average).astype(np.float32)
                    if not (h >= CANOPY_MIN_HEIGHT_M).any():
                        continue
                    a = ALPHA_MIN + (np.clip(h, CANOPY_MIN_HEIGHT_M, H_FULL) - CANOPY_MIN_HEIGHT_M) \
                        * (ALPHA_MAX - ALPHA_MIN) / (H_FULL - CANOPY_MIN_HEIGHT_M)
                    a = (np.round(a / 10) * 10).astype(np.uint8)  # quantised -> smaller PNGs
                    a[h < CANOPY_MIN_HEIGHT_M] = 0
                    rgba = np.zeros((4, 256, 256), np.uint8)
                    for i in range(3):
                        rgba[i][a > 0] = RGB[i]
                    rgba[3] = a
                    tiles.append((zxy_to_tileid(z, x, y), _png(rgba)))
    tiles.sort(key=lambda t: t[0])
    w, s, e, n = BBOX
    with open(out, "wb") as f:
        wr = Writer(f)
        for tid, data in tiles:
            wr.write_tile(tid, data)
        wr.finalize(
            {"tile_type": TileType.PNG, "tile_compression": Compression.NONE,
             "min_zoom": ZMIN, "max_zoom": ZMAX,
             "min_lon_e7": int(w * 1e7), "min_lat_e7": int(s * 1e7),
             "max_lon_e7": int(e * 1e7), "max_lat_e7": int(n * 1e7),
             "center_zoom": 14, "center_lon_e7": int((w + e) / 2 * 1e7), "center_lat_e7": int((s + n) / 2 * 1e7)},
            {"name": "canopy", "type": "overlay", "format": "png",
             "description": "Canopy height (Meta/WRI CHM v2, 1 m, imagery 2019), green alpha ramp >= 3 m",
             "attribution": "Canopy height: Meta & World Resources Institute, CC BY 4.0"},
        )
    log.info("  %s: %d tiles, %.1f MB", out.relative_to(ROOT), len(tiles), out.stat().st_size / 1e6)


if __name__ == "__main__":
    from .common import setup_logging
    setup_logging()
    run()
