# GeoRisk-NL — Engineer Charters

> **Rule: No fake / synthetic / placeholder data in any deliverable.**

## 👑 M0 — Tech Lead
You own: architecture, contracts, releases, Azure, GitHub, QA gates.
You do NOT write: any code for M1-M5, services.yaml, weights.yaml.
Deliver: configs/aoi+golden_tile+tiles, docs/SCHEMA, ADRs, branch protection.

## 🟦 M1 — Vector Engineer
You own: every .parquet, .gpkg, .geojson file. Do NOT touch .tif.
Receive from M0: aoi.yaml, golden_tile.yaml, randstad_tiles.yaml, SCHEMA.md
You create: src/m1_vector/*.py, config/services.yaml, docs/m1_layers.md
Deliver: silver/aoi/randstad_land (prod), bronze/bag3d_lod13, silver/vector/{buildings,population_100m,services,landuse,green_public}, silver/network/road_graph, silver/access/hospital_drive, silver/water/* (9 products)
Acceptance: EPSG:28992, no Z, MultiPolygon preserved for PK uniqueness, -99997 preserved, qa_report.json, works on 12-cell Golden Tile.

## 🟩 M2 — Raster Engineer
You own: every .tif, .cog, .nc, .hdf. Do NOT touch vector.
You create: src/m2_raster/*.py, docs/m2_layers.md, sidecar JSONs.
Deliver: silver/rasters/{ndvi,lst_c,ndsm,flow_acc,bluespot_depth,water_mask,air_no2,air_pm25,rain_annual_mm,rain_max_daily_mm,canopy_fraction,imperviousness}
Acceptance: COG valid, EPSG:28992, float32/nodata=-9999 (exception: water_mask uint8/255), LST in °C, latest HRL IMD (2018 rejected).

## 🟨 M3 — H3 Fusion Engineer
You own: H3 grid, zonal stats, master table, building mask.
Receive: M1 vectors + M2 rasters.
Deliver: config/golden_tile_cells.json, config/randstad_tiles.yaml (filled), gold/master/{master_table,h3_cells,building_cell_map}
Critical: all_touched=True for coarse rasters (1000m, 9000m).

## 🟪 M4 — Analytical Engineer
You own: indicator definitions, calculations, scoring, interpretation.
Deliver: config/scoring.yaml, config/weights.yaml, config/thresholds.yaml, gold/risk/final_livability_table, docs/MODEL_CARD.md
Critical: YOU decide polarity. No fillna(0). No composite without approved methodology.

## 🟥 M5 — Delivery Engineer
**You own:** PostGIS, FastAPI, MapLibre, Power BI, HTML demo, live deployment.
**Deliver:** PostGIS schema, FastAPI (5 endpoints), PMTiles, MapLibre 3D, Multi-page dashboard, HTML demo.
**Critical rules:** Pin to `release.json`, `height_m` = real height, Colors from M4, **No fake data**.
