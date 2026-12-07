# GeoRisk-NL M5 — Serving, API & Dashboards

## Modules
- `src/m5_serving/`: Data ingestion, PostGIS loading, PMTiles generation, and E2E validation:
  - `verify_inputs.py`: Downloads pinned runs from `release.json` (read-only SAS) and verifies SHA-256 checksums.
  - `load_postgis.py`: Loads `cells` (EPSG:28992 & EPSG:4326), `master`, `building_map`, and `scores` into PostGIS, creates `v_bi_cells` & `v_bi_indicators_long`, and provisions `bi_reader` & `api_reader` SELECT-only roles.
  - `build_pmtiles.py`: Generates `outputs/tiles/cells.pmtiles` (4,116 cells) and `outputs/tiles/buildings.pmtiles` (307,865 Golden Tile buildings).
  - `validate_m5.py`: Verifies E2E parity across Gold, PostGIS, PMTiles, FastAPI, and shared design tokens.
- `src/m5_api/`: Read-only FastAPI backend (`main.py`) serving `/health`, `/meta`, `/cells`, `/cells/{h3_id}`, and range-request `/tiles/{filename}` (`http://localhost:8000/docs`).
- `src/m5_dashboard/`: Shared tokens generator (`generate_tokens.py` -> `tokens.json`, `georisk.theme.json`) and primary multi-page MapLibre + PMTiles HTML dashboard (`index.html`, `http://localhost:8080`).

## Quick Start
```bash
docker compose up -d --build
docker compose exec api python -m m5_serving.verify_inputs
docker compose exec api python -m m5_serving.load_postgis
docker compose exec api python -m m5_serving.build_pmtiles
docker compose exec api pytest tests/test_m5_api.py -v
docker compose exec api python -m m5_serving.validate_m5
```