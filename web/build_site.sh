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
cp "$WEB/index.html" "$WEB/app.js" "$WEB/style.css" "$SITE/"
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
# Per-file limit for GitHub (100 MB).
big="$(find "$SITE" -type f -size +95M)"
if [[ -n "$big" ]]; then echo "WARNING: files near/over GitHub's 100 MB limit:" >&2; echo "$big" >&2; fi

echo "Built $SITE"
find "$SITE" -type f | sort | sed "s|$ROOT/||"
echo "Total size: $(du -sh "$SITE" | cut -f1) ($(du -sb "$SITE" | cut -f1) bytes)"
