#!/usr/bin/env bash
# Vendor MapLibre GL JS and the PMTiles JS reader into web/vendor/ from the npm registry.
# No CDN at runtime: the site serves these files itself.
# Usage: bash web/tools/vendor.sh [maplibre-version] [pmtiles-version]
set -euo pipefail
MAPLIBRE_VERSION="${1:-6.22.0}"
PMTILES_VERSION="${2:-4.5.0}"
HERE="$(cd "$(dirname "$0")/.." && pwd)"   # web/
OUT="$HERE/vendor"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
cd "$TMP"
npm pack --silent "maplibre-gl@${MAPLIBRE_VERSION}" "pmtiles@${PMTILES_VERSION}" >/dev/null
mkdir -p ml pm "$OUT"
tar xzf "maplibre-gl-${MAPLIBRE_VERSION}.tgz" -C ml
tar xzf "pmtiles-${PMTILES_VERSION}.tgz" -C pm
# MapLibre 6 ships ES modules only; the main module loads maplibre-gl-worker.mjs from its own folder.
cp ml/package/dist/maplibre-gl.mjs ml/package/dist/maplibre-gl-worker.mjs ml/package/dist/maplibre-gl.css "$OUT/"
cp ml/package/LICENSE.txt "$OUT/LICENSE-maplibre-gl.txt"
# pmtiles.js is the self-contained IIFE build (global `pmtiles`, fflate bundled in).
cp pm/package/dist/pmtiles.js "$OUT/pmtiles.js"
cp pm/package/LICENSE "$OUT/LICENSE-pmtiles.txt" 2>/dev/null || true
# Drop sourceMappingURL comments: the .map files are not vendored (they are ~9 MB).
sed -i '/^\/\/# sourceMappingURL=/d' "$OUT"/*.mjs "$OUT/pmtiles.js"
cat > "$OUT/VERSIONS.txt" <<VER
maplibre-gl ${MAPLIBRE_VERSION} (npm, BSD-3-Clause): maplibre-gl.mjs, maplibre-gl-worker.mjs, maplibre-gl.css
pmtiles ${PMTILES_VERSION} (npm, BSD-3-Clause): pmtiles.js (IIFE build, global "pmtiles")
vendored by web/tools/vendor.sh on $(date -u +%Y-%m-%d)
VER
( cd "$OUT" && sha256sum maplibre-gl.mjs maplibre-gl-worker.mjs maplibre-gl.css pmtiles.js >> VERSIONS.txt )
ls -la "$OUT"
