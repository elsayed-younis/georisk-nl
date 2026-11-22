# M2 — Prod mode design (full Randstad)

Owner: M2 · Branch: `feature/m2-prod` · Revision 2.1 (M0 decisions integrated, real AOI numbers added, review fixes)
Status: **DESIGN ONLY. No prod code is run and no VM is started until M0 gives the go**
(after the Golden Tile products pass end-to-end QA in M3 and M4, per `docs/WORKFLOW.md` §2).

> **(estimate)** = extrapolated from ONE Golden Tile run, may be wrong by a large factor.
> **(unmeasured)** = never tried. Nothing here has been tested at Randstad scale.
> Memory is quoted in GiB (1024³ bytes). `measure_peak_ram.py` divides by 1024**3 but prints the label "GB" (checked).

## 1. Facts

| Item | Value | Source |
|---|---|---|
| AOI | `silver/aoi/randstad_land`, run `20261121T212022536Z-0afb`, EPSG:28992, 4 rows (provinces), **8,850.3 km²** land (FL 1,468 / NH 2,861 / UT 1,554 / ZH 2,967) | M1 product.json, qa_report.json |
| AOI bounds | (46752, 407884, 197632, 581000) = **150.9 × 173.1 km** | measured from the parquet |
| AOI bbox + 500 m margin, snapped to 30 m | (46230, 407370, 198150, 581520) = 151.9 × 174.2 km | computed |
| Pixels of that bbox | **1,058 M at 5 m**, 265 M at 10 m, 29 M at 30 m | computed |
| Land / bbox | land is about one third of the bbox | computed |
| Golden Tile | 12 cells, 367.7 km², DTM 4908 × 4566 = 22.4 M px | measured |
| Processing tiles | H3 res 5, M3 fills `config/randstad_tiles.yaml` after M1's AOI PR is merged (expected 33–55) | M0, repo |
| Publishing | `RUN_MODE=prod` → `silver/rasters/<name>/run_id=.../` via `lake.publish` (writes `_manifest.json` and `_SUCCESS` itself) | `lake.py`, WORKFLOW §3 |
| M2 Azure scope | `bronze` + `silver`, no Delete | WORKFLOW §3 |

## 2. M0 decisions (reply of 22 Nov 2026)

1. **VM:** budget is fine (100 USD credit, up to about 15–20 USD for the full run). Auto-shutdown and Deallocate right after the run are mandatory. **Check the Azure vCPU quota first.** If a 96–128 GB RAM VM is allowed: whole AOI at once. If the account is limited to 4 vCPU (E4s_v5, 32 GB): split hydrology into 3–4 large overlapping macro-blocks (or Res 5 tiles) of about 20 GB each, with a 2–3 km real-data buffer and a **mandatory seam test**.
2. **Delivery:** one mosaic COG per product (12 files in `silver/rasters/<name>/`).
3. **Masking:** fine rasters (5, 10, 30 m) are masked to NoData outside `randstad_land` + 500 m. Coarse rasters (air 1 km, rain 9 km): NoData where the pixel does not touch `randstad_land` (`all_touched=True`).
4. **Bronze:** raw files are archived in both stages: `bronze/samples/m2_<source>` for the sample, `bronze/m2_<source>` for prod, via `lake.publish("bronze", ...)`.
5. **Imperviousness:** prod must use the CLMS API (keys only in `.env`, never in Git), with rate limiting and backoff retries. Design a fallback official source (CDSE/Copernicus) if it raises reliability. No manual browser download in prod.
6. **Tiles:** M1 already uploaded the AOI; after M1's PR is merged M3 generates `randstad_tiles.yaml` and tells M2.

## 3. Dependencies (blocking)

1. M1's AOI PR merged and M3's `randstad_tiles.yaml` filled (the AOI itself is already readable in silver).
2. M0 go signal after M3/M4 finish the Golden Tile.
3. Azure vCPU quota check (M2, from the Azure account).
4. A CLMS API key from the M2 CLMS account (never pasted in chat or Git).

## 4. Hydrology (the hard part)

`fill_depressions` depends on everything inside the DEM, so cutting it into blocks changes depressions and flow near block edges.

### 4.1 Measured on the Golden Tile (`hydro_bluespot.py --max-area-ha 1`, 22.4 M px, 22.1 M valid)

| | float64 | float32 |
|---|---|---|
| Peak working set (RAM) | 2.37 GiB (about 114 B/px) | 2.11 GiB (about 101 B/px) |
| Peak committed | 3.25 GiB (about 156 B/px) | 2.99 GiB (about 143 B/px) |
| Time | about 60 s without writing; `fill_depressions` 30.7 s | about the same (`fill_depressions` 30.7 s) |

float32 saves only about 11%, and `flow_acc` and `bluespot_depth` were pixel-identical to float64 (max difference 0.0). It does not change any VM decision. `hydro_bluespot.py` itself is still float64.

### 4.2 Whole AOI in one pass (option A): high risk, not recommended

1,058 M px at 5 m is 47× the Golden Tile. **(estimate, linear)** about 112 GiB RAM and 153 GiB committed (float64), or about 100 GiB and 140 GiB with float32. Committed is a Windows pagefile metric; what must fit in physical RAM is the working set. With float32 that is about 100 GiB, which is possible on a 128 GB VM but with a very small margin. The linear extrapolation comes from one data point and can be wrong by a large factor (`fill_depressions` may scale worse than linearly). So option A is high risk and not recommended. If the quota allows a 128 GB VM, M0 decides whether to accept the small margin.

### 4.3 Block layouts on the real AOI (planning script, buffer 3 km, **estimates** at about 156 B/px committed)

| Layout | Blocks touching the AOI | Pixels per block | Committed per block | Total pixels processed |
|---|---|---|---|---|
| Square blocks, 40 km core | 15 | 85 M | ~12 GiB | 1,270 M |
| Square blocks, 50 km core | 10 | 125 M | ~18 GiB | 1,254 M |
| Square blocks, 60 km core | 9 | 174 M | ~25 GiB | 1,568 M |
| **H3 res 5 tiles** | **43** (centre inside the AOI; M3's list may differ) | **22 M** | **~3.3 GiB** | 926 M |

(Three of the square blocks in every layout have less than 10% land.)

Tile selection note: the 43 count uses cells whose centre is inside the AOI. A coastal or border cell whose centre is outside the AOI can still contain AOI land, which would then be left uncovered. The tile list must contain every Res 5 cell that **intersects** the AOI (M3's list is the reference; the count may be higher than 43). **(my reasoning; to be checked against M3's list)**

### 4.4 Recommendation

**Default: H3 res 5 tiles with a 3 km buffer.** Each tile (with buffer) has about the same pixel count as the Golden Tile run (22 M), so its cost (about 1 minute, 3.25 GiB) is measured on one similar-size tile (Utrecht, Windows), not extrapolated by area. Terrain (polders, coast, many NoData pixels) can change `fill_depressions` time and memory, and a Linux VM may report memory differently. Re-measure on the first real tile. It fits a 4 vCPU / 32 GB VM, and 3–4 tiles can run in parallel (about 10 GiB). Fallbacks: 50 km square blocks (about 18 GiB each, sequential, fewer seams) or, if a large VM is allowed, fewer and bigger blocks.

Tile rules: tile cores are the H3 cells themselves; each output pixel belongs to exactly one tile (pixel-centre rule), and buffers and windows are snapped to multiples of 30 m so the 5, 10 and 30 m grids stay aligned in the mosaic.

### 4.5 Seam risks and the mandatory seam test

- A buffer fixes edge effects in depression filling, but **it cannot restore flow that comes from far upstream**. Large rivers crossing a block edge will probably have a truncated `flow_acc` even with 3 km. **(my reasoning from how accumulation works; not tested)**
- The 1 ha filter (ADR-019): a component of 1 ha or less always lies inside the buffered block of the block that owns its centre, so the filter can be applied per buffered block and then cropped to the core. **(hypothesis, to be verified by the seam test)** Components larger than 1 ha are removed either way.
- **Seam test (local, before any VM):** run the hydrology on the Golden Tile DTM as one block (monolithic, already done) and as two or more blocks with a 3 km buffer, then compare `flow_acc` and `bluespot_depth` along the cut lines (pixel differences, count of changed pixels, max difference). The Golden Tile has the same pixel count as a prod tile, so the sub-blocks used in this test are smaller than a prod tile and have more cut lines per area, which makes it a harsher test. The result decides between tiles and larger blocks and is reported to M0.

## 5. Per-product strategy

| Product | Sample today | Prod plan | Main risk |
|---|---|---|---|
| ndvi, water_mask (10 m), lst_c (30 m) | GEE windows of 620×620 px, 4 workers, resume | Same code over the AOI bbox (+500 m margin, snapped to 30 m); mask outside the AOI afterwards | GEE time and quota (unmeasured) |
| rain_*, air_* | ERA5-Land 3×3 px; RIVM WCS 24×26 px | Same code, bigger bbox; coarse mask with `all_touched=True` | none expected |
| ndsm (+ dtm_5m, dsm_5m) | PDOK WCS, 25 windows of 1000×1000 px | Same windows over the bbox (about 1,058 M px), resume per window; mask afterwards | PDOK limits and failures at about 47× the requests (unmeasured) |
| flow_acc, bluespot_depth | pysheds, one pass | Per tile or block, see section 4 | seams, RAM |
| canopy_fraction | 2×2 block mean of nDSM | Same, in row strips (never load the whole nDSM) | RAM if loaded whole |
| imperviousness | manual CLMS download, 2 tiles | **CLMS API** (M0), keys in `.env`, rate limiting and backoff, then the same mosaic/reproject code | API behaviour not checked yet; needs a key from the M2 CLMS account |

Masking uses `silver/aoi/randstad_land` (M1's output), read-only. It is read with `duckdb` + `shapely`, which are already installed, so no new dependency is needed.

Order: hydrology runs on the unmasked DTM and the AOI mask is applied to its outputs afterwards (masking first would cut flow paths at the AOI edge). `water_mask` (uint8) is masked to 255, not -9999.

## 6. Output layout

One mosaic COG per product for the whole bbox (+500 m margin), written window by window so memory stays bounded. Uncompressed size at 5 m: about 4.2 GB per float32 raster (1,058 M px); the large NoData areas compress well. The 10 m and 30 m products are 1 GB and 0.1 GB uncompressed.

## 7. Publishing and gating

- `publish_m2.py` refuses `--upload` unless `RUN_MODE=sample`. For prod: `RUN_MODE=prod` plus a hand-typed `--confirm-prod`. Never a default.
- One `lake.publish` per product (`rasters/<name>`) with `product.json`, `qa_report.json` and the sidecar. The prod `qa_report.json` records `run_mode=prod`, the AOI `run_id` and the tile/block list used.
- No Delete: a bad prod run cannot be removed by us. So: full local QA (`qa_raster()`, previews, counts) **before** any prod upload, and one product first.
- **Raw archive to bronze in both stages (M0):** a bronze upload script (does not exist yet). Sample: `bronze/samples/m2_<source>` (AHN windows, GEE tiles, CLMS zips). Prod: `bronze/m2_<source>`. One `lake.publish` call per source, so all its files share one `run_id`. Before writing the script, read `lake.py`: if `RUN_MODE=sample` already prefixes `samples/` automatically for bronze, the path would become `bronze/samples/samples/...` **(unchecked)**. Uploading the CLMS zips also makes the `notes` of the published sample `imperviousness` true.

## 8. VM

- Check the vCPU quota first. Example from M0: E4s_v5 = 4 vCPU, 32 GB.
- Budget up to about 15–20 USD for the full run; auto-shutdown and Deallocate when finished or idle; report the cost to M0.
- **Open choice:** only hydrology needs RAM. The GEE and CLMS steps are network-bound and could run on the local PC (15.8 GB) to save VM hours; the VM would then run the hydrology. But M0 asked for the full raw prod archive to be uploaded to bronze directly from the VM, so downloading on the PC would need a second upload path or a long upload from home. To be decided with M0 (cost, simplicity and the raw-archive rule).
- Disk: raw + work + silver for one run, tens of GB **(unmeasured)**.
- Every download step resumes (existing tiles are skipped), so an interrupted run can restart.

## 9. Time estimates (rough, one data point each, NOT commitments)

| Step | Golden Tile | Prod (estimate, linear in pixels) |
|---|---|---|
| ndvi | 431 s | about 5–6 h (47× the pixels) |
| water_mask | 194 s | about 2.5 h |
| lst_c | about 24 s download | about 20 min |
| AHN download (DTM + DSM) | about 80 s | about 1 h if PDOK keeps up |
| hydrology (43 tiles) | about 1 min per 22 M px tile | about 45–60 min serial; about 15–25 min with 3–4 in parallel |
| canopy, imperviousness, air, rain | seconds | minutes (imperviousness API time unknown) |

These can change completely with GEE quotas, PDOK limits and VM RAM.

## 10. Implementation plan (nothing runs before the go)

1. **Seam test on the Golden Tile (local)** (section 4.5).
2. `config.py`: target area by `RUN_MODE` (sample: Golden Tile; prod: AOI bbox + margin); the `NotImplementedError` guards stay until M0 approves.
3. AOI masking (fine: AOI + 500 m; coarse: `all_touched=True`).
4. Windowed mosaic COG writer; canopy in row strips.
5. Hydrology tile driver (buffer, crop to core, stitch) + seam report, using `float32` arrays (identical results on the Golden Tile, about 11% less memory).
6. Bronze upload scripts (sample first, no re-upload of anything already published), after checking how `lake.py` routes bronze in sample mode.
7. CLMS API client (keys from `.env`, rate limiting, backoff) after reading its documentation.
8. `--confirm-prod` gating in `publish_m2.py`.
9. Dry-run the whole prod code path on a small area (2 res-5 tiles) locally.
10. Wait for M0's go, then the VM, one product first.

## 11. Open items

- **M2:** Azure vCPU quota; CLMS API key and API behaviour; seam test.
- **M0:** confirm the corrected hydrology numbers: option A is high risk even on 128 GB; at about 20 GB per block you need about 10 blocks of 50 km core, while 3–4 blocks would be about 40–50 GiB each (estimate), or 43 Res 5 tiles at about 3.3 GiB (final list from M3); where the GEE/CLMS steps may run (PC or VM), given M0's request to upload the raw prod archive from the VM.
- **M3:** `randstad_tiles.yaml` after M1's AOI PR is merged.
