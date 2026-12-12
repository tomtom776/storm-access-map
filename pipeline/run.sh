#!/usr/bin/env bash
# One-command pipeline run. Passes all arguments through, e.g.
#   bash pipeline/run.sh --area "Lindale Park" --refresh
set -euo pipefail
cd "$(dirname "$0")/.."
command -v tippecanoe >/dev/null || { echo "tippecanoe not found (needs v2.x on PATH)"; exit 1; }
exec uv run python -m pipeline.run "$@"
