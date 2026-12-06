# M3 — H3 fusion

Owner: M3 · Contract: `docs/SCHEMA.md` §3 (v1.1) · Code: `src/m3_fusion/` · Stage: Golden Tile sample

## Products

| Product | What | Rows (Golden Tile) |
|---|---|---|
| `config/golden_tile_cells.json` | 12 res 6 cells, 4 res 5 processing tiles, 4116 res 9 cells | — |
| `config/randstad_tiles.yaml` | res 5 parents of every res 9 cell overlapping `randstad_land` (prod processing units) | 76 tiles, 102,982 res 9 cells |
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

The whole M3 → M4 chain in one command (sample on a laptop, `RUN_MODE=prod` on the Azure VM):

```bash
pip install -r infrastructure/requirements-m3.txt
.venv/bin/python src/m3_fusion/run_pipeline.py                                        # check stage, uploads nothing
RUN_MODE=prod .venv/bin/python src/m3_fusion/run_pipeline.py --upload --confirm-prod  # check stage, then M3 and M4 to gold
```

The check stage builds the master table, plans the upload (dry run), then builds and checks M4 on that local table
(`fetch_master.py --local`, marked `local:<sha>`, which `publish_m4.py` refuses). The upload stage starts only if
both QA reports are PASS: the lake has no Delete, so M4 is checked before M3 goes up. After the M3 upload, M4 is
rebuilt on the published run and published. `--only <steps>` runs part of it, `--dry-run` prints the commands.
In prod `build_master.py` resumes from its tile cache, so a stopped run can be started again with the same command.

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
| `green_m2_per_capita` | dissolved `green_public` area in the k=1 ring / ring population; NaN if ring population < 1. Ring cells outside the study area: prod counts them as 0 population / 0 green (decision D1), sample gives NaN (`ring_outside_study_area`) |
| `ring_partly_outside_aoi` | bool flag: the cell's k=1 ring has neighbours outside the study area (prod: the AOI; sample: the Golden Tile) |

`valid_pixel_frac_<x>` = valid covered area / cell area (minus masked area); NoData and "outside raster" both lower it.
`missing_reason_<x>` is filled only where the value is NULL (`no_valid_pixels`, `all_source_squares_suppressed`,
`no_population`, `ring_outside_study_area`, ...). Every rule is also stored in `product.json → aggregation_method`.

**A raster that is not there.** Two cases, both give NULL columns (never 0), `valid_pixel_frac_<x>` = 0 and
`n_contrib_<x>` = 0 for every cell:

| Case | `missing_reason_<x>` | qa_report | Publishable |
|---|---|---|---|
| The file is absent and nothing is declared | `input_raster_not_available` | `INCOMPLETE`, listed in `missing_inputs` | no, `publish_m3.py` refuses |
| Declared in `config/m3_inputs.yaml`: `{run_id: null, unavailable: <reason>}` | `<reason>` | `PASS`, listed in `declared_unavailable` | yes |

A declaration is a written decision that the upstream product does not exist for this run. It is refused if the
raster also has a `run_id`, if its file is present in `data/m3/.../in/raster/`, or for the `dtm` (the terrain columns
need it). `product.json` records it in `unavailable_inputs`, `aggregation_method` and `notes`.

Prod run of December 2026: `imperviousness` is declared `upstream_clms_outage` (CLMS/EEA download returns 403, M2
on Issue #16), so `imperv_frac` is NULL for all cells with `missing_reason_imperv_frac = upstream_clms_outage`.
When M2 delivers the raster: remove `unavailable`, pin the `run_id`, rebuild and publish a new run with
`--supersede` (the tile cache key includes the declaration, so every tile is recomputed).

## Processing tiles (H3 hierarchy, not geometry)

H3 is not geometrically nested: a res 9 cell can fall outside the hexagon of its own res 5 parent. The first
`randstad_tiles.yaml` (77 tiles, chosen by "res 5 hexagon intersects land") missed 1 tile whose children touch land
and kept 2 tiles without any child on land. Tiles are now the `h3.cell_to_parent(res 5)` of all res 9 cells that
overlap the AOI, so tile-by-tile processing covers every master-table cell exactly once (`tests/test_m3_tiles.py`).

## Green area

`green_m2_per_capita` dissolves `green_public` (`union_all`) before measuring area, so overlapping polygons are never
counted twice. Since 28 Nov M1 also delivers `green_public` as non-overlapping polygons (sum of `area_m2` = dissolved
area = 158.93 km²); `qa_report.json` records both numbers.

## QA (`qa_report.json`)

- `h3_id` unique and valid at res 9
- population conserved: Σ `pop_total` = Σ published squares × overlap share (±1 %)
- `tiled == monolithic`: the table computed per res 5 tile and concatenated equals the one-shot table

## Known limitations

- Golden Tile only. Res 9 children are not exactly nested in the res 6 hexagons, so outer-edge cells can be
  slightly under-covered by M1 vectors (which are clipped to the res 6 union).
- `green_m2_per_capita` is NaN on the outer ring of the Golden Tile (`ring_outside_study_area`: the neighbours have
  people, but no data in this run); `ring_partly_outside_aoi` marks these cells. In prod the AOI edge follows D1.
- `water_mask` and `rain_max_daily_mm` are not in SCHEMA 3.1 and are not aggregated.

## Status (26 Nov 2026)

All 19 inputs are read from published silver runs (pinned in `config/m3_inputs.yaml`, SHA-256 checked against each
run's `_manifest.json`). QA: PASS (unique/valid res 9 ids, population conserved −0.000002 %, tiled == monolithic over
4 res 5 tiles, no missing inputs). Published gold run ids are listed in the pull request.

Edge cells: the res 9 children slightly overflow the M2 tile bbox, so a few outer cells have low
`valid_pixel_frac_*` (min 0.14); their values come from the covered part only.
