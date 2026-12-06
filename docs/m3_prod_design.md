# M3 — Prod design (full Randstad, H3 res 9)

Owner: M3 · Contract: `docs/SCHEMA.md` §3 (v1.1) · Code: `src/m3_fusion/` · Status: **DESIGN ONLY**

> Nothing here has been run at Randstad scale. **(estimate)** = extrapolated from the Golden Tile or from
> M2's `docs/m2_prod_design.md`; **(unmeasured)** = never tried. No prod upload until M0 gives the go
> (`docs/WORKFLOW.md` §2: after M3/M4 finish the Golden Tile end to end).

## 1. Scope

| | Golden Tile (done) | Prod (this design) |
|---|---|---|
| Cells | 4116 res 9 (children of 12 res 6) | **103,065** res 9 overlapping `randstad_land` (`config/randstad_tiles.yaml`) |
| Processing tiles | 4 res 5 | **77** res 5 (1 – 2401 cells each) |
| Inputs | `silver/samples/...` | `silver/...` prod runs from M1 and M2 |
| Outputs | `gold/samples/master/{h3_cells,master_table,building_cell_map}` | `gold/master/{h3_cells,master_table,building_cell_map}` |
| Columns, rules | SCHEMA §3.1 – 3.3 | **unchanged**: the same per-cell logic (`build_master.compute`) |

The aggregation rules do not change. Prod changes only *which cells* are processed, *how inputs are read*
(by tile window instead of whole files), and *where outputs go*.

## 2. What the current code assumes (must change)

| Where | Assumption | Prod change |
|---|---|---|
| `build_cells.py` | cells = `golden_cells_res9()` (hard-coded) | **done (step 1):** `m3_utils.universe()` by `RUN_MODE`: Golden Tile, or `aoi_cells(randstad_land)` checked against `randstad_tiles.yaml` |
| `zonal.read()` | loads a whole raster into memory | **done (step 2):** `read(path, bounds=...)` reads the pixel window (tile bbox + 1 pixel margin). The `ndsm` / `flow_acc` / `bluespot` mosaics are ~1,058 M px at 5 m, ~4.2 GB uncompressed each (M2 §6), so they can't be loaded whole |
| `load_inputs()` | loads every vector whole | **done (step 3):** `load_vectors()` reads vectors once (no rasters); `tile_inputs()` subsets population and buildings by the cells' bbox, green by bbox + 1 km, canopy-mask buildings by the raster window |
| `hospital_distance()` | Dijkstra inside `compute()` (per tile) | **done (step 3):** `hospital_network()` runs one multi-source Dijkstra for all tiles; `hospital_distance()` only looks it up |
| `green_per_capita()` | ring outside the universe → NaN `ring_outside_golden_tile` | **done (step 3):** pass 1 computes `pop_total` for all cells (tile by tile); pass 2 reads neighbours from it. **Edge rule done (D1):** prod counts ring cells outside the AOI as 0 population / 0 green; sample keeps NaN, reason renamed `ring_outside_study_area` (D5); flag column `ring_partly_outside_aoi` in both modes |
| `fetch_inputs.py` | rasters always `run_mode="sample"`; one `run_id` per input | **done (step 1):** `config/m3_inputs.yaml` → `prod:` section; prefix from each pin's `run_mode`; no local fallback in prod |
| `publish_m3.py` | `run_mode="sample"` hard-coded | **done (step 5):** `RUN_MODE=prod` plus `--confirm-prod` to upload (same rule as M1); the dry run needs no flag; the default stays sample |
| `notes` / QA strings | "Golden Tile", "4116" | **done (step 4):** `master_notes()` / building-map notes by mode and cell count; sample notes unchanged |

## 3. Pipeline (prod)

```text
# every script runs with RUN_MODE=prod in the environment (as in M1/M2); prod data lives in data/m3/prod/
fetch_inputs.py                  # silver prod runs -> data/m3/prod/in (SHA-256 vs _manifest.json)
generate_tiles.py                # unchanged; re-run only if the AOI run changes
build_cells.py                   # h3_cells for 103,065 cells (coverage_fraction vs randstad_land)
build_master.py                  # pass 1: population for all cells
                                 # global: hospital Dijkstra (node -> m)
                                 # pass 2: per res 5 tile -> data/m3/work/prod/tiles/<tile>.parquet  (resumable)
                                 # concat -> master_table + building_cell_map, QA
publish_m3.py    --upload --confirm-prod
```

`src/m3_fusion/run_pipeline.py` runs these steps and the M4 steps in order, with M4 checked on the local master
table before anything is uploaded (see `docs/m3_fusion.md`). Inputs as of 6 Dec 2026: the 6 M1 and 12 M2 prod runs
are pinned in `config/m3_inputs.yaml`; `imperviousness` is declared `upstream_clms_outage` (§7 table below predates
this).

**Per tile (pass 2):**
1. cells = children of the tile ∩ universe;
2. vectors: `sindex.query(tile_bbox + buffer, predicate="intersects")`, with a buffer of one res 9 ring
   (~400 m) for green, so a cell's k=1 ring is complete;
3. rasters: `rasterio` window over the tile bbox, snapped to the pixel grid, plus 1 pixel (coarse: 1 pixel = 1 km / 9 km);
4. `compute(cells, inputs_for_tile, universe)`, the same function as the Golden Tile;
5. write `tiles/<tile>.parquet` together with the input hashes. On a re-run, a tile whose parquet exists with the same
   hashes is skipped (resume after a crash, no recompute).

**Cross-tile correctness:**

| Column | Why it is safe across tile edges |
|---|---|
| `n_buildings`, `mean_height_m`, `building_volume_m3`, `building_cell_map` | centroid → exactly one cell, so exactly one tile |
| `built_ratio`, `pop_total` | per-cell geometric overlay; the tile load takes every feature that *intersects* the tile's cells |
| raster columns | per-cell exactextract; the window covers every cell of the tile (+1 px) |
| `svc_hospital_m` | global Dijkstra, independent of tiles |
| `green_m2_per_capita` | ring population from pass 1 (all cells); green loaded with a 1-ring buffer |

## 4. QA (prod `qa_report.json`)

| Check | Rule |
|---|---|
| Coverage | union of the tile parquets == the 103,065 universe; every `h3_id` once; valid at res 9 |
| `h3_cells` | `coverage_fraction` > 0 for every row (the universe is "overlaps land"); Σ area_m2 vs union area (no overlap) |
| Population | Σ `pop_total` vs Σ published squares × overlap share: **±1 %** overall **and per tile** |
| Driver regression | the prod driver (windowed reads, per-tile vectors, global Dijkstra) run on the **Golden Tile sample inputs** must equal the published sample `master_table` (rtol 1e-6). This keeps "tiled == monolithic" honest for the new code path |
| Golden Tile cross-check | prod values on the 4116 Golden Tile cells vs the sample table: distribution of differences per column, **reported, not pass/fail** (inputs differ: mosaic vs tile run, LST range 60 → 70 °C). It catches window misalignment |
| Completeness | `missing_inputs` empty; no `local:` in `source_run_ids` |
| Edge cells | count of cells with `valid_pixel_frac_* < 0.5`, by column (coast, AOI border) |

`tests/`: a new unit test for the window snapping (a cell on a window edge gets the same pixels as from the
whole array), and a driver test on 2 small synthetic tiles.

## 5. Size and time **(estimate)**

| Item | Estimate | Basis |
|---|---|---|
| Master table | 103,065 rows × ~60 columns ≈ 30–60 MB parquet | Golden Tile × 25 |
| `h3_cells` | ~103 k polygons, ~20–40 MB | Golden Tile × 25 |
| `building_cell_map` | a few million rows (Randstad share of 3D BAG) | **unmeasured** until M1 prod |
| Inputs to download | ~5–10 GB (5 m mosaics compress well outside the AOI) | M2 §6 |
| RAM per tile | 2401 cells ≈ 252 km²; 5 m window ≈ 10 M px ≈ 80 MB float64 per raster, plus exactextract | **(estimate)** well under 4 GB |
| RAM global | road graph + buildings index: a few GB | **unmeasured** |
| Time | Golden Tile × ~25 cells, minus the 75 repeated Dijkstra runs | **unmeasured**; measure on the first 2 tiles |

M3 does **not** need the Azure VM (no hydrology, windowed reads only). Proposal: run on a laptop with ≥16 GB RAM
and ~20 GB free disk; fall back to M2's VM if pass 2 does not fit. See decision D4.

## 6. Decisions (all approved by M0, 3 Dec 2026, PR #17)

| # | Question | M3 proposal (approved) |
|---|---|---|
| D1 | `green_m2_per_capita` where the k=1 ring leaves the AOI (coast, province border). Today it is NaN; in prod that blanks every border cell | neighbours **outside the AOI count as population 0 and green 0** (the AOI is the study area). `ring_partly_outside_aoi` is recorded as a flag column, not as NaN. **Done** in `green_per_capita(outside_as_zero=...)` (prod only: the Golden Tile edge is not the study-area edge) |
| D2 | Hospitals just outside the AOI: is M1's prod `services` / `road_graph_drive` extent AOI + 5 km? | yes: same 5 km buffer as the graph, otherwise edge cells get a wrongly long `svc_hospital_m`. M1 builds it (#16) |
| D3 | Raster stats for partly-land cells: over the whole cell (current: sea/outside pixels are NoData and lower `valid_pixel_frac`) or over the land part only | keep the current rule (whole cell); M4 can filter on `valid_pixel_frac_*` / `coverage_fraction`. No code change |
| D4 | Where M3 prod runs | laptop (no VM cost); VM only if pass 2 does not fit |
| D5 | `missing_reason` value `ring_outside_golden_tile` | rename to `ring_outside_study_area` in both modes (M4 must not depend on the old string). **Done**; M4 reads no `missing_reason_*` string |

## 7. Dependencies (gating)

| Needed | Owner | Status (3 Dec 2026) |
|---|---|---|
| Prod `silver/vector/{buildings,population_100m,services,green_public}`, `silver/network/road_graph` (drive), `silver/access/hospital_drive` for the whole AOI | M1 | **not started**: M1's build scripts are sample-only; no reply on #16 since 28 Nov |
| prod raster mosaics in `silver/rasters/<name>/` (one COG per product, fine masked to AOI + 500 m, coarse `all_touched`): all 12 per the charter; M3 aggregates **10** (`ndvi`, `lst_c`, `ndsm`, `flow_acc`, `bluespot_depth`, `canopy_fraction`, `imperviousness`, `air_no2`, `air_pm25`, `rain_annual_mm` → 11 columns, `bluespot_depth` gives max and mean) | M2 | **design only** (`feature/m2-prod`, 23 Nov, not merged); VM size waiting for M0 |
| Prod go | M0 | after M4/M5 validate the Golden Tile |
| `silver/aoi/randstad_land` | M1 | **done** (prod run `20261121T212022536Z-0afb`) |

## 8. Work plan (M3)

Everything up to step 5 can be built and tested **now on the Golden Tile sample inputs**, without waiting for M1/M2 prod.

| Step | Work | Done when |
|---|---|---|
| 1 | `RUN_MODE` in `m3_utils`; cell universe (golden / randstad); `m3_inputs.yaml` `prod:` section; mode-aware fetch prefix; `build_master` / `publish_m3` refuse prod until steps 3 / 5 | **done**: `tests/test_m3_mode.py`; sample `h3_cells` byte-identical to `dev` on a synthetic AOI |
| 2 | Windowed raster reads in `zonal.py` + window-snapping test | **done**: `zonal.read(path, bounds=...)`; `tests/test_m3_window.py` (same stats as the whole raster in all 3 modes, with the building mask, coarse pixels, raster edges) |
| 3 | Tile driver: pass 1 population, global Dijkstra, per-tile vectors, resumable tile parquets | **done in code**: `build_master.run_tiles()` / `tile_inputs()`; the sample tiled check now runs this driver; `tests/test_m3_driver.py` (169 real cells over 3 tiles, synthetic inputs: driver == monolithic, cache reuse and invalidation, ring/mask subsets). Run on the real Golden Tile inputs (3 Dec 2026): QA PASS, `tiled_equals_monolithic: true`, 4 tiles, population −0.000002 % |
| 4 | Prod QA (§4) and mode-driven `notes` | **done in code**: `RUN_MODE=prod build_master.py` runs the tile driver (cache in `data/m3/prod/work/tiles`) and writes coverage, population ±1 % overall and per tile, edge-cell counts, local-input flag and the Golden Tile cross-check (reads `data/m3/out/master_table` if present); clean stop on missing inputs. Tests: prod and sample `main()` end to end on synthetic inputs, QA helpers |
| 5 | `RUN_MODE=prod publish_m3.py` (dry run) / `--upload --confirm-prod` | **done in code**: the dry run plans `gold/master/...` (`lake.publish` routes `run_mode=prod` there); upload needs `--confirm-prod`, a PASS `qa_report` and the same run mode; `--allow-local-inputs` refused in prod; upload log `data/m3/prod/work/run_ids.json`. `tests/test_m3_publish.py` (fake `lake.publish`, no lake access). **No prod upload until M0's go** |
| 6 | Dry run on 2 real tiles (one coastal, one inland) when M1/M2 prod inputs exist; measure RAM and time | numbers replace the estimates in §5 |
| 7 | Full prod run → QA → M0 review → publish (new run_ids, never overwrite) | gold prod runs listed in the PR |

Steps 1–5: one PR to `dev`, after the intent is posted on #16.
