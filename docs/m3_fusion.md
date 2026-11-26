# M3 — H3 fusion

Owner: M3 · Contract: `docs/SCHEMA.md` §3 (v1.1) · Code: `src/m3_fusion/` · Stage: Golden Tile sample

## Products

| Product | What | Rows (Golden Tile) |
|---|---|---|
| `config/golden_tile_cells.json` | 12 res 6 cells, 4 res 5 processing tiles, 4116 res 9 cells | — |
| `config/randstad_tiles.yaml` | res 5 tiles intersecting `randstad_land` (prod processing units) | 77 tiles |
| `gold/master/h3_cells` | `h3_id`, `resolution`, `area_m2`, `coverage_fraction`, geometry (EPSG:28992) | 4116 |
| `gold/master/master_table` | one row per res 9 cell, SCHEMA 3.1 columns + `valid_pixel_frac_*`, `n_contrib_*`, `missing_reason_*`, `source_run_ids` | 4116 |
| `gold/master/building_cell_map` | `identificatie` → `h3_id` (centroid rule) | see qa_report |

## Pipeline

```bash
.venv/bin/python src/m3_fusion/fetch_inputs.py        # silver runs from config/m3_inputs.yaml -> data/m3/in (SHA-256 checked)
.venv/bin/python src/m3_fusion/generate_tiles.py      # config/randstad_tiles.yaml
.venv/bin/python src/m3_fusion/build_cells.py         # golden_tile_cells.json + h3_cells
.venv/bin/python src/m3_fusion/build_master.py        # master_table + building_cell_map + QA
.venv/bin/python src/m3_fusion/publish_m3.py          # dry run; --upload to publish to gold (sample)
```

`config/m3_inputs.yaml` pins the silver `run_id` of every input. `run_id: null` means the input is not published
yet: `fetch_inputs.py` then copies the local build and `source_run_ids` records `local:<sha256[:12]>`.

## Aggregation rules

| Column | Rule |
|---|---|
| `pop_total` | area-weighted CBS 100 m squares (`inhabitants × overlap / 10 000`); `-99997` squares contribute NULL, never 0; NaN if every overlapping square is suppressed; 0 if no square overlaps (CBS publishes inhabited squares only) |
| `pop_suppressed_squares` | count of suppressed squares overlapping the cell |
| `n_buildings`, `mean_height_m`, `building_volume_m3` | buildings assigned by centroid (`h3.latlng_to_cell`) |
| `built_ratio` | geometric overlay: footprint area in the cell / cell area |
| fine rasters (`ndvi`, `ndsm`, `flow_acc`, `bluespot`, `canopy`, `imperviousness`) | every touched pixel, weighted by covered share (exactextract) |
| `lst_mean_c` | pixel-centre inclusion (SCHEMA 3.1) |
| `no2_ugm3`, `pm25_ugm3`, `rain_annual_mm` | `all_touched=True` (1000 m / 9000 m pixels are larger than a res 9 cell), weighted by covered share |
| `canopy_fraction` | pixels whose centre lies in an M1 building are excluded (not 0); fraction computed on the rest |
| `imperv_frac` | imperviousness % / 100 |
| `svc_hospital_m` | straight snap (centroid -> nearest node) + drive-network distance (m) to the nearest hospital; NaN if the centroid is > 1000 m from any node or no path |
| `pop_share_within_15min` | population-weighted share of squares with `hospital_drive.within_15min` |
| `green_m2_per_capita` | dissolved `green_public` area in the k=1 ring / ring population; NaN if ring population < 1 |

`valid_pixel_frac_<x>` = valid covered area / cell area (minus masked area); NoData and "outside raster" both lower it.
`missing_reason_<x>` is filled only where the value is NULL (`no_valid_pixels`, `all_source_squares_suppressed`,
`no_population`, `ring_outside_golden_tile`, ...). Every rule is also stored in `product.json → aggregation_method`.

## QA (`qa_report.json`)

- `h3_id` unique and valid at res 9
- population conserved: Σ `pop_total` = Σ published squares × overlap share (±1 %)
- `tiled == monolithic`: the table computed per res 5 tile and concatenated equals the one-shot table

## Known limitations

- Golden Tile only. Res 9 children are not exactly nested in the res 6 hexagons, so outer-edge cells can be
  slightly under-covered by M1 vectors (which are clipped to the res 6 union).
- `green_m2_per_capita` is NaN on the outer ring of the tile (neighbours have no population data).
- `water_mask` and `rain_max_daily_mm` are not in SCHEMA 3.1 and are not aggregated.

## Status (26 Nov 2026)

Pipeline runs end-to-end on the Golden Tile; QA passes (unique/valid res 9 ids, population conserved −0.000002 %,
tiled == monolithic over 4 res 5 tiles). **Not published yet:** 7 of 11 raster inputs (`ndvi`, `ndsm`, `flow_acc`,
`bluespot_depth`, `canopy_fraction`, `imperviousness`, `rain_annual_mm`) are only in silver and the current silver SAS
is rejected (AuthenticationFailed), so `qa_report.json` says `INCOMPLETE` and `publish_m3.py` refuses the table.
With a working silver SAS (Read + List) run `fetch_inputs.py` then `build_master.py` again.
