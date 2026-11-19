# M2 — Raster layers (silver/rasters)

Owner: M2 (Raster & Remote Sensing Engineer) · Contract: `docs/SCHEMA.md` §2 · Code: `src/m2_raster/`

> **Status.** All 12 products are produced and published on the **Golden Tile only**
> (`RUN_MODE=sample`, 7 H3 res-6 cells, 214.4 km²). Prod mode (full Randstad on the VM) is **not built yet**.
> Items marked **(pending M0)** are assumptions that need approval.

## 1. Common rules

- COG (`rio cogeo validate` = valid), EPSG:28992, float32, NoData `-9999`, native resolution preserved.
- Exception (approved by M0): `water_mask` is `uint8`, NoData `255`.
- Tile bbox is snapped outward to multiples of 30 m so the 5 m, 10 m and 30 m grids share one origin.
  Golden Tile bbox: `(129720, 448560, 148320, 466020)`; grids: 10 m = 1860×1746, 5 m = 3720×3492.
- Zero is not missing: missing data is NoData, never `0`.
- Every `.tif` has a sidecar `<name>.json` with exactly the fields of SCHEMA §2.2.
- Summer = June–August, 2022–2026 (NDVI, LST, water mask).
- Heavy computation runs in Google Earth Engine; raw Landsat/Sentinel scenes are never downloaded, only results.

## 2. Products

| Product | Source | Native → delivered | Unit / range | Golden Tile result |
|---|---|---|---|---|
| `ndvi` | Sentinel-2 SR Harmonized | 10 m → 10 m | index, [-1, 1] | -0.48..0.92, mean 0.605, 100% valid |
| `lst_c` | Landsat 8/9 C2 L2 | 100 m → 30 m | °C, [-10, 60] | 17.6..49.4, mean 28.4 |
| `water_mask` | Sentinel-2 SCL | 10 m → 10 m | uint8 {0, 1, 255} | water 2.3% |
| `rain_annual_mm` | ERA5-Land **(pending M0)** | 9000 m → 9000 m | mm/year, ≥0 | 936..957 |
| `rain_max_daily_mm` | ERA5-Land **(pending M0)** | 9000 m → 9000 m | mm, ≥0 | 15.3..15.6 |
| `air_no2` | RIVM GCN (WCS) | 1000 m → 1000 m | µg/m³, ≥0 | 8.1..26.1, mean 13.1 |
| `air_pm25` | RIVM GCN (WCS) | 1000 m → 1000 m | µg/m³, ≥0 | 8.7..11.2, mean 9.5 |
| `ndsm` | AHN DSM − DTM | 0.5 m → **5 m** | m, ≥0 | 0..145, mean 2.5, 96.1% valid |
| `flow_acc` | pysheds D8 | 5 m → 5 m | m², ≥0 | 25..5,781,825, 98.44% valid |
| `bluespot_depth` | pysheds, filled DTM − DTM | 5 m → 5 m | m, ≥0 (min 2 cm) | 0..6.94, 98.44% valid |
| `canopy_fraction` | nDSM | 5 m → 10 m | 0..1 | mean 0.342, 96.5% valid |
| `imperviousness` (P1) | Copernicus HRL IMD 2018 | 10 m → 10 m | %, [0, 100] | mean 21.6, 100% valid |

`dtm_5m` and `dsm_5m` are intermediate products (kept in `data/m2/work/`), not delivered.

## 3. Method per product

**ndvi** — Sentinel-2 SR Harmonized, SCL masks classes 3, 8, 9, 10, 11, summer median 2022–2026.

**lst_c** — `ST_B10 × 0.00341802 + 149.0 − 273.15`; cloud/shadow masked with `QA_PIXEL` (bits 0, 3, 4); summer median. Native TIRS is 100 m, delivered at 30 m, so the effective resolution is coarser than 30 m (stated in the sidecar).

**water_mask** — water where SCL = 6 in ≥ 50% of valid summer observations.

**rain_annual_mm / rain_max_daily_mm** — ERA5-Land, full years 2022–2025 (2026 is not complete). `rain_max_daily_mm` is the p95 of rainy days (≥ 1 mm) (assumption). CHIRPS is not used because it does not cover the Netherlands (50°S–50°N).

**air_no2 / air_pm25** — RIVM WCS layers `gcn__conc_NO2_2025` and `gcn__conc_PM25_2025`, native 1 km grid, no resampling.

**ndsm** — AHN `dsm_05m` − `dtm_05m` from PDOK WCS 1.0.0. The server aggregates 0.5 m to 5 m (closest to averaging; measured, documented in the sidecar). DTM gaps up to 8 px (~40 m) are filled with `fillnodata` (raw DTM 92.8% valid → 98.4%). Negative nDSM (0.37%) is set to 0 and recorded in `qa_report.json`.

**flow_acc / bluespot_depth** — pysheds (`fill_pits` → `fill_depressions` → `resolve_flats` → D8). RichDEM is not allowed.
- `flow_acc` = accumulated cell count × 25 m². Not filtered.
- `bluespot_depth` = filled DTM − original DTM; depth < 2 cm set to 0.
- **Polder flooding:** `fill_depressions` fills polders (below sea level). Without a filter, 42.3% of valid pixels were bluespot, 65% of the bluespot area was in components > 5 ha, the largest component was 1088 ha, max depth 12.7 m.
- **Filter (pending M0):** components larger than **1 ha** are removed; no depth cap (underpasses are real depressions). Result: 10.0% bluespot, p50 = 9 cm, p95 = 67 cm, max 6.94 m. A 5 ha threshold was tried first (14.7%) but still left field-sized components.

**canopy_fraction** — share of 5 m pixels with nDSM > 2 m inside each 2×2 block (10 m). A 10 m pixel is NoData if fewer than 2 of its 4 source pixels are valid (assumption). Buildings are **not** removed here; M3 removes them with the M1 mask.

**imperviousness** — Copernicus HRL Imperviousness Density **2018** (newer versions exist; year pending M0), read from the EEA ImageServer. Exported directly in EPSG:28992 at 10 m; the server reprojects (nearest neighbour), so pixels do not map 1:1 to the source grid. Raw U8 response kept in bronze. Values > 100 would be set to NoData; none occurred on the Golden Tile, so this rule has not been exercised.

## 4. Known limitations

- Golden Tile only; nothing was validated at Randstad scale or on the VM.
- Polder areas: flow paths in `flow_acc` follow the depression-filled DTM and are indicative only.
- `bluespot_depth` shows local micro-depressions only (by design of the 1 ha filter).
- `canopy_fraction` includes buildings taller than 2 m.
- `imperviousness` year and resampling differ from a native-grid delivery.
- Rain uses ERA5-Land (9 km), which is much coarser than the 5.5 km in SCHEMA.

## 5. Deviations from SCHEMA.md (to be updated by M0)

| SCHEMA says | Delivered | Status |
|---|---|---|
| `ndsm` 0.5 m | 5 m | M0 decided 5 m |
| float32 / NoData -9999 for all | `water_mask` uint8 / 255 | M0 approved |
| `rain_*` CHIRPS 5500 m | ERA5-Land 9000 m | pending M0 |
| `ndsm` unit/range "≥0 (raw; negatives flagged)" | negatives set to 0 and flagged in QA | consistent |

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

`finalize_hydro.py` reads the raw files from the last `hydro_bluespot.py` run; keep `BLUESPOT_MAX_AREA_HA` inside it equal to the `--max-area-ha` you used.

## 7. Publishing

Upload goes only through `lake.publish("silver", "rasters/<name>", files, "M2", extra)`.
`publish_m2.py` builds `product.json` and `qa_report.json` (SCHEMA §0.4), runs the contract checks, publishes, then uploads an empty `_SUCCESS` as the last object of the same `run_id=` folder.

```powershell
.venv\Scripts\python.exe src\m2_raster\publish_m2.py                          # dry run, uploads nothing
.venv\Scripts\python.exe src\m2_raster\publish_m2.py --upload --only <name>   # real upload, one product
```

- `lake.publish` refuses to overwrite and creates a new `run_id` on every call, so never re-run `--upload` for a product that is already published.
- `publish` stores the manifest in `_manifests/<product>/<run_id>.json` (outside the run folder). SCHEMA §0.5 names `_manifest.json` in the envelope — to be confirmed with M0.
- `publish_m2.py` replaces `get_container` at runtime with a client that has longer timeouts, 4 MB chunks and retries (large uploads failed with an SSL write error otherwise). `lake.py` is not modified.
- `product.json` values `version = v1`, `processing_version = m2_raster_v2` and several license strings are assumptions **(pending M0)**.

## 8. Tests

`tests/test_m2_rasters.py` — 7 tests on tiny rasters generated in code (COG + `check_raster`, sidecar fields, canopy rules, bluespot filters, product list). No GEE, Azure or network.

```powershell
.venv\Scripts\python.exe -m pytest tests\test_m2_rasters.py -q
```

Not covered by tests: anything that calls GEE, PDOK, RIVM, EEA or Azure (verified only by running on the Golden Tile).
