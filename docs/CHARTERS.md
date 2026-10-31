# GeoRisk-NL — Engineer Charters

## 👑 M0 — Tech Lead
You own: architecture, contracts, releases, Azure, GitHub, QA gates.
You do NOT write: any code for M1-M5, services.yaml, weights.yaml.
Deliver: configs/aoi+golden_tile+tiles, docs/SCHEMA, ADRs, branch protection.

## 🟦 M1 — Vector Engineer
You own: every .parquet, .gpkg, .geojson file. Do NOT touch .tif.
Receive from M0: aoi.yaml, golden_tile.yaml, randstad_tiles.yaml, SCHEMA.md
You create: src/m1_vector/*.py, config/services.yaml, docs/m1_layers.md
Deliver: silver/vector/{buildings,population_100m,services,landuse}, silver/network/road_graph, silver/access/hospital_drive, silver/water/* (9 products)
Acceptance: EPSG:28992, no Z, -99997 preserved, qa_report.json, works on Golden Tile.

## 🟩 M2 — Raster Engineer
You own: every .tif, .cog, .nc, .hdf. Do NOT touch vector.
You create: src/m2_raster/*.py, docs/m2_layers.md, sidecar JSONs.
Deliver: silver/rasters/{ndvi,lst_c,ndsm,flow_acc,bluespot_depth,water_mask,air_no2,air_pm25,rain_annual_mm,canopy_fraction}
Acceptance: COG valid, EPSG:28992, float32, nodata=-9999, LST in °C.

## 🟨 M3 — H3 Fusion Engineer
You own: H3 grid, zonal stats, master table, building mask.
Receive: M1 vectors + M2 rasters.
Deliver: config/golden_tile_cells.json, config/randstad_tiles.yaml (filled), gold/master/{master_table,h3_cells,building_cell_map}
Critical: all_touched=True for coarse rasters (1000m, 5500m).

## 🟪 M4 — Analytical Engineer
You own: indicator definitions, calculations, scoring, interpretation.
Deliver: config/scoring.yaml, config/weights.yaml, config/thresholds.yaml, gold/risk/final_livability_table, docs/MODEL_CARD.md
Critical: YOU decide polarity. No fillna(0). No composite without approved methodology.

## 🟥 M5 — Delivery Engineer
You own: PostGIS, FastAPI, MapLibre, dashboards, alerts.
Deliver: PostGIS schema, FastAPI, buildings_<release_id>.pmtiles, MapLibre 3D, 3 dashboards, Telegram bot.
Critical: Pin to release.json. Height=height_m, Color=livability_score. Show missing/suppressed visibly.
