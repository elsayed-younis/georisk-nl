# M2 — Prod mode design (full Randstad)

Owner: M2 · Branch: `feature/m2-prod` · Status: **DESIGN ONLY. No prod code is run and no VM is started until M0 gives the go**
(after the Golden Tile products pass end-to-end QA in M3 and M4, per `docs/WORKFLOW.md` §2).

> Everything below marked **(estimate)** is extrapolated from ONE Golden Tile run and may be wrong by a large factor.
> Everything marked **(unmeasured)** has never been tried. Nothing here has been tested at Randstad scale.

## 1. What we know

| Item | Value | Source |
|---|---|---|
| AOI | Randstad land, ~8,850 km², `silver/aoi/randstad_land` (M1) | `config/aoi.yaml`, ADR-017 |
| Golden Tile | 12 cells, 367.7 km², bbox 24.5 × 22.8 km | measured |
| Scale factor | ~24× in area (8,850 / 367.7); bbox-pixel factor depends on the AOI bbox (unknown until M1 publishes it) | computed |
| Processing tiles | H3 res 5, expected 33–55, **list is empty today** (`config/randstad_tiles.yaml`, filled by M3) | repo |
| Publishing | `RUN_MODE=prod` → `silver/rasters/<name>/run_id=.../` via `lake.publish` (writes `_manifest.json` and `_SUCCESS` itself) | `lake.py`, WORKFLOW §3 |
| M2 Azure scope | `bronze` + `silver`, no Delete | WORKFLOW §3 |

## 2. Dependencies (blocking)

1. M1 publishes `silver/aoi/randstad_land` (defines the area).
2. M3 fills `tiles_res5` in `config/randstad_tiles.yaml`.
3. M0 go signal (after M3/M4 finish the Golden Tile).
4. M0 decisions in section 9.

## 3. Per-product strategy

| Product | Sample today | Prod plan | Main risk |
|---|---|---|---|
| ndvi, lst_c, water_mask | GEE, 620×620 px windows, 4 workers, resume | Same code, target area = AOI bbox (snapped to 30 m). Windows run over the whole bbox | GEE time and quota (unmeasured at this scale) |
| rain_annual_mm, rain_max_daily_mm | ERA5-Land, 3×3 px | Same code, larger bbox (a few pixels) | none expected |
| air_no2, air_pm25 | RIVM WCS 1 km, 24×26 px | Same code, larger bbox | none expected |
| ndsm (+ dtm_5m, dsm_5m) | PDOK WCS, 25 windows of 1000×1000 px, 5 m | Same windows over the AOI bbox; resume per window | PDOK rate limits / failures at ~20× the requests (unmeasured) |
| flow_acc, bluespot_depth | pysheds on the whole sample DTM in one pass | **Open: see section 4** | RAM and tile-boundary artifacts |
| canopy_fraction | 2×2 block mean of nDSM | Same, but process in row strips (never load the full nDSM) | RAM if loaded whole |
| imperviousness | Manual CLMS "Download by area", 2 tiles (E39N32, E40N32), 40 MB | Manual download for the AOI bbox (several EEA 100 km tiles), then the same mosaic/reproject script. Expiry of the link is 3 days | Needs the user's CLMS account; no credentials in chat or repo |

Target area: `config.py` gets a function that returns the bbox for the current `RUN_MODE`
(sample → Golden Tile, prod → AOI bbox). The `NotImplementedError("prod mode ...")` guards in the export scripts are removed only when M0 approves.

## 4. Hydrology (the hard part)

`fill_depressions` depends on what is inside the DEM. Cutting the DEM into tiles changes depressions and flow near tile edges.

| Option | Idea | Pros | Cons |
|---|---|---|---|
| A. One pass over the whole AOI | Same code as sample | No boundary artifacts, simplest | RAM may be too large |
| B. One pass per province (NH, ZH, UT, FL) | Provinces as large blocks | Smaller RAM, few boundaries | 3 boundaries to handle; province edges cut catchments |
| C. Res 5 tiles with a buffer | Process each tile + buffer, crop to the tile | Small RAM, parallel | A buffer fixes only edge effects smaller than the buffer; large catchments are still cut |

**Measured on the Golden Tile** (`hydro_bluespot.py --max-area-ha 1`, DTM 4908 x 4566 = 22.4 M pixels, 22.1 M valid):

| Metric | Value |
|---|---|
| Peak working set (RAM) | 2.37 GB (about 106 bytes per pixel) |
| Peak committed memory | 3.25 GB (about 145 bytes per pixel) |
| float32 variant (peak RAM / committed) | 2.11 GB / 2.99 GB, results identical |
| Time | about 60 s without writing; `fill_depressions` 30.7 s |
| Test machine | 15.8 GB RAM |

**Extrapolation (estimate, assumes memory grows linearly with pixel count; not tested at scale).** The AOI bbox pixel count is unknown until M1 publishes the AOI, so there are two bounds:
- If pixels scale with land area (24x): about 57 GB RAM / 78 GB committed.
- If the AOI bbox is about 100 x 100 km (400 M pixels at 5 m, an assumption): about 42 GB RAM / 58 GB committed.

Consequences (estimate):
- **Option A** needs a VM with roughly 64-96 GB RAM (with margin). This PC safely handles only about 50-75 M pixels (roughly 1,250-1,900 km² at 5 m).
- **Option C** (one Res 5 tile of about 250 km² plus a buffer, about 10-15 M pixels) needs about 1.5-2.2 GB, so it fits easily, but it must handle tile boundaries.
- **Option B** depends on province sizes (not computed).
- Switching the `float64` arrays to `float32` was measured on the Golden Tile (separate test script, the published `hydro_bluespot.py` is unchanged): peak RAM 2.11 GB (about 94 bytes per pixel), peak committed 2.99 GB. `flow_acc` and `bluespot_depth` are identical pixel by pixel to the float64 run (max difference 0.0). Saving is only about 11%: most memory is inside pysheds. Linear extrapolation (estimate, one data point): about 50 GB RAM / 72 GB committed at 24x pixels, so option A still needs a big-RAM VM.

**Decision rule:** if M0 allows a VM with about 96 GB RAM, use option A (simplest, no boundary artifacts). Otherwise use option C, with a buffer and an explicit check of results near tile edges. This is open question 2 in section 9.

Whichever option is used, the 1 ha area filter (ADR-019) is applied on the final stitched result, not per tile, so components split by a boundary are not mis-sized.

## 5. Output layout (needs M0/M3 decision)

SCHEMA §2 defines one product path per raster (`silver/rasters/ndvi`), so the default is **one mosaic COG per product** for the whole AOI bbox, written window by window (bounded RAM).
Alternative: one COG per Res 5 tile. This affects M3's zonal statistics, so it is an open question (section 9).
Default for areas outside the AOI but inside the bbox: keep real values (no masking); M3 uses `coverage_fraction`. (assumption)

Size estimate for the mosaic at 5 m **(estimate)**: if the AOI bbox is about 100 × 100 km, that is 20,000 × 20,000 = 400 M pixels, about 1.6 GB per float32 raster uncompressed. This depends on the real AOI bbox.

## 6. Publishing and gating

- `publish_m2.py` today refuses `--upload` unless `RUN_MODE=sample`. For prod this check is replaced by an explicit flag that must be typed by hand (e.g. `--confirm-prod`) plus `RUN_MODE=prod`. Never default.
- One `lake.publish` per product (`rasters/<name>`), with `product.json`, `qa_report.json`, sidecar. Prod `qa_report.json` carries `run_mode=prod` and the AOI/tile list used.
- There is no Delete, so a bad prod run cannot be removed by us. Therefore: full local QA (`qa_raster()` plus visual preview plus counts) **before** any prod upload, and upload one product first.
- Raw archive to bronze (AHN windows, GEE exports, CLMS zips): **pending M0** (question already sent). No bronze upload script exists yet; when approved it uses `lake.publish("bronze", ...)` only.

## 7. VM

- Size, region and cost limits: **not defined** (ask M0). RAM is the main requirement (section 4).
- Local disk must hold bronze raw plus work plus silver for one full run (estimate: tens of GB; unmeasured).
- Every download step already resumes (`gee_utils` skips tiles that exist), so an interrupted run can restart.
- Run order matches the Golden Tile: GEE products → AHN → hydrology → canopy → imperviousness → QA → publish.
- Deallocate the VM when finished or idle, and report the cost to M0.

## 8. Time estimates (rough, one data point each)

| Step | Golden Tile | Prod **(estimate)** | Basis |
|---|---|---|---|
| ndvi | 431 s | ~2–3 h if it scales linearly with area | single run; GEE load may differ |
| lst_c, water_mask | 7 s (tiles cached) / 194 s | water_mask ~1.5–2 h | single run |
| AHN download (DTM + DSM) | ~80 s | ~30–40 min if PDOK keeps up | single run |
| hydrology | under 2 min | 40–60 min if it scales linearly | fill_depressions was 32 s; may be worse than linear |
| canopy_fraction, imperviousness | seconds | minutes | single run |

These are NOT commitments. GEE quotas, PDOK limits and VM RAM can change them completely.

## 9. Open questions for M0

1. Deliver one mosaic COG per product, or one COG per Res 5 tile? (affects M3)
2. VM size and cost limits? Is a big-RAM VM allowed (needed for hydrology option A)?
3. Do M3/M4 want the whole bbox or an AOI-masked raster?
4. Bronze: archive raw during prod only, or also for the sample? (already asked)
5. Imperviousness for the AOI: is a manual CLMS download (user account) acceptable, or should an API token be provisioned through `.env`?
6. Who generates the final `randstad_tiles.yaml` and when (M3 after M1 AOI)?

## 10. Implementation plan (nothing runs before the go)

1. DONE: peak RAM of the Golden Tile hydrology measured (section 4).
2. DONE (test script only): `float32` hydro arrays give identical results (pixel by pixel) and about 11% less memory. Adopt `float32` in `hydro_bluespot.py` as part of the prod code.
3. `config.py`: `target_area()` by `RUN_MODE`, reading AOI/tiles only from the repo and the lake.
4. Row-strip canopy; a prod mosaic writer (windowed COG writer).
5. Prod gating in `publish_m2.py` (`--confirm-prod`).
6. Dry-run the prod code path on a **small area** (for example 2 res-5 tiles) locally.
7. Wait for M0 go, then the VM run, one product first.
