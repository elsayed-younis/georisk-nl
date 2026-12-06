# M2 — Raster layers (silver/rasters)

Owner: M2 (Raster & Remote Sensing Engineer) · Contract: `docs/SCHEMA.md` §2 (v1.1) · Code: `src/m2_raster/`

> **Status (21 Nov 2026).** All 12 products are produced and published on the **Golden Tile only**
> (`RUN_MODE=sample`, **12 H3 res-6 cells**, 367.7 km²) to `silver/samples/rasters/<name>/`.
> Prod mode (full Randstad on the VM) is **not built yet** and needs M0 approval.

## 1. Common rules

- COG (`rio cogeo validate` = valid), EPSG:28992, float32, NoData `-9999`, native resolution preserved.
- Exception (SCHEMA v1.1): `water_mask` is `uint8`, NoData `255`.
- Tile bbox is snapped outward to multiples of 30 m so the 5 m, 10 m and 30 m grids share one origin.
  Golden Tile bbox: `(125580, 443190, 150120, 466020)` (24.5 × 22.8 km); grids: 10 m = 2454×2283, 5 m = 4908×4566, 30 m = 818×761.
- Golden Tile cells come from `src/common/tiles.py` (`golden_cells()`) and `config/golden_tile.yaml`; `config.py` reads both.
- Zero is not missing: missing data is NoData, never `0`.
- Every `.tif` has a sidecar `<name>.json` with exactly the fields of SCHEMA §2.2.
- Summer = June–August, 2022–2026 (NDVI, LST, water mask).
- Heavy computation runs in Google Earth Engine; raw Landsat/Sentinel scenes are never downloaded, only results.

## 2. Products

| Product | Source | Native → delivered | Unit / range | Golden Tile result |
|---|---|---|---|---|
| `ndvi` | Sentinel-2 SR Harmonized | 10 m → 10 m | index, [-1, 1] | -0.48..0.92, mean 0.619, 100% valid, 214 scenes |
| `lst_c` | Landsat 8/9 C2 L2 | 100 m → 30 m | °C, [-10, 70] | 17.6..61.5, mean 27.80, 100% valid, 137 scenes (rebuilt 26 Nov, see below) |
| `water_mask` | Sentinel-2 SCL | 10 m → 10 m | uint8 {0, 1, 255} | water 2.17% |
| `rain_annual_mm` | ERA5-Land Daily (ADR-018) | 9000 m → 9000 m | mm/year, ≥0 | 915.4..957.1, mean 940.95 |
| `rain_max_daily_mm` | ERA5-Land Daily (ADR-018) | 9000 m → 9000 m | mm, ≥0 | 14.93..15.96, mean 15.47 |
| `air_no2` | RIVM GCN (WCS) | 1000 m → 1000 m | µg/m³, ≥0 | 8.13..26.15, mean 12.74 |
| `air_pm25` | RIVM GCN (WCS) | 1000 m → 1000 m | µg/m³, ≥0 | 8.66..11.75, mean 9.50 |
| `ndsm` | AHN DSM − DTM | 0.5 m → **5 m** (ADR-019) | m, ≥0 | 0..175.9, mean 1.97, 96.32% valid |
| `flow_acc` | pysheds D8 | 5 m → 5 m | m², ≥0 | 25..10,492,200, 98.55% valid |
| `bluespot_depth` | pysheds, filled DTM − DTM | 5 m → 5 m | m, ≥0 (min 2 cm) | 0..6.94, 98.55% valid |
| `canopy_fraction` | nDSM | 5 m → 10 m | 0..1 | mean 0.276, 96.66% valid, 61.1% = 0, 16.7% = 1 |
| `imperviousness` (P1) | Copernicus CLMS IMD **2024** | 10 m → 10 m | %, [0, 100] | mean 16.06, 100% valid, 74.9% = 0, 0.9% = 100 |

`dtm_5m` and `dsm_5m` are intermediate products (kept in `data/m2/work/`), not delivered.

## 3. Method per product

**ndvi** — Sentinel-2 SR Harmonized, SCL masks classes 3, 8, 9, 10, 11, summer median 2022–2026. Download is split into 16 GEE windows (memory limit).

**lst_c** — `ST_B10 × 0.00341802 + 149.0 − 273.15`; cloud/shadow masked with `QA_PIXEL` (bits 0, 3 and 4 are masked; bits 1 and 2 are not masked, a decision whose effect was not measured); summer median. Native TIRS is 100 m, delivered at 30 m, so the effective resolution is coarser than 30 m (stated in the sidecar). Pixels outside the contract range [-10, 70] °C (SCHEMA v1.1) are set to **NoData, not clipped**. The first run (GEE, 21 Nov) used [-10, 60] and set 10 of 622,498 pixels (60.01 to 62.36 °C, maximum at RD (127275, 456825)) to NoData; these were checked on the maps and are real factory roofs. On 26 Nov `lst_c` was rebuilt with `export_lst_pc.py` (same USGS Landsat C2 L2 Tier 1 data read from Microsoft Planetary Computer, no GEE account needed; same mask, formula and summer median; 137 scenes vs 148 in the GEE catalogue): 0 pixels out of range, max 61.48 °C. Details in `data/m2/work/lst_qa_notes.json`, embedded in `qa_report.json`.

**water_mask** — water where SCL = 6 in ≥ 50% of valid summer observations.

**rain_annual_mm / rain_max_daily_mm** — ERA5-Land Daily Aggregated, full years 2022–2025 (1461 days), 9000 m (ADR-018; CHIRPS does not cover the Netherlands). `rain_max_daily_mm` is the p95 of days with ≥ 1 mm. 3×3 source cells cover the tile.

**air_no2 / air_pm25** — RIVM WCS layers `gcn__conc_NO2_2025` and `gcn__conc_PM25_2025`, native 1 km grid, no resampling.

**ndsm** — AHN `dsm_05m` − `dtm_05m` from PDOK WCS 1.0.0, delivered at 5 m (ADR-019). The server aggregates 0.5 m to 5 m. DTM gaps up to 8 px (~40 m) are filled with `fillnodata` (DTM valid 93.68% → 98.55%). Negative nDSM (91,017 px = 0.422%, minimum -6.77 m) is set to 0 and recorded in `ndsm_qa_notes.json` / `qa_report.json`. The maximum (175.9 m) was **not independently verified**.

**flow_acc / bluespot_depth** — pysheds (`fill_pits` → `fill_depressions` → `resolve_flats` → D8). RichDEM is not allowed. **Screening only (ADR-010).**
- `flow_acc` = accumulated cell count × 25 m². Not filtered (ADR-019).
- `bluespot_depth` = filled DTM − original DTM; depth < 2 cm set to 0.
- **Polder flooding:** `fill_depressions` fills polders (below sea level). Without a filter on the 12-cell tile (22.08 M valid pixels): 42.74% of valid pixels were bluespot, p50/p95/max = 0.32 / 1.59 / 12.72 m, 312,057 components, largest 1088 ha, 68.6% of the area in components > 5 ha.
- **Filter (approved, ADR-019):** components larger than **1 ha** are removed; no depth cap (underpasses are real depressions). 1,458 components removed. Result: 9.58% bluespot, p50 = 9 cm, p95 = 58 cm, max 6.94 m.
- `flow_acc` paths inside polders are indicative only.

**canopy_fraction** — share of 5 m pixels with nDSM > 2 m inside each 2×2 block (10 m). A 10 m pixel is NoData if fewer than 2 of its 4 source pixels are valid (assumption). Buildings are **not** removed here; M3 removes them with the M1 mask.

**imperviousness** — Copernicus CLMS Imperviousness Density **2024** (raster 10 m, EPSG:3035), tiles `CLMS_NVLCC_IMD_S2024_R10m_E39N32` and `..._E40N32`, downloaded **manually** from the CLMS Data viewer (EU Login account needed; job 17911). The original zips stay unmodified in bronze. `export_imperviousness.py` unzips them, reprojects to EPSG:28992 with nearest neighbour onto the Golden Tile 10 m grid (so pixels are not 1:1 with the source grid), mosaics the two tiles, sets codes > 100 and 255 to NoData, and stops without writing if tile coverage is below 99.9%. On the Golden Tile coverage was 100% and no value > 100 occurred, so the out-of-coverage rule was not exercised. The validation status of the 2024 product was not checked. The 2018 version was rejected by M0.

## 4. Known limitations

- Golden Tile only; nothing was validated at Randstad scale or on the VM.
- Polder areas: flow paths in `flow_acc` follow the depression-filled DTM and are indicative only.
- `bluespot_depth` shows local micro-depressions only (by design of the 1 ha filter).
- `canopy_fraction` includes buildings taller than 2 m.
- `imperviousness` resampling differs from a native-grid delivery.
- Rain is ERA5-Land at 9 km (coarse).
- `ndvi` took 431 s on the Golden Tile (GEE download), above the 5-minute target.
- `ndsm` maximum of 175.9 m is unverified.
- The prod run needs: Res 5 tiles, hydrology tile buffers (`fill_depressions` depends on tile edges), GEE memory and AHN download limits, a CLMS download (or API) for the whole Randstad, and Deallocate of the VM. None of this has been tried.

## 5. SCHEMA v1.1 status

SCHEMA v1.1 (branch `dev`) now matches the delivered products: `ndsm` 5 m (ADR-019), `water_mask` uint8/255, `rain_*` ERA5-Land 9000 m (ADR-018), `imperviousness` 2024 (2018 rejected). Open points for M0 are listed in §7.

## 6. How to run (Windows, from the repo root)

```powershell
.venv\Scripts\python.exe src\m2_raster\export_ndvi.py
.venv\Scripts\python.exe src\m2_raster\export_lst.py
.venv\Scripts\python.exe src\m2_raster\export_water_mask.py
.venv\Scripts\python.exe src\m2_raster\export_rain.py
.venv\Scripts\python.exe src\m2_raster\export_air.py
.venv\Scripts\python.exe src\m2_raster\export_ahn.py
.venv\Scripts\python.exe src\m2_raster\hydro_bluespot.py --max-area-ha 1
.venv\Scripts\python.exe src\m2_raster\finalize_hydro.py
.venv\Scripts\python.exe src\m2_raster\export_canopy.py
.venv\Scripts\python.exe src\m2_raster\export_imperviousness.py
```

- `finalize_hydro.py` reads the raw files from the last `hydro_bluespot.py` run; keep `BLUESPOT_MAX_AREA_HA` inside it equal to the `--max-area-ha` you used.
- The export scripts reuse raw pieces already in `data/m2/`. Before re-running on a different bbox, rename `data\m2`.
- `export_imperviousness.py` needs the two CLMS zips in `data/m2/bronze/imperviousness_sample/17911/Results/`.

## 7. Publishing

Upload goes only through `lake.publish("silver", "rasters/<name>", files, "M2", extra=..., run_mode=...)`.
In `RUN_MODE=sample`, `lake.publish` writes to `silver/samples/rasters/<name>/run_id=<id>/`, writes `_manifest.json` inside the run folder and uploads `_SUCCESS` automatically as the last object.

`publish_m2.py` per product:
- builds `product.json` (SCHEMA §0.4, with the official optional `notes` field; `version = v1`, `processing_version = m2_raster_v2`; licence wording from `docs/ATTRIBUTIONS.md`) and `qa_report.json` (contract checks + `qa_raster()` statistics),
- uploads 4 files + sidecar logic: `<name>.tif`, `<name>.json`, `product.json`, `qa_report.json`,
- always regenerates the `imperviousness` sidecar (an older one would describe the rejected 2018 data),
- stops if a sidecar checksum does not match its tif,
- refuses `--upload` when `RUN_MODE` is not `sample`,
- refuses to upload a product twice (local marker `data/m2/work/publish/<name>/published_manifest.json`).

```powershell
.venv\Scripts\python.exe src\m2_raster\publish_m2.py                          # dry run, uploads nothing
.venv\Scripts\python.exe src\m2_raster\publish_m2.py --upload --only <name>   # real upload, one product
```

- `lake.publish` refuses to overwrite and creates a new `run_id` on every call; there is no Delete permission. Never re-run `--upload` for a product that is already published.
- Uploads use `lake.publish` only (ADR-016); `publish_m2.py` does not patch or bypass `lake.py`. Large uploads (e.g. `ndsm`, `flow_acc`) failed with an SSL write error with the default client timeouts, so an issue was opened for M0 to extend the timeout centrally in `lake.py`.

### Published runs (21 Nov 2026, `silver/samples/rasters/<name>/`)

| Product | run_id |
|---|---|
| ndvi | `20261121T150438881Z-025a` |
| lst_c | `20261126T022416173Z-92b4` |
| water_mask | `20261121T150537556Z-e1d8` |
| rain_annual_mm | `20261121T150542637Z-167d` |
| rain_max_daily_mm | `20261121T150547628Z-3f93` |
| air_no2 | `20261121T150330779Z-9dec` |
| air_pm25 | `20261121T150552491Z-0ed2` |
| ndsm | `20261121T150559881Z-c1c9` |
| flow_acc | `20261121T150810003Z-92ff` |
| bluespot_depth | `20261121T150919186Z-7f23` |
| canopy_fraction | `20261121T150954922Z-dae0` |
| imperviousness | `20261121T151008131Z-ac62` |

Listing check: 12 runs, each with `.tif`, sidecar, `product.json`, `qa_report.json`, `_manifest.json`, `_SUCCESS`.

### Open points for M0

- `ndvi` runtime (431 s) is above the 5-minute limit.
- LST: closed. The 10 pixels above 60 °C are real; M0 widened the range to [-10, 70] (SCHEMA v1.1); `lst_c` was rebuilt on 26 Nov with it (0 pixels out of range).
- `ndsm` maximum 175.9 m not verified.
- `imperviousness` 2024 was downloaded manually (account required); the prod run needs a CLMS API or manual download for the whole Randstad.

## 8. Tests

`tests/test_m2_rasters.py` — 7 tests on tiny rasters generated in code (COG + `check_raster`, sidecar fields, canopy rules, bluespot filters, product list). No GEE, Azure or network. Last run: 7 passed.

```powershell
.venv\Scripts\python.exe -m pytest tests\test_m2_rasters.py -q
```

Not covered by tests: anything that calls GEE, PDOK, RIVM, CLMS or Azure (verified only by running on the Golden Tile).


---

## Prod run (Randstad, 2026-12-05)

Full-Randstad build on the Azure VM (Austria East), published from `dev` to `silver` with `lake.publish`.
Bbox EPSG:28992: 46230, 407370, 198150, 581520. Mask: `randstad_land` + 500 m. The numbers below come from each
product's `qa_report.json`. Coverage is the share of AOI pixels with a value.

| Product | Resolution | Type | Value range | Coverage of AOI |
|---|---|---|---|---|
| `ndvi` | 10 m | float32 | -0.78 .. 0.96 | 100% |
| `lst_c` | 30 m (native 100 m) | float32 | -7.13 .. 62.36 C | 99.995% |
| `canopy_fraction` | 10 m | float32 | 0 .. 1 | 95.38% |
| `ndsm` | 5 m | float32 | 0 .. 207.08 m | 94.96% |
| `dtm` (intermediate, also published) | 5 m | float32 | -11.40 .. 69.80 m | 97.37% |
| `flow_acc` | 5 m | float32 | 25 .. 31,973,800 m2 | 97.37% |
| `bluespot_depth` | 5 m | float32 | 0 .. 11.53 m | 97.37% |
| `water_mask` | 10 m | uint8 (NoData 255) | {0, 1} | 100% |
| `air_no2` | 1000 m | float32 | 4.67 .. 29.66 ug/m3 | 100% |
| `air_pm25` | 1000 m | float32 | 5.83 .. 14.75 ug/m3 | 100% |
| `rain_annual_mm` | 9000 m (ADR-018) | float32 | 879.4 .. 1052.0 mm/year | 72.94% |
| `rain_max_daily_mm` | 9000 m (ADR-018) | float32 | 13.97 .. 18.19 mm | 72.94% |
| `terrain_rgb` | zoom 8-13 (~11.7 m) | PMTiles, Mapbox terrain-rgb | - | - |

Notes:
- `lst_c`: 2 pixels below the plausible range ([-10, 70] C) were set to NoData. The maximum (62.36 C) is inside it.
- `rain_*`: 46 of 170 cells have no value (coastal cells masked as sea in ERA5-Land); approved by M0.
- `ndsm`: 0.95% of valid pixels were negative before clipping (down to -14.5 m); kept as raw and flagged.
- `dtm`: 15,200 pixels are below -7 m and were kept as in the source; not verified as real pits or AHN artifacts.
- `terrain_rgb`: NoData (water gaps, outside the AOI) is written as 0 m. Display only, not for analysis. Published under
  `tiles/terrain_rgb`.
- `flow_acc` and `bluespot_depth`: 76 of 76 hydrology tiles succeeded; the 1 ha component filter (ADR-019) was applied.

### Bluespot review on the full Randstad

Checked on an overview (factor 64, 320 m pixels), so indicative only:
- 97% of pixels are zero; p99 = 0.15 m; p99.9 = 1.0 m.
- 255 connected components deeper than 0.5 m; the largest is about 20 ha. No sign of polder-wide flooding.
- At native 5 m, 5,788 pixels are deeper than 5 m (isolated deep pits).
- Not verified: whether the deepest values (2.7 to 3.6 m and the 11.5 m maximum) are real pits or AHN artifacts.
  The check was not repeated on the Golden Tile alone.
- Status in `qa_report.json`: `reviewed with caveats`.

### Not delivered: `imperviousness` (P1)

The CLMS token request returned `403 Forbidden` (an nginx HTML page, not an OAuth error). On 2026-12-06 the
`land.copernicus.eu` site showed a "Temporary disruption" page, which is the likely cause (not confirmed). M0 approved
delivering without it: in M3 `imperv_frac` stays NULL with a `missing_reason` (no imputation). If CLMS recovers, the
product will be built and published as v1.1.

### Published run_ids (silver)

| Product | Path | run_id |
|---|---|---|
| `air_no2` | rasters/air_no2 | 20261205T205838358Z-123d |
| `air_pm25` | rasters/air_pm25 | 20261205T205839453Z-300b |
| `rain_annual_mm` | rasters/rain_annual_mm | 20261205T205840512Z-1fb0 |
| `lst_c` | rasters/lst_c | 20261205T205842338Z-d247 |
| `dtm` | rasters/dtm | 20261205T205900180Z-7ee8 |
| `terrain_rgb` | tiles/terrain_rgb | 20261205T205941842Z-6748 |
| `ndsm` | rasters/ndsm | 20261205T205955069Z-d0c3 |
| `canopy_fraction` | rasters/canopy_fraction | 20261205T210017722Z-72d3 |
| `ndvi` | rasters/ndvi | 20261205T210024692Z-81db |
| `rain_max_daily_mm` | rasters/rain_max_daily_mm | 20261205T210036777Z-6620 |
| `flow_acc` | rasters/flow_acc | 20261205T211349960Z-7a8b |
| `bluespot_depth` | rasters/bluespot_depth | 20261205T211408178Z-1166 |
| `water_mask` | rasters/water_mask | 20261205T221551421Z-adfd |

Raw sources were archived to `bronze` (`m2_air`, `m2_rain_annual_mm`, `m2_rain_max_daily_mm`, `m2_lst`, `m2_ahn`,
`m2_ndvi`, `m2_water_mask`); the run_ids are in `published_run_ids.json` on the VM and in Issue #16.

