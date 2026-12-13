#!/usr/bin/env bash
# Self-host the two brand fonts (no CDN): Fraunces 600 (headings) and Work Sans 400/600 (text),
# from @fontsource on npm (OFL-1.1), latin subset, into web/fonts/. Then build MapLibre glyph PBFs
# for Work Sans so map labels use the UI text face: web/fonts/glyphs/{Work Sans Regular,Work Sans SemiBold}/.
# Needs: npm, uv (fonttools to unpack woff2 -> ttf), build_pbf_glyphs (cargo install build_pbf_glyphs).
# Usage: bash web/tools/fonts.sh [fraunces-version] [work-sans-version]
set -euo pipefail
FRAUNCES_VERSION="${1:-5.3.2}"
WORKSANS_VERSION="${2:-5.3.1}"
HERE="$(cd "$(dirname "$0")/.." && pwd)"   # web/
OUT="$HERE/fonts"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
cd "$TMP"
npm pack --silent "@fontsource/fraunces@${FRAUNCES_VERSION}" "@fontsource/work-sans@${WORKSANS_VERSION}" >/dev/null
mkdir -p fr ws ttf "$OUT"
tar xzf "fontsource-fraunces-${FRAUNCES_VERSION}.tgz" -C fr
tar xzf "fontsource-work-sans-${WORKSANS_VERSION}.tgz" -C ws
cp fr/package/files/fraunces-latin-600-normal.woff2 "$OUT/"
cp ws/package/files/work-sans-latin-400-normal.woff2 ws/package/files/work-sans-latin-600-normal.woff2 "$OUT/"
cp fr/package/LICENSE "$OUT/LICENSE-fraunces.txt"
cp ws/package/LICENSE "$OUT/LICENSE-work-sans.txt"
# Glyph PBFs (SDF) for map labels: woff2 -> ttf, then build_pbf_glyphs (font name = family + style).
uv run --quiet --with fonttools --with brotli python - <<'PY'
from fontTools.ttLib import TTFont
for w in ("400", "600"):
    f = TTFont(f"ws/package/files/work-sans-latin-{w}-normal.woff2")
    f.flavor = None
    f.save(f"ttf/Work Sans {'Regular' if w == '400' else 'SemiBold'}.ttf")
PY
rm -rf "$OUT/glyphs"
build_pbf_glyphs ttf "$OUT/glyphs" >/dev/null
# Every range is kept (empty ones are tiny) so a rare character never makes MapLibre 404.
cat > "$OUT/VERSIONS.txt" <<VER
@fontsource/fraunces ${FRAUNCES_VERSION} (npm, OFL-1.1): fraunces-latin-600-normal.woff2
@fontsource/work-sans ${WORKSANS_VERSION} (npm, OFL-1.1): work-sans-latin-{400,600}-normal.woff2
glyphs/: SDF glyph PBFs built from the Work Sans latin files with build_pbf_glyphs (crates.io)
vendored by web/tools/fonts.sh on $(date -u +%Y-%m-%d)
VER
( cd "$OUT" && sha256sum *.woff2 >> VERSIONS.txt )
ls "$OUT" "$OUT/glyphs"
du -sh "$OUT"
