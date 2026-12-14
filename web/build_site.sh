#!/usr/bin/env bash
# Assemble the static GitHub Pages site in site/ from web/.
# Includes the app, vendor/, basemap/ (map style), fonts/ (woff2 + map glyphs), icons/ and data/.
# Flood polygons (data/flood.pmtiles) are public since 2026-12-13 (a project decision while HCFCD terms are pending).
# Excludes: web/private/, web/fixtures/, web/tools/, serve.py and this script.
# Prints the total size. Does not push anything.
# Usage: bash web/build_site.sh [--allow-fixtures]
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
WEB="$ROOT/web"
SITE="$ROOT/site"

if [[ ! -f "$WEB/data/meta.json" && "${1:-}" != "--allow-fixtures" ]]; then
  echo "web/data/meta.json is missing: run the pipeline first (the site would have no data)." >&2
  echo "Use --allow-fixtures to build a preview that serves web/fixtures/ as data/." >&2
  exit 1
fi

rm -rf "$SITE"
mkdir -p "$SITE"
cp "$WEB/index.html" "$WEB/app.js" "$WEB/style.css" "$WEB/favicon.svg" "$WEB/favicon-32.png" "$WEB/apple-touch-icon.png" "$SITE/"
for d in vendor basemap fonts icons; do cp -r "$WEB/$d" "$SITE/$d"; done
if [[ -f "$WEB/data/meta.json" ]]; then
  cp -r "$WEB/data" "$SITE/data"
else
  echo "NOTE: no pipeline data; copying fixtures as data/ (preview only)" >&2
  cp -r "$WEB/fixtures" "$SITE/data"
fi
touch "$SITE/.nojekyll"   # serve files as-is (no Jekyll processing)

# Safety: nothing from web/private/ may end up in the site.
if find "$SITE" -path '*private*' | grep -q .; then
  echo "ERROR: private data found in site/; aborting" >&2
  rm -rf "$SITE"
  exit 1
fi
# Contract v2 (docs/contract.md "v2 citywide"): the files the app needs.
for f in meta.json index.json search.json places.geojson all_areas.geojson roads.pmtiles homes.pmtiles poles.pmtiles; do
  if [[ ! -f "$SITE/data/$f" ]]; then echo "ERROR: data/$f is missing (not a v2 build?)" >&2; rm -rf "$SITE"; exit 1; fi
done
for d in blocks homes; do
  if ! compgen -G "$SITE/data/$d/*.json" > /dev/null; then echo "ERROR: data/$d/ has no shards" >&2; rm -rf "$SITE"; exit 1; fi
done
for f in routes.json addresses.json onramps.geojson route_trees.geojson route_poles.geojson buildings.pmtiles; do
  if [[ -e "$SITE/data/$f" ]]; then echo "WARNING: v1 file data/$f is not used by the app any more" >&2; fi
done
# Per-file limit for GitHub (100 MB): fail over it, warn near it.
over="$(find "$SITE" -type f -size +100M)"
if [[ -n "$over" ]]; then echo "ERROR: files over GitHub's 100 MB limit:" >&2; echo "$over" >&2; rm -rf "$SITE"; exit 1; fi
big="$(find "$SITE" -type f -size +90M)"
if [[ -n "$big" ]]; then echo "WARNING: files near GitHub's 100 MB limit:" >&2; echo "$big" >&2; fi

echo "Built $SITE"
find "$SITE" -type f -not -path '*/data/blocks/*' -not -path '*/data/homes/*' | sort | sed "s|$ROOT/||"
echo "data/blocks: $(find "$SITE/data/blocks" -type f | wc -l) shards, $(du -sh "$SITE/data/blocks" | cut -f1); data/homes: $(find "$SITE/data/homes" -type f | wc -l) shards, $(du -sh "$SITE/data/homes" | cut -f1)"
largest="$(find "$SITE" -type f -printf '%s %p\n' | sort -n | tail -1)"
echo "Largest file: $(( ${largest%% *} / 1000000 )) MB ${largest#* }" | sed "s|$ROOT/||"
echo "Total: $(find "$SITE" -type f | wc -l) files, $(du -sh "$SITE" | cut -f1) ($(du -sb "$SITE" | cut -f1) bytes)"
