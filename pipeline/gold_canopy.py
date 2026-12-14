"""Gold: canopy height raster -> canopy.pmtiles (PNG raster tiles, ZMIN..ZMAX).

One green (#4F7A3A) with an alpha ramp by canopy height: cells below CANOPY_MIN_HEIGHT_M are fully
transparent; 3 m starts faint and opacity grows to its maximum at ~25 m, quantized in steps of 10.
Tiles are 8-bit palette PNGs (16 entries, alpha in tRNS), written by a small built-in encoder, which
keeps them several times smaller than RGBA PNGs. Only tiles that touch the scoring extent and hold
canopy are written; zooms are capped at ZMAX (MapLibre over-zooms beyond it). Source: Meta/WRI
canopy height v2 (CC BY 4.0). Tiles are rendered on 4 processes and written in tile-id order with
the `pmtiles` package: the output is deterministic (byte-stable reruns).
"""
from __future__ import annotations

import math
import multiprocessing as mp
import struct
import zlib

import numpy as np
import rasterio
from rasterio.enums import Resampling
from rasterio.windows import from_bounds
from pmtiles.tile import Compression, TileType, zxy_to_tileid
from pmtiles.writer import Writer

from .common import CANOPY_MIN_HEIGHT_M, EXTENT, GOLD, log, scoring_extent_shape

RGB = (79, 122, 58)
ALPHA_MIN, ALPHA_MAX, H_FULL = 70, 210, 25.0
ZMIN, ZMAX = (11, 15) if EXTENT == "city" else (12, 16)
ORIGIN = 20037508.342789244
ALPHAS = list(range(ALPHA_MIN, ALPHA_MAX + 1, 10))            # 15 levels
PALETTE = bytes([0, 0, 0] + list(RGB) * len(ALPHAS))          # index 0 = transparent
TRNS = bytes([0] + ALPHAS)


def _xy(lon, lat, z):
    n2 = 2 ** z
    x = int((lon + 180) / 360 * n2)
    la = math.radians(lat)
    y = int((1 - math.log(math.tan(la) + 1 / math.cos(la)) / math.pi) / 2 * n2)
    return x, y


def _tile_lonlat_box(z, x, y):
    from shapely.geometry import box
    n2 = 2 ** z
    lon0, lon1 = x / n2 * 360 - 180, (x + 1) / n2 * 360 - 180
    lat1 = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y / n2))))
    lat0 = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * (y + 1) / n2))))
    return box(lon0, lat0, lon1, lat1)


def _bounds(z, x, y):
    size = 2 * ORIGIN / 2 ** z
    return (-ORIGIN + x * size, ORIGIN - (y + 1) * size, -ORIGIN + (x + 1) * size, ORIGIN - y * size)


def _chunk(tag, data):
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)


def png_palette(idx: np.ndarray) -> bytes:
    h, w = idx.shape
    raw = b"".join(b"\x00" + idx[r].tobytes() for r in range(h))
    return (b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 3, 0, 0, 0))
            + _chunk(b"PLTE", PALETTE) + _chunk(b"tRNS", TRNS) + _chunk(b"IDAT", zlib.compress(raw, 9))
            + _chunk(b"IEND", b""))


def _raster():
    from .silver_trees import _raster as r
    return r()


def _render(job):
    z, xs = job  # one column of tiles: (x, [y...])
    x, ys = xs
    out = []
    with rasterio.open(_raster()) as src:
        for y in ys:
            win = from_bounds(*_bounds(z, x, y), transform=src.transform)
            h = src.read(1, window=win, out_shape=(256, 256), boundless=True, fill_value=0,
                         resampling=Resampling.average).astype(np.float32)
            if not (h >= CANOPY_MIN_HEIGHT_M).any():
                continue
            a = ALPHA_MIN + (np.clip(h, CANOPY_MIN_HEIGHT_M, H_FULL) - CANOPY_MIN_HEIGHT_M) \
                * (ALPHA_MAX - ALPHA_MIN) / (H_FULL - CANOPY_MIN_HEIGHT_M)
            k = (np.round(a / 10) * 10 - ALPHA_MIN) // 10 + 1                 # 1..15
            idx = np.where(h < CANOPY_MIN_HEIGHT_M, 0, k).astype(np.uint8)
            out.append((zxy_to_tileid(z, x, y), png_palette(idx)))
    return out


def run() -> None:
    import shapely
    out = GOLD / "canopy.pmtiles"
    ext = scoring_extent_shape()
    shapely.prepare(ext)
    w, s, e, n = ext.bounds
    jobs = []
    for z in range(ZMIN, ZMAX + 1):
        x0, y0 = _xy(w, n, z)
        x1, y1 = _xy(e, s, z)
        for x in range(x0, x1 + 1):
            ys = [y for y in range(y0, y1 + 1) if ext.intersects(_tile_lonlat_box(z, x, y))]
            if ys:
                jobs.append((z, (x, ys)))
    tiles = []
    with mp.get_context("fork").Pool(4) as pool:
        for part in pool.imap(_render, jobs, chunksize=4):
            tiles += part
    tiles.sort(key=lambda t: t[0])
    with open(out, "wb") as f:
        wr = Writer(f)
        for tid, data in tiles:
            wr.write_tile(tid, data)
        wr.finalize(
            {"tile_type": TileType.PNG, "tile_compression": Compression.NONE,
             "min_zoom": ZMIN, "max_zoom": ZMAX,
             "min_lon_e7": int(w * 1e7), "min_lat_e7": int(s * 1e7),
             "max_lon_e7": int(e * 1e7), "max_lat_e7": int(n * 1e7),
             "center_zoom": ZMIN + 1, "center_lon_e7": int((w + e) / 2 * 1e7), "center_lat_e7": int((s + n) / 2 * 1e7)},
            {"name": "canopy", "type": "overlay", "format": "png",
             "description": "Canopy height (Meta/WRI CHM v2, 1 m), green alpha ramp >= 3 m",
             "attribution": "Canopy height: Meta & World Resources Institute, CC BY 4.0"},
        )
    log.info("  %s: %d tiles z%d-%d, %.1f MB", out.name, len(tiles), ZMIN, ZMAX, out.stat().st_size / 1e6)


if __name__ == "__main__":
    from .common import setup_logging
    setup_logging()
    run()
