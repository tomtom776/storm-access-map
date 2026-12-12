# Decisions

Open choices resolved with a default so work could keep moving. Each entry: the choice, the default taken, why, and how to change it.

| # | Area | Decision | Why | How to change |
|---|------|----------|-----|---------------|
| D1 | Tooling | DuckDB pinned to 2.0.0; spatial/httpfs extensions installed from PyPI packages (`duckdb-extension-*`) instead of extensions.duckdb.org | The build container cannot reach extensions.duckdb.org; the PyPI packages are the same binaries | Unpin and let DuckDB `INSTALL spatial` normally on a machine with open internet |
| D2 | Data | Overture release 2026-11-18.0 (latest at build time) | Snapshot in time | Change `OVERTURE_RELEASE` in pipeline config |
| D3 | Repo | Repo is built locally; not pushed to GitHub | No GitHub credentials in the build container; creating a repo needs Thomas's account | See README "Publish to GitHub Pages" |
