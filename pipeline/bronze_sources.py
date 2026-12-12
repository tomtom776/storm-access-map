"""Bronze: non-Overture sources.

- City of Houston civic clubs (layer 5; Contact and Address dropped) and super neighborhoods
- OSM power/utility poles via Overpass
- Meta/WRI canopy height v2 (1 m) clipped to the bbox (GeoTIFF)
- MAAPNext flood hazard zones: LERC tiles at the finest level -> mosaic -> polygonize ->
  smooth ONCE -> one GeoParquet (data/bronze/flood_maapnext.parquet), used for analysis and display
"""
from __future__ import annotations

import argparse
import concurrent.futures as cf
import json
import math
import time

import geopandas as gpd
import numpy as np
import pandas as pd
import requests
from shapely.geometry import Point, shape

from .common import BBOX, BRONZE, FLOOD_CLASSES, ensure_dirs, log, need, setup_logging

UA = {"User-Agent": "storm-access-map-pipeline/0.1 (GIS capstone)"}
COH = "https://services.arcgis.com/NummVBqZSIJKUeVR/arcgis/rest/services"
CIVIC_URL = f"{COH}/COH_Civic_Clubs_view/FeatureServer/5"
SUPER_URLS = [
    f"{COH}/COH_Super_Neighborhoods_view/FeatureServer/3",
    "https://services2.arcgis.com/PYn6bWCjT6bhw1z3/arcgis/rest/services/COH_Super_Neighborhoods_view/FeatureServer/0",
]
OVERPASS_URL = "https://overpass-api.de/api/interpreter"
CANOPY_BASE = "https://dataforgood-fb-data.s3.amazonaws.com/forests/v2/global/dinov3_global_chm_v2_ml3"
MAAP_URL = ("https://tiledimageservices2.arcgis.com/nLl0k0Mja5hnSeSl/arcgis/rest/services/"
            "MAAPNext_FloodHazardZones/ImageServer")

# Flood smoothing (applied ONCE, in EPSG:3857 metres at ~1 m pixels)
FLOOD_SMOOTH_M = 2.0     # close-then-open with a round buffer of this radius
FLOOD_SIMPLIFY_M = 1.0   # then Douglas-Peucker to remove pixel stair-steps
FLOOD_MIN_AREA_M2 = 25.0  # drop specks smaller than this


def _get(url, params=None, data=None, timeout=60, tries=4):
    last = None
    for i in range(tries):
        try:
            if data is not None:
                r = requests.post(url, data=data, headers=UA, timeout=timeout)
            else:
                r = requests.get(url, params=params, headers=UA, timeout=timeout)
            r.raise_for_status()
            return r
        except requests.RequestException as e:  # retry with backoff
            last = e
            time.sleep(2 * (i + 1))
    raise last


# ---------------------------------------------------------------- COH polygons
def _arcgis_geojson(url: str, extra: dict | None = None) -> gpd.GeoDataFrame:
    """All features of the layer (whole city: needed for the all-neighborhoods landing map)."""
    feats, offset = [], 0
    while True:
        params = {
            "where": "1=1", "outFields": "*", "outSR": 4326, "f": "geojson",
            "resultOffset": offset, "resultRecordCount": 1000,
        }
        params.update(extra or {})
        js = _get(f"{url}/query", params=params).json()
        if "error" in js:
            raise RuntimeError(js["error"])
        feats += js.get("features", [])
        if not js.get("properties", {}).get("exceededTransferLimit") and not js.get("exceededTransferLimit"):
            break
        offset += 1000
    return gpd.GeoDataFrame.from_features(feats, crs="EPSG:4326")


def _layer_info(url: str) -> dict:
    """Layer metadata incl. editingInfo.lastEditDate (epoch ms) -> ISO date."""
    js = _get(url, params={"f": "json"}).json()
    ms = (js.get("editingInfo") or {}).get("lastEditDate") or (js.get("editingInfo") or {}).get("dataLastEditDate")
    return {"url": url, "name": js.get("name"),
            "last_edit_date": pd.to_datetime(ms, unit="ms", utc=True).strftime("%Y-%m-%d") if ms else None,
            "pulled_at": pd.Timestamp.now("UTC").strftime("%Y-%m-%d")}


def pull_coh(refresh: bool) -> None:
    info = BRONZE / "coh_layers.json"
    if need(info, refresh):
        layers = {"civic_clubs": _layer_info(CIVIC_URL)}
        for url in SUPER_URLS:
            try:
                layers["super_neighborhoods"] = _layer_info(url)
                break
            except Exception as e:  # noqa: BLE001
                log.warning("super neighborhoods info %s failed: %s", url, e)
        info.write_text(json.dumps(layers, indent=1))
        log.info("COH layer dates: %s", {k: v["last_edit_date"] for k, v in layers.items()})
    out = BRONZE / "coh_civic_clubs.parquet"
    if need(out, refresh):
        g = _arcgis_geojson(CIVIC_URL)
        g = g.drop(columns=[c for c in g.columns if c.lower() in ("contact", "address")])
        g.to_parquet(out)
        log.info("civic clubs: %d", len(g))
    out = BRONZE / "coh_super_neighborhoods.parquet"
    if need(out, refresh):
        for url in SUPER_URLS:
            try:
                g = _arcgis_geojson(url)
                g["source_url"] = url
                break
            except Exception as e:  # noqa: BLE001
                log.warning("super neighborhoods %s failed: %s", url, e)
        g.to_parquet(out)
        log.info("super neighborhoods: %d", len(g))


# ---------------------------------------------------------------- OSM poles
def pull_osm_poles(refresh: bool) -> None:
    out = BRONZE / "osm_poles.parquet"
    if not need(out, refresh):
        return
    w, s, e, n = BBOX
    q = (f"[out:json][timeout:90];(node[\"power\"=\"pole\"]({s},{w},{n},{e});"
         f"node[\"man_made\"=\"utility_pole\"]({s},{w},{n},{e}););out body;")
    try:
        js = _get(OVERPASS_URL, data={"data": q}, timeout=120, tries=5).json()
    except Exception as e:  # noqa: BLE001
        log.warning("Overpass unreachable (%s); OSM poles skipped. Overture infrastructure poles "
                    "(largely OSM-derived) are still used. Re-run with --refresh later.", e)
        return
    rows = [{"id": f"n{el['id']}", "osm_id": el["id"], "power": el.get("tags", {}).get("power"),
             "man_made": el.get("tags", {}).get("man_made"),
             "tags": json.dumps(el.get("tags", {})), "geometry": Point(el["lon"], el["lat"])}
            for el in js.get("elements", []) if el.get("type") == "node"]
    g = gpd.GeoDataFrame(rows, geometry="geometry", crs="EPSG:4326") if rows else \
        gpd.GeoDataFrame({"id": [], "osm_id": [], "power": [], "man_made": [], "tags": []},
                         geometry=gpd.GeoSeries([], crs="EPSG:4326"))
    (BRONZE / "osm_poles.meta.json").write_text(json.dumps(js.get("osm3s", {})))
    g.to_parquet(out)
    log.info("OSM poles: %d (timestamp %s)", len(g), js.get("osm3s", {}).get("timestamp_osm_base"))


# ---------------------------------------------------------------- canopy
def _quadkey(lon, lat, z=10):
    n = 2 ** z
    x = int((lon + 180) / 360 * n)
    la = math.radians(lat)
    y = int((1 - math.log(math.tan(la) + 1 / math.cos(la)) / math.pi) / 2 * n)
    return "".join(str(((x >> (i - 1)) & 1) + 2 * ((y >> (i - 1)) & 1)) for i in range(z, 0, -1))


def pull_canopy(refresh: bool) -> None:
    import rasterio
    from rasterio.merge import merge
    from rasterio.warp import transform_bounds

    out = BRONZE / "canopy_meta_v2.tif"
    if not need(out, refresh):
        return
    w, s, e, n = BBOX
    keys = sorted({_quadkey(x, y) for x in (w, e) for y in (s, n)})
    log.info("canopy tiles (z10 quadkeys): %s", keys)
    srcs = [rasterio.open(f"/vsicurl/{CANOPY_BASE}/chm/{k}.tif") for k in keys]
    b = transform_bounds("EPSG:4326", srcs[0].crs, w, s, e, n)
    arr, tr = merge(srcs, bounds=b)
    prof = srcs[0].profile
    prof.update(height=arr.shape[1], width=arr.shape[2], transform=tr, count=1,
                compress="deflate", tiled=True, blockxsize=512, blockysize=512, BIGTIFF="NO")
    with rasterio.open(out, "w", **prof) as dst:
        dst.write(arr)
    # acquisition dates of the imagery under our bbox
    dates = set()
    for k in keys:
        try:
            md = _get(f"{CANOPY_BASE}/metadata/{k}.geojson", timeout=120).json()
            from shapely.geometry import box
            bb = box(w, s, e, n)
            for f in md["features"]:
                if shape(f["geometry"]).intersects(bb):
                    dates.add(f["properties"].get("acq_date"))
        except Exception as ex:  # noqa: BLE001
            log.warning("canopy metadata %s: %s", k, ex)
    (BRONZE / "canopy_meta_v2.json").write_text(json.dumps(
        {"tiles": keys, "acq_dates": sorted(d for d in dates if d), "source": CANOPY_BASE}))
    log.info("canopy: %s px, acq dates %s", arr.shape, sorted(d for d in dates if d))


# ---------------------------------------------------------------- MAAPNext flood
def pull_flood(refresh: bool) -> None:
    import lerc
    import rasterio.features
    from affine import Affine
    from pyproj import Transformer
    from shapely.geometry import MultiPolygon, Polygon
    import shapely

    out = BRONZE / "flood_maapnext.parquet"
    if not need(out, refresh):
        return
    info = _get(MAAP_URL, params={"f": "json"}).json()
    ti = info["tileInfo"]
    lod = max(ti["lods"], key=lambda l: l["level"])
    level, res = lod["level"], lod["resolution"]
    ox, oy, tsz = ti["origin"]["x"], ti["origin"]["y"], ti["rows"]
    to3857 = Transformer.from_crs(4326, 3857, always_xy=True)
    w, s, e, n = BBOX
    x0, y0 = to3857.transform(w, s)
    x1, y1 = to3857.transform(e, n)
    span = tsz * res
    c0, c1 = int((x0 - ox) // span), int((x1 - ox) // span)
    r0, r1 = int((oy - y1) // span), int((oy - y0) // span)
    nr, nc = r1 - r0 + 1, c1 - c0 + 1
    log.info("MAAPNext: level %d (%.2f m), %d x %d = %d tiles", level, res, nr, nc, nr * nc)
    mosaic = np.zeros((nr * tsz, nc * tsz), dtype=np.uint8)
    sess = requests.Session()
    sess.headers.update(UA)

    def fetch(rc):
        r, c = rc
        for i in range(5):
            try:
                resp = sess.get(f"{MAAP_URL}/tile/{level}/{r}/{c}", timeout=60)
                if resp.status_code == 404:
                    return rc, None
                resp.raise_for_status()
                res_ = lerc.decode(resp.content)
                data, mask = res_[1], res_[2]
                data = np.asarray(data).astype(np.uint8)
                if mask is not None:
                    data = np.where(np.asarray(mask).astype(bool), data, 0)
                return rc, data
            except Exception:  # noqa: BLE001
                time.sleep(1 + i)
        raise RuntimeError(f"tile {rc} failed")

    mosaic_tif = BRONZE / "flood_maapnext_mosaic.tif"
    span_tr = Affine(res, 0, ox + c0 * span, 0, -res, oy - r0 * span)
    if mosaic_tif.exists() and not refresh:
        import rasterio
        with rasterio.open(mosaic_tif) as src:
            mosaic, transform = src.read(1), src.transform
        log.info("MAAPNext mosaic cached: %s", mosaic_tif.name)
    else:
        import rasterio
        jobs = [(r, c) for r in range(r0, r1 + 1) for c in range(c0, c1 + 1)]
        with cf.ThreadPoolExecutor(8) as ex:
            for (r, c), data in ex.map(fetch, jobs):
                if data is not None:
                    rr, cc = (r - r0) * tsz, (c - c0) * tsz
                    mosaic[rr:rr + tsz, cc:cc + tsz] = data[:tsz, :tsz]
        transform = span_tr
        with rasterio.open(mosaic_tif, "w", driver="GTiff", height=mosaic.shape[0], width=mosaic.shape[1],
                           count=1, dtype="uint8", crs="EPSG:3857", transform=transform,
                           compress="deflate", tiled=True) as dst:
            dst.write(mosaic, 1)
    vals, counts = np.unique(mosaic, return_counts=True)
    log.info("MAAPNext pixel values: %s", dict(zip(vals.tolist(), counts.tolist())))

    # Polygonize all classes at once (regions of one value never touch each other), then the ONE
    # smoothing pass per polygon: morphological close+open (round buffer FLOOD_SMOOTH_M) and a
    # Douglas-Peucker simplify (FLOOD_SIMPLIFY_M). Specks < FLOOD_MIN_AREA_M2 are dropped.
    _t = Transformer.from_crs(3857, 4326, always_xy=True)

    def stransform(geom):
        return shapely.transform(geom, lambda c: np.column_stack(_t.transform(c[:, 0], c[:, 1])))
    d = FLOOD_SMOOTH_M
    rows = []
    for geom, v in rasterio.features.shapes(mosaic, mask=mosaic > 0, transform=transform, connectivity=4):
        v = int(v)
        if v not in FLOOD_CLASSES:
            continue
        p = shape(geom)
        if p.area < FLOOD_MIN_AREA_M2:
            continue
        sm = p.buffer(d, join_style="round", quad_segs=4).buffer(-2 * d, join_style="round", quad_segs=4) \
              .buffer(d, join_style="round", quad_segs=4)
        sm = sm.simplify(FLOOD_SIMPLIFY_M, preserve_topology=True)
        if sm.is_empty:
            continue
        zone, weight = FLOOD_CLASSES[v]
        for part in (list(sm.geoms) if isinstance(sm, MultiPolygon) else [sm]):
            if isinstance(part, Polygon) and part.area >= FLOOD_MIN_AREA_M2:
                rows.append({"zone": zone, "weight": weight, "raster_value": v,
                             "area_m2": part.area, "geometry": stransform(part)})
    g = gpd.GeoDataFrame(rows, geometry="geometry", crs="EPSG:4326")
    g.to_parquet(out)
    (BRONZE / "flood_maapnext.json").write_text(json.dumps(
        {"service": MAAP_URL, "level": level, "resolution_m": res, "tiles": nr * nc,
         "smooth_m": FLOOD_SMOOTH_M, "simplify_m": FLOOD_SIMPLIFY_M, "min_area_m2": FLOOD_MIN_AREA_M2,
         "pulled_at": pd.Timestamp.now("UTC").isoformat()}))
    log.info("flood polygons: %d %s", len(g), g.groupby("zone").size().to_dict() if len(g) else {})


def run(refresh: bool = False) -> None:
    ensure_dirs()
    pull_coh(refresh)
    pull_osm_poles(refresh)
    pull_canopy(refresh)
    pull_flood(refresh)


if __name__ == "__main__":
    setup_logging()
    p = argparse.ArgumentParser()
    p.add_argument("--refresh", action="store_true")
    run(p.parse_args().refresh)
