# GeoRisk-NL — Engineering Workflow & Role Playbook (v1.1)

> **Operational Single Source of Truth** for all engineers (M1–M5).
> Read together with `docs/SCHEMA.md` (v1.1), `docs/CHARTERS.md`, `docs/ATTRIBUTIONS.md`, and `docs/ADRs/`.

---

## 1. Git Flow & Branch Rules (Mandatory)

| Branch | Purpose | Who Pushes | Rule |
|---|---|---|---|
| `main` | Production & verified milestone releases | **M0 only** | Strictly protected. Never open PRs to `main`. |
| `dev` | Active integration & QA branch | **Via PR only** | Sync from `dev` and open PRs targeting `dev`. |
| `feature/mX-...` | Individual engineer workspace | Assigned engineer | Work and push only to your own feature branch. |

```bash
git fetch origin
git checkout feature/mX-your-task
git merge origin/dev
# ... develop & test on Golden Tile ...
git add <your-files>
git commit -m "feat(mX): short description"
git push origin feature/mX-your-task
```

Every PR targeting `dev` must include:

1. List of published `run_id` paths in Azure.
2. Summary of QA outputs (`qa_vector()` / `qa_raster()`).
3. Caveats or methodology notes recorded in `product.json` (`notes`).

---

## 2. Two-Stage Execution: Sample (Local) vs. Prod (Azure VM)

1. **Stage 1 — Golden Tile (`RUN_MODE=sample`, Local):**
   - Run locally on the **12 contiguous H3 Res 6 cells** around Utrecht (`src/common/tiles.py` & `config/golden_tile.yaml`, ~367.6 km²).
   - `lake.publish()` auto-routes non-bronze uploads to `silver/samples/<product>/run_id=.../`.

2. **Stage 2 — Full Randstad (`RUN_MODE=prod`, Azure VM):**
   - Run after Golden Tile PRs pass end-to-end QA across the full **8,850 km²** AOI (`ADR-017`).
   - Heavy national raw files (e.g., 783 MB 3D BAG) are downloaded directly on the VM and archived to `bronze/`.

---

## 3. Publishing & Azure Governance (`src/common/lake.py`)

```python
from src.common import lake

lake.publish(
    container="silver",
    product="vector/buildings",
    files=[data_file, product_json, qa_report_json],
    owner="m1",
    extra={"notes": "..."},
    run_mode="sample",
)
```

- Always pass `extra=` and `run_mode=` by keyword (`extra` is 5th arg, `run_mode` is 6th arg for backward compatibility).
- **Do NOT upload `_SUCCESS` manually:** `lake.publish()` writes `_manifest.json` (SHA-256) and `_SUCCESS` inside `run_id` automatically with `overwrite=False`.
- **Release Envelope (`SCHEMA.md` §0.4–0.5):** `product.json` (11 required fields + optional `notes`) + `qa_report.json` + `_manifest.json` + `_SUCCESS` (+ `<name>.json` sidecar for rasters).
- **Azure SAS:** `Delete` is disabled for all engineers (M0 only). Scope: M1 & M2 (`bronze` + `silver`), M3 & M4 (`silver` + `gold`), M5 (`gold` only).
- **Missing Data (`ADR-008`):** Never convert missing or `-99997` values to `0`.

---

## 4. Role Checklists (M1–M5)

### M1 — Vector & Network Engineer (`src/m1_vector/`)

- **Boundary:** Vectors & networks only (`.parquet`, `.gpkg`, `networkx`). Never touch `.tif`.
- **Deliverables:**
  - `bronze/bag3d_lod13` (Utrecht sample extract for Stage 1; full national file on VM in Stage 2).
  - `silver/aoi/randstad_land` — publish directly with `run_mode="prod"` (~8,850 km²).
  - `silver/vector/buildings` — `height_m = max(height)` with `clip(lower=0)` (representative LOD1.3 height in `notes`, clipped/NaN counts in QA); **keep `MultiPolygon`** to preserve unique `identificatie`; `make_valid()`; `force_2d()`.
  - `silver/vector/population_100m` — preserve `-99997` verbatim with `pop_status='suppressed'`.
  - `silver/vector/services` (all 5 types) + `silver/vector/green_public` + `silver/vector/landuse`.
  - `silver/network/road_graph` (`road_graph_drive`, `road_graph_walk`, 5 km buffer) + `silver/access/hospital_drive`.
  - `silver/water/*` (all 9 layers in `EPSG:28992`).
- **QA:** Must pass `qa_vector()`.

### M2 — Raster & Remote Sensing Engineer (`src/m2_raster/`)

- **Boundary:** Rasters only (`.tif` / COG). Never touch vectors.
- **Deliverables (12 products):** `ndvi` (10 m), `lst_c` (30 m, °C), `water_mask` (10 m, **uint8 / nodata=255**), `ndsm` (**5 m**, `ADR-019`), `flow_acc` (5 m, unfiltered, `Screening only` in `notes`), `bluespot_depth` (5 m, min 2 cm, **<= 1 ha filter**, no depth cap, `Screening only` in `notes`, `ADR-019`), `air_no2` & `air_pm25` (1000 m), `rain_annual_mm` & `rain_max_daily_mm` (**ERA5-Land 9000 m, 2022–2025, p95 >= 1 mm**, `ADR-018`), `canopy_fraction` (10 m, do NOT remove buildings), `imperviousness` (10 m, **latest official Copernicus HRL IMD 2024 / post-2021; 2018 rejected**).
- **QA:** Must pass `qa_raster()` + mandatory `<name>.json` sidecar + `product.json` + `qa_report.json`.

### M3 — H3 Fusion Engineer (`src/m3_fusion/`)

- **Deliverables:** `config/golden_tile_cells.json`, `config/randstad_tiles.yaml` (Res 5 tiles), `gold/master/{master_table,h3_cells,building_cell_map}`.
- **Critical Rules:** Convert CBS `-99997` to `NULL` (`pop_suppressed_squares`); mask M1 buildings out of M2 `canopy_fraction`; `all_touched=True` only for coarse rasters (1000 m, 9000 m); include `valid_pixel_frac_<x>`, `n_contrib_<x>`, `missing_reason_<x>`, `source_run_ids`.
- **QA:** `tiled == monolithic` on Golden Tile; population conserved within ±1%.

### M4 — Analytical & Risk Engineer (`src/m4_risk/`)

- **Deliverables:** `config/scoring.yaml` (13 registry fields), `config/weights.yaml`, `config/thresholds.yaml`, `docs/MODEL_CARD.md`, `gold/risk/final_livability_table`.
- **Critical Rules:** Analyst-owned polarity (`ADR-013`); Winsorize (p1, p99) + MinMax; no `fillna(0)`; no `_score` or `livability_score` column while `approval_status != approved` (`ADR-014`).

### M5 — Delivery Engineer (`src/m5_serving/`)

- **Deliverables:** PostGIS (`geom_3857` + GiST), FastAPI (5 bounded endpoints), PMTiles + MapLibre 3D (real `height_m`, M4 colors), multi-page dashboards, real 10-cell HTML demo. Read exclusively from `gold/` via M0's `release.json`. See `docs/M5_DELIVERY.md`.


