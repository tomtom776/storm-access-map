# Houston utility poles

Utility poles that Mapillary detected in street-level imagery, for all 88 City of Houston Super
Neighborhoods. Built by `pipeline/pull_houston_utility_poles.py`, pulled 2026-12-13.

| File | Contents |
|---|---|
| `houston_utility_poles_15m.parquet` | GeoParquet points (EPSG:4326): `id`, `value`, `first_seen`, `last_seen`, `super_neighborhood_id`, `super_neighborhood` |
| `houston_super_neighborhoods.parquet` | Boundaries from the City of Houston (`COH_Super_Neighborhoods_view`) |

Detections within 15 m of each other are merged, keeping the most recently seen.

## Limits

- Many poles were last seen in 2012 or 2015, so some may have moved or gone.
- Some detections are false (for example, trees read as poles).
- The class does not separate electric poles from phone or cable poles.
- Coverage depends on where street-level photos exist.

Pole data from [Mapillary](https://www.mapillary.com/); keep that attribution when reusing it.

## Use in the storm access pipeline

The pipeline reads this file directly: `bash pipeline/run.sh` uses it when no
`data/bronze/mapillary_poles.parquet` or `--mapillary PATH` is given, and clips it to the pipeline's
scoring box (`BBOX` in `pipeline/common.py`). Clip to the whole box, not one super neighborhood:
pole percentiles are ranked across the box, so blocks outside a smaller clip would look pole-free.
