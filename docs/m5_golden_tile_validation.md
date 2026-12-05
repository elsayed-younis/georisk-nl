# GeoRisk-NL M5 — Golden Tile Validation & Handover

**Stage:** `sample` (`utrecht_golden_tile`)  
**Model Version:** `cad694784ec4468b` (supersedes `20261203T012534243Z-08ba` — never loaded)  
**Approved Thresholds:** `config/thresholds.yaml` (`v1`)

## 1. End-to-End Parity Results
| Layer | Cell Count | Unknown Cells | Notes |
| --- | ---: | ---: | --- |
| Gold Parquet (`release.json`) | 4,116 | 87 | SHA-256 checksums verified (`verify_inputs.py`) |
| PostGIS (`cells`, `scores`, `v_bi_cells`) | 4,116 | 87 | `NaN` preserved as `NULL`; `bi_reader` & `api_reader` SELECT-only |
| Vector Tiles (`cells.pmtiles`) | 4,116 | 87 | `buildings.pmtiles` = 307,865 Golden Tile buildings |
| FastAPI (`GET /cells`, `/cells/{id}`, `/meta`) | 4,116 | 87 | 10-cell spot check exact match; `pytest tests/test_m5_api.py` (4 passed) |
| HTML Dashboard (`src/m5_dashboard/index.html`) | 4,116 | 87 | Avg livability `0.625`, High+Elevated `11.8%` |
| Power BI (`GeoRisk-NL-M5.pbix`) | 4,116 | 87 | Avg livability `0.62`, High+Elevated `11.83%`, Completeness `94.06%` |

## 2. Design & Governance Checks
- **No `08ba` data:** Confirmed `0` rows with `08ba` in PostGIS/PMTiles/API (recorded only as `supersedes_run_id` in `/meta`).
- **Unknown handling:** `87` cells with `NaN` or weighted completeness `< 0.7` are styled distinctly (`#bdbdbd` + dashed outline in HTML, separate category in Power BI).
- **Flood proxy label:** Labeled `"pluvial screening proxy (not hydrodynamic)"` across API `/meta`, HTML dashboard, and Power BI visuals.
- **Shared design tokens:** `src/m5_dashboard/tokens.json` and `georisk.theme.json` generated directly from `config/thresholds.yaml`.

## 3. Reproducing Validation (M0 Sign-off)
```bash
docker compose up -d
docker compose exec api python -m m5_serving.verify_inputs
docker compose exec api python -m m5_serving.load_postgis
docker compose exec api python -m m5_serving.build_pmtiles
docker compose exec api pytest tests/test_m5_api.py -v
docker compose exec api python -m m5_serving.validate_m5
```

## 4. Prod-Stage Considerations (Notes Only — Not Implemented)
- **Scale & Tile Budgets (102,982 cells + full Randstad buildings):** Increase simplification at z8–z11, split `buildings.pmtiles` zoom floors (`MINZOOM=13`), and serve tiles behind CDN/Azure Blob range-requests.
- **Quantile Bins v2:** Update `config/thresholds.yaml` and regenerate `tokens.json` / `georisk.theme.json` via `python -m m5_dashboard.generate_tokens` without changing dashboard code.
- **Power BI Prod Refresh:** Switch Power BI server connection to the prod PostGIS endpoint using `bi_reader` and schedule Gateway/Service refresh if published.