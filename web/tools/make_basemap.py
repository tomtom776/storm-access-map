"""Build web/basemap/style.json: OpenFreeMap's Positron style (same free vector tiles, no key),
recolored to the "Drafting table" palette and switched to the self-hosted Work Sans glyphs.

The tiles still come from tiles.openfreemap.org; only the style (colors, fonts, which layers) is ours.
Road shields are dropped (their filters warn on null refs; the app labels the route's freeway itself)
and the low-zoom shaded-relief raster is dropped (calm paper ground).

Usage: uv run python web/tools/make_basemap.py   (fetches the current Positron style)
"""
import json
import urllib.request
from pathlib import Path

SRC = "https://tiles.openfreemap.org/styles/positron"
OUT = Path(__file__).resolve().parents[1] / "basemap" / "style.json"

PAPER, COFFEE, OCHRE, PENCIL = "#F4ECDD", "#3B2A20", "#D9A62E", "#8A8175"
COLORS = {  # layer id -> {paint property: color}
    "background": {"background-color": PAPER},
    "park": {"fill-color": "#E7E4CB"},
    "water": {"fill-color": "#CCD5CF"},
    "landcover_ice_shelf": {"fill-color": PAPER},
    "landcover_glacier": {"fill-color": PAPER},
    "landuse_residential": {"fill-color": "#F0E7D6"},
    "landcover_wood": {"fill-color": "#E2E1C6"},
    "waterway": {"line-color": "#BFCAC3"},
    "building": {"fill-color": "#E9DFCC", "fill-outline-color": "#D9CCB5"},
    "aeroway-area": {"fill-color": "#EFE6D6"},
    "aeroway-runway": {"line-color": "#EFE6D6"},
    "aeroway-taxiway": {"line-color": "#E2D7C4"},
    "aeroway-runway-casing": {"line-color": "#E2D7C4"},
    "road_area_pier": {"fill-color": PAPER},
    "road_pier": {"line-color": PAPER},
    "highway_path": {"line-color": "#E6DCCA"},
    "highway_minor": {"line-color": "#E4D9C6"},
    "highway_major_casing": {"line-color": "#D8CBB4"},
    "highway_major_inner": {"line-color": "#FBF6EC"},
    "highway_major_subtle": {"line-color": "#E1D5C1"},
    "highway_motorway_casing": {"line-color": "#D2C3A9"},
    "highway_motorway_inner": {"line-color": "#FAF3E4"},
    "highway_motorway_subtle": {"line-color": "#E1D5C1"},
    "highway_motorway_bridge_casing": {"line-color": "#D2C3A9"},
    "highway_motorway_bridge_inner": {"line-color": "#FAF3E4"},
    "tunnel_motorway_casing": {"line-color": "#DDD2BF"},
    "tunnel_motorway_inner": {"line-color": "#EFE7D8"},
    "railway_transit": {"line-color": "#D9CFBE"},
    "railway_transit_dashline": {"line-color": PAPER},
    "railway_service": {"line-color": "#D9CFBE"},
    "railway_service_dashline": {"line-color": PAPER},
    "railway": {"line-color": "#D9CFBE"},
    "railway_dashline": {"line-color": PAPER},
    "boundary_3": {"line-color": "#BDB3A4"},
    "boundary_2": {"line-color": "#BDB3A4"},
    "boundary_disputed": {"line-color": "#BDB3A4"},
}
LABEL = {"text-color": PENCIL, "text-halo-color": PAPER}
PLACE_LABEL = {"text-color": COFFEE, "text-halo-color": PAPER}
WATER_LABEL = {"text-color": "#6E7E78", "text-halo-color": PAPER}
DROP = {"highway-shield-non-us", "highway-shield-us-interstate", "road_shield_us"}
FONT = {"Noto Sans Regular": "Work Sans Regular", "Noto Sans Italic": "Work Sans Regular", "Noto Sans Bold": "Work Sans SemiBold"}

req = urllib.request.Request(SRC, headers={"User-Agent": "storm-route-planner-build/1.0"})
style = json.load(urllib.request.urlopen(req, timeout=30))
style["name"] = "Houston Post-Storm Route Planner (Drafting table)"
style["glyphs"] = "fonts/glyphs/{fontstack}/{range}.pbf"  # app.js makes this absolute
style["sources"].pop("ne2_shaded", None)
layers = []
for l in style["layers"]:
    if l["id"] in DROP or l.get("source") == "ne2_shaded":
        continue
    paint = l.setdefault("paint", {})
    paint.update(COLORS.get(l["id"], {}))
    if l["type"] == "symbol":
        lay = l.setdefault("layout", {})
        if "text-font" in lay:
            lay["text-font"] = [FONT.get(f, "Work Sans Regular") for f in lay["text-font"]][:1]
        src = l.get("source-layer")
        paint.update(WATER_LABEL if src in ("water_name", "waterway") else PLACE_LABEL if src == "place" else LABEL)
    layers.append(l)
style["layers"] = layers
OUT.parent.mkdir(parents=True, exist_ok=True)
OUT.write_text(json.dumps(style, indent=1, sort_keys=True) + "\n")
print(f"{OUT}: {len(layers)} layers")
