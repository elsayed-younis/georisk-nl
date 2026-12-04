# M2 — Prod mode design (full Randstad)

Owner: M2 · Branch: `feature/m2-prod` · Revision 2.4 (adds: Azure VM size / region checks, bronze upload of all Golden Tile sources, seam_test.py in repo; rev 2.3 was: M0 decisions on 9 km buffer / bronze / LST range, CLMS API results)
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

## 2.1 M0 follow-up decisions (23 Nov 2026 session, after the seam test)

| # | Decision | Status |
|---|---|---|
| 1 | **Hydrology prod:** H3 res 5 tiles, chosen by cells that **intersect** `randstad_land` (not by cell centre only). **Buffer 9 km approved, conditional on a successful dry-run on 2 res 5 tiles** (one inland, one coast / large basin) **and measured real RAM** before the full run. On a 32 GB VM: **1-2 workers at most**. Expected time 2-3 h is accepted | decided, conditional |
| 2 | **Upload:** option (a): only the raw files go to `bronze/samples/m2_<source>` by script. The 12 published silver runs are **not** re-uploaded (M3 is already working on them) | decided |
| 3 | **imperviousness prod:** CLMS API only (no manual upload). The manual sample zips are **not** uploaded. Run the API script on the Golden Tile and upload automatically to `bronze/samples/m2_imperviousness` | decided, **done** (see section 12) |
| 4 | **bronze in prod:** everything on the VM directly (GEE / CLMS / AHN download -> bronze -> processing -> silver) | decided |
| 5 | **LST valid range [-10, 70]** (10 pixels at 60.01-62.36 C were checked on the maps: real factory roofs); applied in prod, the Golden Tile is not re-run. ndvi and ndsm are closed. The 8,255 figure was cleaned to 8,850 in the docs | decided |
| 6 | M1 uploads the AOI PR; M3 generates `randstad_tiles.yaml` with the intersection rule after M0 merges the AOI PR | **open, waiting** |
| 7 | VM: 100 USD credit, 15-20 USD accepted, auto-shutdown and Deallocate mandatory. **Check the vCPU quota** (4 vCPU / 32 GB is the assumption) | quota checked, **32 GB size not deployable**, see 2.2 (waiting for M0) |

## 2.2 VM decision and Azure checks (22-23 Nov 2026) - rev 2.4

**M0 decision (22 Nov):** hydrology prod VM = `Standard_E4ds_v4` (4 vCPU / 32 GiB / 150 GiB temp SSD for work files), fallback `Standard_E4as_v4`, on **my** subscription (Azure for Students, 100 USD credit). M0's cost estimate is 3-6 USD. Auto-shutdown and Deallocate are mandatory. Option A (whole AOI at once) is closed. No VM until: M1's AOI PR, M3's `randstad_tiles.yaml` (intersection rule), and M0's go.

**What was checked in the Azure Portal (no VM was created, no repo change):**

1. Azure CLI is not installed, so the SKU check M0 suggested (`az vm list-skus`) was done through the Portal (Create VM page) instead.
2. Region `Germany West Central` returns "No results" in the Region box. Typing `Europe` lists only 5 regions: North Europe, West Europe, France Central, Norway East, Switzerland North. **Inference (no explicit message): Germany West Central is not allowed for this subscription.** The quota check in `v16.md` section 6 was done on Germany West Central, so it does not apply to the create-VM regions.
3. Quota (CSV export) is identical in all 5 regions: Total Regional vCPUs = 6, Spot = 3, EASv4 / EDSv4 / ESv3 / Ev3 / Ev4 = 4 vCPU each, every E v5/v6/v7 family = 0.
4. `Standard_E4ds_v4` in West Europe: "Size not available", reason `NotAvailableForSubscription`, "Find deployable options" found nothing. So the quota is enough but the size itself is blocked for this subscription. Specs shown: 4 vCPU, 32 GiB, 150 GiB local, about 252.58 USD/month. The other E-series sizes tried were also not usable (exact list not recorded).
5. Unfiltered size list: the sizes that are actually deployable are **B-series v2 only**: B2ts_v2 (2 vCPU / 1 GiB), B2ls_v2 (2 / 4), B2s_v2 (2 / 8), B4ls_v2 (4 / 8), **B4s_v2 (4 / 16 GiB, about 140 USD/month)**. The rest are blocked: Size not available, Insufficient quota (family or regional), Unsupported availability zone (zone 1).
6. Constrained-vCPU sizes (e.g. DS14-4_v2: 4 vCPU / 112 GiB, 1108 USD/month; E16-4ds: 4 vCPU / 128 GiB) appear in the list. Their blocking reason was **not checked**. Even if deployable, the price makes them impractical. (From general knowledge, not verified: the regional quota counts the constrained vCPU, the family quota counts the parent family, which is probably 0 here.)

**Consequence:** a 32 GiB VM is not available on this subscription. The largest deployable size is 16 GiB. The hydrology estimate is about 9-10 GiB per worker (float64) or 8.5-9 GiB (float32) for a res 5 tile + 9 km buffer **(estimate, never measured on Linux or on a 64 M px tile)**, so 16 GiB may be enough for **one** worker with a narrow margin, and not for two.

**Reported to M0 (23 Nov), waiting for a decision.** Options given: (a) M0 creates the VM on his subscription; (b) request a quota or restriction increase on mine (not guaranteed for a student subscription); (c) B4s_v2 with 1 worker on res 5 tiles after a dry-run with measured RAM, and if that is not enough, smaller tiles (res 6), which is a design change that needs M0's approval. M2 does not change the design on its own.

## 3. Dependencies (blocking)

1. M1's AOI PR merged and M3's `randstad_tiles.yaml` filled (the AOI itself is already readable in silver).
2. M0 go signal after M3/M4 finish the Golden Tile.
3. Azure VM: quota checked, but no 32 GiB size is deployable on the student subscription (see 2.2). **M0 must decide** (his subscription, quota increase, or B4s_v2 16 GiB with 1 worker).
4. CLMS service key file (done: authentication works; the file lives outside the repo, its path is given by `CLMS_SERVICE_KEY_FILE` in `.env`, never pasted in chat or Git).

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

**Default: H3 res 5 tiles with a buffer of at least 9 km (proven on one cut only, see 4.5).** The earlier 3 km buffer is NOT enough (seam test). With a 9 km buffer a tile is about 40 km wide, roughly 64 M px, so its cost is about 3x the Golden Tile run (1 minute, 3.25 GiB at 22 M px): **(estimate)** about 9-10 GiB committed (float64) or 8.5-9 GiB (float32) per tile and about 3 minutes. Not measured on a 64 M px tile. Terrain (polders, coast, many NoData pixels) can change `fill_depressions` time and memory, and a Linux VM may report memory differently. Re-measure on the first real tile. It should still fit a 4 vCPU / 32 GB VM, but only 2 tiles in parallel (about 20 GiB) **(estimate)**; the dry-run on 2 tiles must measure real RAM first. Fallbacks: 50 km square blocks (about 18 GiB each, sequential, fewer seams) or, if a large VM is allowed, fewer and bigger blocks.

Tile rules: tile cores are the H3 cells themselves; each output pixel belongs to exactly one tile (pixel-centre rule), and buffers and windows are snapped to multiples of 30 m so the 5, 10 and 30 m grids stay aligned in the mosaic.

### 4.5 Seam risks and the mandatory seam test

- A buffer fixes edge effects in depression filling, but **it cannot restore flow that comes from far upstream**. Large rivers crossing a block edge will probably have a truncated `flow_acc` even with 3 km. **(my reasoning from how accumulation works; not tested)**
- The 1 ha filter (ADR-019): a component of 1 ha or less always lies inside the buffered block of the block that owns its centre, so the filter can be applied per buffered block and then cropped to the core. **(hypothesis, to be verified by the seam test)** Components larger than 1 ha are removed either way.
- **Seam test (local, done on the Golden Tile):** the DTM (4908 x 4566 px) was cut into a west and an east block at column 2454 and compared with the full published result (`seam_test.py`, report: `data/m2/work/seam/seam_report.json`).

| Buffer | flow_acc: changed px | bluespot_depth: changed px (crossed 2 cm) | Where |
|---|---|---|---|
| none | 1,397,140 (6.3% of 22,084,633 valid) | 143,153 (6.8%) | along the cut |
| 3 km | 103,606 (0.47%) | 7,424 (0.35%) | zero beyond 3 km from the cut |
| 6 km | 103,822 | 8,307 | zero beyond 3 km from the cut; max flow_acc diff about 1.74 M m2 |
| **9 km** | **0** | **0** | no differences, no flips, no nodata mismatch at any distance |

  - **3 km (M0's earlier proposal) is not enough. 6 km is not enough either.** 9 km is the smallest buffer tested that gives a pixel-identical result.
  - **Limits of this result:** one cut, one area (Utrecht, flat inland). Coast, large river basins and polders may need more than 9 km. 9 km is a proven minimum for this case, not a guarantee for the whole AOI. The test is also a block cut, not a Res 5 tile layout.
  - **Unknown:** whether the bluespot differences come from the fill itself or from the 1 ha filter applied per block (the hypothesis above is still unconfirmed; the 9 km result does not separate the two).
  - **Next:** dry-run on 2 real Res 5 tiles with a 9 km buffer (one inland, one coast / large basin; compare against a larger buffer, e.g. 12 km, on the coastal or river tile) and measure real RAM and time. M0 approved 9 km only on condition that this dry-run succeeds; on a 32 GB VM use 1-2 workers at most.

## 5. Per-product strategy

| Product | Sample today | Prod plan | Main risk |
|---|---|---|---|
| ndvi, water_mask (10 m), lst_c (30 m) | GEE windows of 620×620 px, 4 workers, resume | Same code over the AOI bbox (+500 m margin, snapped to 30 m); mask outside the AOI afterwards | GEE time and quota (unmeasured) |
| rain_*, air_* | ERA5-Land 3×3 px; RIVM WCS 24×26 px | Same code, bigger bbox; coarse mask with `all_touched=True` | none expected |
| ndsm (+ dtm_5m, dsm_5m) | PDOK WCS, 25 windows of 1000×1000 px | Same windows over the bbox (about 1,058 M px), resume per window; mask afterwards | PDOK limits and failures at about 47× the requests (unmeasured) |
| flow_acc, bluespot_depth | pysheds, one pass | Per tile or block, see section 4 | seams, RAM |
| canopy_fraction | 2×2 block mean of nDSM | Same, in row strips (never load the whole nDSM) | RAM if loaded whole |
| imperviousness | manual CLMS download, 2 tiles (job 17911) | **CLMS API** (M0): `clms_client.py`, service key file outside the repo, backoff, then the same mosaic/reproject code (255 = NoData). Works on the Golden Tile, see section 12 | rate limit and max bbox size unknown; the API returns whole 100x100 km tiles; a whole-AOI request is untested |

Masking uses `silver/aoi/randstad_land` (M1's output), read-only. It is read with `duckdb` + `shapely`, which are already installed, so no new dependency is needed.

Order: hydrology runs on the unmasked DTM and the AOI mask is applied to its outputs afterwards (masking first would cut flow paths at the AOI edge). `water_mask` (uint8) is masked to 255, not -9999.

## 6. Output layout

One mosaic COG per product for the whole bbox (+500 m margin), written window by window so memory stays bounded. Uncompressed size at 5 m: about 4.2 GB per float32 raster (1,058 M px); the large NoData areas compress well. The 10 m and 30 m products are 1 GB and 0.1 GB uncompressed.

## 7. Publishing and gating

- `publish_m2.py` refuses `--upload` unless `RUN_MODE=sample`. For prod: `RUN_MODE=prod` plus a hand-typed `--confirm-prod`. Never a default.
- One `lake.publish` per product (`rasters/<name>`) with `product.json`, `qa_report.json` and the sidecar. The prod `qa_report.json` records `run_mode=prod`, the AOI `run_id` and the tile/block list used.
- No Delete: a bad prod run cannot be removed by us. So: full local QA (`qa_raster()`, previews, counts) **before** any prod upload, and one product first.
- **Raw archive to bronze in both stages (M0):** a bronze upload script (`src/m2_raster/bronze_upload.py`; imperviousness only so far, AHN windows and GEE exports are not covered yet). Sample: `bronze/samples/m2_<source>` (AHN windows, GEE tiles, CLMS zips). Prod: `bronze/m2_<source>`. One `lake.publish` call per source, so all its files share one `run_id`. Checked (22 Nov): `lake.publish` adds `samples/` automatically only for containers other than bronze, so for bronze the product string `samples/m2_<source>` is written by hand and the path does not double. `lake.publish` also writes `_manifest.json` and `_SUCCESS` itself (no manual `_SUCCESS`). `bronze_upload.py` is a dry-run by default, needs `--upload`, refuses anything except `RUN_MODE=sample`, scans text files for secrets and keeps a marker so a source is never uploaded twice. First real upload (imperviousness): `bronze/samples/m2_imperviousness/run_id=20261122T170044669Z-abf8` (`task_45084955747.zip` + `request.json`). This was the first Azure upload with the `lake.py` that includes the Issue #10 fix. Uploading the CLMS zips also makes the `notes` of the published sample `imperviousness` true.

## 8. VM

- **Status (rev 2.4):** M0 chose `Standard_E4ds_v4` (4 vCPU / 32 GiB), but it returns `NotAvailableForSubscription` on my student subscription. Largest deployable size found: `B4s_v2` (4 vCPU / 16 GiB). Waiting for M0 (section 2.2). Nothing in this design is final until RAM is measured on the target VM.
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
| hydrology (43 tiles, 9 km buffer) | about 1 min per 22 M px | **(estimate)** about 64 M px per tile, about 3 min each; roughly 2-3 h serial, about 1-1.5 h with 2 in parallel. Not measured |
| canopy, imperviousness, air, rain | seconds | minutes (imperviousness API time unknown) |

These can change completely with GEE quotas, PDOK limits and VM RAM.

## 10. Implementation plan (nothing runs before the go)

1. **Seam test on the Golden Tile (local)**: done (section 4.5). Result: buffer of at least 9 km.
2. `config.py`: target area by `RUN_MODE` (sample: Golden Tile; prod: AOI bbox + margin); the `NotImplementedError` guards stay until M0 approves.
3. AOI masking (fine: AOI + 500 m; coarse: `all_touched=True`).
4. Windowed mosaic COG writer; canopy in row strips.
5. Hydrology tile driver (9 km buffer, crop to core, stitch) + seam report, using `float32` arrays (identical results on the Golden Tile, about 11% less memory).
6. Bronze upload scripts (sample first, no re-upload of anything already published): `lake.py` routing checked; `bronze_upload.py` supports `--source all`; all 8 Golden Tile sources are on `bronze/samples/` (do not re-upload). Still to add: prod routing (`bronze/m2_<source>`) for the VM.
7. CLMS API client: `src/m2_raster/clms_client.py` done and run on the Golden Tile (22 Nov); a prod-scale request (whole AOI), rate limits and max bbox size are still unmeasured.
8. `--confirm-prod` gating in `publish_m2.py`.
9. Dry-run the whole prod code path on a small area (2 res-5 tiles) locally.
10. Wait for M0's go, then the VM, one product first.

## 11. Open items

- **M0 (new, rev 2.4):** VM decision, because no 32 GiB size is deployable on M2's student subscription (section 2.2).
- **M2:** CLMS prod-scale request, rate limit and max bbox size; dry-run on 2 res 5 tiles with real RAM and time (condition for the 9 km buffer).
- **M0 (buffer decided, see 2.1; what remains from rev 2.2):** confirm the corrected hydrology numbers: option A is high risk even on 128 GB; at about 20 GB per block you need about 10 blocks of 50 km core, while 3–4 blocks would be about 40–50 GiB each (estimate), or 43 Res 5 tiles at about 3.3 GiB (final list from M3); where the GEE/CLMS steps may run (PC or VM), given M0's request to upload the raw prod archive from the VM.
- **M3:** `randstad_tiles.yaml` after M1's AOI PR is merged.

## 12. CLMS API (imperviousness 2024, prod) - rev 2.3

**Authentication (works, 22 Nov):** a service key JSON file (not a single key), stored outside the repo; its path
is read from `CLMS_SERVICE_KEY_FILE` in `.env` (a default path is used if unset). The client signs a JWT (RS256) and
exchanges it at the token URI for a bearer token (expires_in 3600). The token is not sent to the download server.

**Dataset:** `Imperviousness Density 2024 (raster 10 m and 100 m), Europe, 3-yearly`, UID
`0b1406290f6948c6b8cfac829119610b`. DatasetDownloadInformationID for 10 m GeoTIFF:
`42cc194d-fa7e-4dca-8adc-ca5448c9a111` (100 m: `454d566e-4297-4935-a2e9-ce94211ef539`; confidence layer 10 m:
`9ba27609-97e8-4cb4-ac72-ced7917b0c22`). The IDs come from the dataset page itself; the `@search` result returned
them empty. Available projections: 4326, 3035, 3857, 4258 (no 28992; reprojection is ours).

**Flow:** `@datarequest_post` -> TaskID -> poll `@datarequest_status_get` until `Finished_ok` -> `DownloadURL` (zip,
valid 72 h).

**Verified on the Golden Tile (22 Nov):**
- **BoundingBox order is `[lon_min, lat_max, lon_max, lat_min]`.** The N,E,S,W order written in the documentation text
  was rejected (code M-002); the numeric example in the documentation was right.
- **Download 403:** the Azure gateway in front of the download server rejects the default `requests` User-Agent
  (not a permission or token problem). A normal User-Agent works, and so does one with the project name
  (`georisk-nl-m2/1.0 (research; github.com/elsayed-younis/georisk-nl)`).
- **The API returns whole tiles, not a clip:** nested zip with a 100 x 100 km uint8 GeoTIFF in EPSG:3035
  (10000 x 10000 px, no nodata tag) plus lyr/qml/sld files. The bbox only selects tiles; clipping and reprojection
  to 28992 are ours. The Golden Tile request returned 2 tiles (`E39N32`, `E40N32`), 40.4 MB, about 93 s.
  All 441 test points over the Golden Tile bbox are covered.
- **Identical to the manual download:** both tiles are pixel-identical to the manual job 17911 tiles (0 differing
  pixels of 100 M each), so the published silver `imperviousness` run does not change.
- **Value 255:** 33.77% of tile E39N32 (the west tile, with sea), 0% of E40N32; values 0-100 otherwise. 255 is
  treated as "outside area" = NoData (the sample code already does this); the documentation does not confirm it.

**Unknown / not tested:** rate limit, maximum request size, and a whole-AOI request (would return many tiles;
expect to split the AOI into several requests and clip tile by tile). The CDSE fallback (M0, section 2 point 5) is
not designed yet.

## 13. Rev 2.4 (2026-11-23): VM, region and hydrology plan

Supersedes the VM/region parts of rev 2.3 (Standard_E4ds_v4, 32 GiB, 150 GiB temp SSD,
Germany West Central quota check).

### 13.1 Decisions (M0, 2026-11-23)
- VM: **Standard_B4s_v2** (4 vCPU / 16 GiB), region **West Europe**, subscription Azure for Students.
- Why: E4ds_v4 returns `NotAvailableForSubscription` in West Europe; the other E-series sizes are
  also unavailable; Germany West Central is not offered for this subscription. Only B-series v2
  sizes are deployable (largest: B4s_v2).
- Hydrology prod: H3 Res 5 tiles intersecting `randstad_land`, 9 km buffer, **1 worker only**, float32.
- Between tiles: `gc.collect()` and release of all arrays (a fresh subprocess per tile is the
  safer way to guarantee release; proposed by M2, not yet decided by M0).
- A swap file may be added as a safety net only. The decision rests on measured RAM, not on swap.

### 13.2 Dry-run (before any full run)
- Linux, two Res 5 tiles: one inland and one coastal / large basin.
- Measure peak RSS per tile (`resource.getrusage` or `/usr/bin/time -v`). The Windows
  measurements in section 4 do not transfer; they must be repeated on Linux.
- Trigger for the fallback: peak RSS near 14 GiB (of 16 GiB).

### 13.3 Fallback (pre-approved by M0)
- Split inland hydrology into smaller tiles (Res 6, or halves / quarters of a Res 5 tile),
  keeping the same 9 km buffer so seam differences stay at zero.
- Final output is still one mosaic COG per product, as in the contract.
- `randstad_tiles.yaml` and M3 are not affected.

### 13.4 Open points (not verified)
- B-series is burstable: sustained CPU may exhaust credits and throttle. Measure wall time in the dry-run.
- B-series v2 may have no local temp disk (from M2's knowledge, not checked). If so, work files
  need a managed data disk; size and cost must be added to the plan.
- The 8.5-9 GiB per Res 5 + 9 km tile is an estimate. Coastal / large-basin tiles may be larger.
- Time and cost estimates (43 tiles, 2-3 h sequential) are guesses until the dry-run.

### 13.5 Standing rules
- No VM until M1 delivers the AOI PR (#1), M3 generates `randstad_tiles.yaml`, and M0 gives the go.
- Auto-shutdown on, and Deallocate immediately after the run.

## 14. Rev 2.5 (2026-12-04): tiles, VM, hydrology driver

Supersedes every "43 tiles" figure, the E4ds_v4 decision in 2.2 and the tile/RAM table in the
hydrology section. Everything not listed here stays as in rev 2.4.

### 14.1 Tiles
- **76 H3 res 5 tiles** from M3's `config/randstad_tiles.yaml` (rule: every res 5 parent of a res 9
  cell that intersects the AOI; 102,982 res 9 cells). The old 43 (centre inside the AOI) is obsolete.
- AOI (M1): `silver/aoi/randstad_land` run `20261121T212022536Z-0afb`, 8,850.3 km2.
  Prod bbox (+500 m, snapped to 30 m) = (46230, 407370, 198150, 581520) = 151.9 x 174.2 km,
  1,058 M px at 5 m.

### 14.2 Hydrology tile plan (`src/m2_raster/hydro_tiles_plan.py`, geometry only, run on M2's laptop)
- 9 km buffer. Window size (min / median / max): 13.0 / 49.4 / 50.4 M px.
  Total 3,468 M px (3.3x the AOI because of the buffer). Hexagon area about 208-216 km2.
- **RAM estimate** (143 B/px, float32; extrapolated from a Windows measurement on the Golden Tile):
  1.7 / 6.6 / 6.7 GiB. No tile above the 14 GiB limit (of 16 GiB). **This is an estimate, not a
  measurement.** It must be measured on Linux in the dry-run. Coastal tiles (sea = NoData, outside AHN
  coverage) have not been tried with pysheds.
- Plan output: `data/m2/work/hydro_tiles_plan.json`.
- Time: about 2.5-4 h sequential for 76 tiles. **Guess**, not measured.

### 14.3 VM (M0 decision, replaces E4ds_v4)
- `Standard_B4s_v2` (4 vCPU / 16 GiB), West Europe, **one worker**, float32.
  E4ds_v4 and E4as_v4 are `NotAvailableForSubscription`; Germany West Central is not available.
  Auto-shutdown and Deallocate are mandatory.
- Risks not checked: B-series is burstable (may throttle when credits run out); it probably has no
  local temp disk (not confirmed), so work files may need a managed data disk (size and cost not computed).
- **The go signal from M0 is still pending.** No VM and no prod upload until it arrives.
- Pre-approved fallback (M0): if the measured peak RSS gets close to 14 GiB, split inland tiles into
  smaller ones (res 6, or halves/quarters of a res 5 tile) with the same buffer and one output COG per
  product. `randstad_tiles.yaml` and M3 are not affected.

### 14.4 Code status
- `hydro_core.py`: one tile (clip window from the DTM mosaic, pysheds fill_pits, fill_depressions,
  resolve_flats, D8, 1 ha filter, core clip, write outputs, `_done.json` last). 3 tests passed on
  synthetic DTM only.
- `hydro_tiles.py` (commit 61be506): driver. One subprocess per tile, resume via `_done.json`,
  per-tile time and peak RSS in `driver_log.jsonl` (peak RSS only on Linux), then stitch of valid core
  pixels into one COG per product (`flow_acc`, `bluespot_depth`). 4 tests passed on synthetic tiles.
  **Not run on real AHN data. The real subprocess call to `hydro_core.py` has not been exercised.**
- Seam test: a 9 km buffer gives pixel-identical results (3 and 6 km are not enough). Limits: one cut
  in a flat tile; coast and large basins may need more.

### 14.5 LST
- Valid range **[-10, 70]** in sample and prod (`config.LST_VALID_RANGE_C`).
- The current `lst_c` sample (run `20261126T022416173Z-92b4`) was rebuilt by M3 with
  `export_lst_pc.py` (Microsoft Planetary Computer, 137 scenes vs 148 in GEE, reason not explained).
  It is sample-only (prod raises `NotImplementedError`) and breaks the "compute in GEE" rule.
  **Open question to M0: GEE or Planetary Computer for prod LST. No answer yet.**

### 14.6 Still open (M2, in order)
1. Prod DTM mosaic source (PDOK WCS windows over the whole bbox, about 1,058 M px, about 4 GB float32). Not tried.
2. Windowed mosaic writer and canopy_fraction in strips (design step 4).
3. `--confirm-prod` in `publish_m2.py` and prod bronze upload (`bronze/m2_<source>`, no `samples/`).
4. Dry-run on two res 5 tiles (one inland, one coastal) on Linux with measured RAM.
5. CLMS prod: number of tiles in EPSG:3035, request splitting, backoff, no re-download, CDSE fallback design.
6. M3's `config/m3_inputs.yaml` prod section waits for all 12 rasters (`run_id: null`). In prod there
   is no local fallback: each product must be published under `silver/rasters/<product>/run_id=<id>/`
   without `samples/`, otherwise M3 refuses to run.
