# M5 — Delivery Engineer: Full Specification
**Owner:** M5 | **Consumes:** Gold products | **Produces:** PostGIS, FastAPI, MapLibre, Dashboards

## 1. PostGIS Schema
- Tables mirror gold schemas + `release_id`.
- GiST index on `geom_28992`. Precomputed `geom_3857` for MVT.

## 2. FastAPI Endpoints
`/health`, `/v1/release`, `/v1/metrics`, `/v1/cells/{h3_id}`, `/v1/tiles/cells/{z}/{x}/{y}.mvt`

## 3. PMTiles (3.5M Buildings)
Built from `silver/vector/buildings`. Served via Azure Blob CDN.

## 4. Dashboards
Multi-page (Overview, Analysis, Comparison). Power BI (Import mode) or Streamlit.

## 5. HTML Demo
`demo/` folder with ~10 real cells. No fake data.
