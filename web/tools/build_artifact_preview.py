"""Build a private preview copy of the site for hosts that cannot serve .pmtiles files.

The city build (~270 MB, ~1,400 files) does not fit such a host (one publish: 64 MiB, 256 files), so
the preview holds a cut of it: the homes of the Lindale Park area and everything their routes need
(web/tools/cut_v2.py, tiles from zoom 12). It refuses to finish if the result is over those limits.

Some static hosts (e.g. a Claude artifact) only serve a fixed list of file types. This script
copies site/ to an output folder, re-packs each PMTiles archive as a JSON file of base64 tiles
(<name>.tiles.json: vector MVT, or PNG for the raster canopy), and patches the copied app.js so the
'pmtiles://' protocol reads those JSON files instead (and TILE_PROBE_EXT probes them). The real app,
web/ and the Pages build are untouched. Never includes web/private: this reads only site/, which
build_site.sh already strips of private and fixture data.

Usage: bash web/build_site.sh && uv run --with pmtiles python web/tools/build_artifact_preview.py OUT_DIR
(OUT_DIR must be outside the repository; an existing folder is replaced only if it is a previous preview.)
"""
import argparse, base64, gzip, json, shutil, subprocess, sys
from pathlib import Path

from pmtiles.reader import MmapSource, Reader, all_tiles
from pmtiles.tile import TileType

REPO = Path(__file__).resolve().parents[2]
SITE = REPO / "site"
MARKER = ".artifact-preview"  # written into every preview; only such folders are ever replaced

ap = argparse.ArgumentParser(description="Build a preview copy of site/ with tiles as base64 JSON (no .pmtiles).")
ap.add_argument("out_dir", type=Path, help="new or previous preview folder, outside the repository")
ap.add_argument("--bbox", help="homes to keep, W,S,E,N (default: Lindale Park; see cut_v2.py)")
ap.add_argument("--name", help="name of the cut shown in the preview banner")
args = ap.parse_args()
out = args.out_dir.resolve()
if out == REPO or REPO in out.parents:
    sys.exit(f"refusing to write inside the repository: {out}")
if not (SITE / "index.html").exists():
    sys.exit("site/ is missing: run bash web/build_site.sh first")
if out.exists():
    if not (out / MARKER).exists():
        sys.exit(f"refusing to replace {out}: it exists and is not a previous preview (no {MARKER} file)")
    shutil.rmtree(out)
shutil.copytree(SITE, out)
(out / MARKER).write_text("built by web/tools/build_artifact_preview.py\n")
assert not (out / "private").exists(), "private data must never be in a preview"
for icon in ("favicon.svg", "favicon-32.png", "apple-touch-icon.png"):  # copied with site/, kept as is
    assert (out / icon).exists(), f"{icon} missing: rebuild site/ with build_site.sh"
# Replace the copied city data by a cut of it (a fixtures build is small enough as it is).
if json.loads((out / "data" / "meta.json").read_text()).get("extent") == "city":
    cmd = [sys.executable, str(REPO / "web" / "tools" / "cut_v2.py"), str(SITE / "data"), str(out / "data"), "--tiles-min-zoom", "12"]
    cmd += ["--bbox", args.bbox] if args.bbox else []
    cmd += ["--name", args.name] if args.name else []
    subprocess.run(cmd, check=True)

for pm in sorted((out / "data").glob("*.pmtiles")):
    with open(pm, "rb") as f:
        r = Reader(MmapSource(f))
        h, meta = r.header(), r.metadata()
        tiles = {}
        for (z, x, y), data in all_tiles(r.get_bytes):
            if data[:2] == b"\x1f\x8b":
                data = gzip.decompress(data)
            tiles[f"{z}/{x}/{y}"] = base64.b64encode(data).decode()
    raster = h["tile_type"] in (TileType.PNG, TileType.JPEG, TileType.WEBP)
    tilejson = {
        "tilejson": "3.0.0", "format": {TileType.PNG: "png", TileType.JPEG: "jpg", TileType.WEBP: "webp"}.get(h["tile_type"], "pbf"),
        "minzoom": h["min_zoom"], "maxzoom": h["max_zoom"],
        "bounds": [h["min_lon_e7"] / 1e7, h["min_lat_e7"] / 1e7, h["max_lon_e7"] / 1e7, h["max_lat_e7"] / 1e7],
        "vector_layers": meta.get("vector_layers", []),
    }
    dst = pm.with_name(pm.stem + ".tiles.json")
    dst.write_text(json.dumps({"tilejson": tilejson, "tiles": tiles}, separators=(",", ":")))
    pm.unlink()
    print(f"{pm.name}: {len(tiles)} {'raster' if raster else 'vector'} tiles -> {dst.name} {dst.stat().st_size/1e6:.1f} MB")

app = (out / "app.js").read_text()
old_proto = "  const protocol = new pmtiles.Protocol();\n  maplibregl.addProtocol('pmtiles', protocol.tile);\n"
new_proto = """  // Preview build: tiles come from <name>.tiles.json (base64 MVT) instead of .pmtiles.
  const sets = {};
  const loadSet = (u) => (sets[u] ||= fetch(u.replace(/\\.pmtiles$/, '.tiles.json')).then((r) => r.json()));
  maplibregl.addProtocol('pmtiles', async (req) => {
    const m = req.url.slice('pmtiles://'.length).match(/^(.*?\\.pmtiles)(?:\\/(\\d+)\\/(\\d+)\\/(\\d+))?$/);
    const set = await loadSet(m[1]);
    if (!m[2]) return { data: { ...set.tilejson, tiles: [`pmtiles://${m[1]}/{z}/{x}/{y}`] } };
    const b64 = set.tiles[`${m[2]}/${m[3]}/${m[4]}`];
    if (!b64) return { data: new Uint8Array(0).buffer };  // empty: no tile here (vector and raster)
    return { data: Uint8Array.from(atob(b64), (c) => c.charCodeAt(0)).buffer };
  });
"""
old_ext = "const TILE_PROBE_EXT = '.pmtiles';"
assert old_proto in app and old_ext in app, "app.js changed; update this preview patch"
app = app.replace(old_proto, new_proto).replace(old_ext, "const TILE_PROBE_EXT = '.tiles.json';")

# Glyph PBFs: such hosts don't serve .pbf and cap the file count, so pack them into one JSON and
# serve them through a 'glyphs://' protocol (MapLibre routes glyph requests through addProtocol too).
glyph_dir = out / "fonts" / "glyphs"
if glyph_dir.exists():
    glyphs = {f"{p.parent.name}/{p.stem}": base64.b64encode(p.read_bytes()).decode()
              for p in sorted(glyph_dir.glob("*/*.pbf"))}
    (out / "fonts" / "glyphs.json").write_text(json.dumps(glyphs, separators=(",", ":")))
    shutil.rmtree(glyph_dir)
    old_glyphs = "style.glyphs = absUrl('fonts/glyphs/') + '{fontstack}/{range}.pbf';"
    assert old_glyphs in app, "app.js glyph URL changed; update this preview patch"
    app = app.replace(old_glyphs, "style.glyphs = 'glyphs://{fontstack}/{range}';")
    app = app.replace(new_proto, new_proto + """  let glyphSet;
  maplibregl.addProtocol('glyphs', async (req) => {
    glyphSet ||= fetch('fonts/glyphs.json').then((r) => r.json());
    const key = decodeURIComponent(req.url.slice('glyphs://'.length)).split(',')[0];
    const b64 = (await glyphSet)[key];
    return { data: b64 ? Uint8Array.from(atob(b64), (c) => c.charCodeAt(0)).buffer : new ArrayBuffer(0) };
  });
""")
    print(f"glyphs: {len(glyphs)} ranges -> fonts/glyphs.json")
(out / "app.js").write_text(app)
total = sum(p.stat().st_size for p in out.rglob("*") if p.is_file())
files = sum(1 for p in out.rglob("*") if p.is_file() and p.name != MARKER)
print(f"preview at {out}: {total/1e6:.1f} MB ({total/2**20:.1f} MiB), {files} files")
if total > 64 * 2**20 or files > 256:
    sys.exit("too big for one artifact publish (64 MiB, 256 files): use a smaller --bbox")
