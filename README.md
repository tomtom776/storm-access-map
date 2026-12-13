# Houston Post-Storm Route Planner (GIS capstone)

For each residential block in a pilot neighborhood (**Lindale Park** civic club, north of downtown
Houston), the map shows each street's place in the **road hierarchy** for getting out to a freeway after a storm
and how **exposed** it is to storm hazards: falling trees, flooding and utility poles. Each home gets
one route out to the nearest freeway on-ramp or feeder (I-45, I-610, I-10, I-69/US-59), with counts
of the hazards along it. Hazards are possible, not certain: nothing is ever marked closed and hazards
never change the route.

- `docs/` — brief, UX addendum, gold data contract (`docs/contract.md`)
- `pipeline/` — Python + Bash data pipeline, bronze → silver → gold (see `pipeline/README.md`)
- `web/` — MapLibre GL JS app (see `web/README.md`)
- `STATUS.md` — where things stand and what needs the project owner
- `DECISIONS.md` — every open choice resolved with a default; `REVIEW.md` — review rounds

## Run the pipeline (one command)

```bash
bash pipeline/run.sh                          # = uv run python -m pipeline.run --area "Lindale Park"
bash pipeline/run.sh --skip-bronze            # rebuild silver + gold from the cached downloads
bash pipeline/run.sh --refresh                # re-download every source
bash pipeline/run.sh --mapillary data/bronze/mapillary_poles.parquet   # add Mapillary poles
```

Python tooling is **uv** only (`pyproject.toml`, `uv.lock`). Downloads are cached in `data/bronze/`
(gitignored); scored data in `data/silver/` (gitignored); gold web outputs in `web/data/` (gitignored on `main`; published only on the `gh-pages` branch, restore steps in `.gitignore`). The run ends
with a self-check printout. Mapillary poles: `MAPILLARY_TOKEN=... uv run python -m pipeline.pull_mapillary_poles`
(token from the environment only; never commit it).

**tippecanoe**: the pipeline needs `tippecanoe` v2.x on PATH. In the build container v2.82.0 was
built from source (github.com/felt/tippecanoe, `make -j && make install` → `/usr/local/bin`). On a
Mac, `brew install tippecanoe` works too.

DuckDB 2.0.0's spatial/httpfs extensions come from the `duckdb-extension-*` PyPI packages
(DECISIONS D1) because extensions.duckdb.org was unreachable from the build container.

**Boulevards**: `pipeline/config/boulevards.csv` (`name,area_id,note`) lists streets to treat as
boulevards (crit_rank 2, label "Boulevard") inside a given area, e.g. `Avenue of Oaks Street,cc-567,esplanade`.
It ships empty; fill it from local knowledge and re-run with `--skip-bronze` (DECISIONS D33).

## Open the app locally

```bash
uv run python web/serve.py        # then open http://localhost:8000/
```

See `web/README.md` for URL options and the GitHub Pages build.

## Flood polygons (public since 2026-12-13)

By project decision, the smoothed HCFCD MAAPNext flood polygons are published while HCFCD's terms are pending
(this reverses the earlier "never public" rule; DECISIONS D85). They are written to
`web/data/flood.pmtiles` when `PUBLISH_FLOOD_POLYGONS = True` in `pipeline/common.py`; set it to
False and re-run (`bash pipeline/run.sh --skip-bronze`) to move them back to the gitignored
`web/private/`. The raw bronze downloads in `data/bronze/` stay out of git either way.
