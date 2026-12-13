#!/usr/bin/env bash
# Publish site/ (from web/build_site.sh) to the gh-pages branch as ONE fresh commit with no history.
# Owner decision (D139): each publish replaces gh-pages history, so old site copies don't pile up in the
# repo. Any earlier site can be rebuilt from main + the pipeline.
# Usage: bash web/build_site.sh && bash web/publish_pages.sh
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
SITE="$ROOT/site"
[ -f "$SITE/index.html" ] && [ -f "$SITE/data/meta.json" ] || { echo "site/ is missing or incomplete: run web/build_site.sh first" >&2; exit 1; }
SNAP="$(git -C "$ROOT" rev-parse --short HEAD)"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
cp -a "$SITE/." "$TMP/"
cd "$TMP"
git init -q -b gh-pages
git add -A
git -c user.name="$(git -C "$ROOT" config user.name)" -c user.email="$(git -C "$ROOT" config user.email)" \
  commit -q -m "Publish site (snapshot $SNAP)"
git remote add origin "$(git -C "$ROOT" remote get-url origin)"
for i in 1 2 3 4; do
  git push -q --force origin gh-pages && break
  echo "push failed, retry $i" >&2; sleep $((2 ** i))
done
git -C "$ROOT" fetch -q origin gh-pages
echo "gh-pages now: $(git -C "$ROOT" log --oneline -1 origin/gh-pages) ($(git -C "$ROOT" rev-list --count origin/gh-pages) commit)"
