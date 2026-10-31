# GeoRisk-NL — Data Contracts

Every Silver/Gold product MUST follow its contract.

## Silver — M1 (Vector)

### silver/aoi/randstad_land
- PK: province_code | CRS: EPSG:28992

### silver/vector/buildings
- PK: identificatie (unique) | CRS: EPSG:28992, no Z
- height_m (nullable), footprint_m2

### silver/vector/population_100m
- PK: grid_id | -99997 = suppressed (NEVER convert to zero)

### silver/water/*
9 products: waterways, waterbodies, dikes, pumping_stations,
discharge_points, weirs, locks, culverts, polders

## Silver — M2 (Raster)

All: COG, EPSG:28992, float32, nodata=-9999, sidecar JSON.

| Product | Native | Delivered | Units |
|---|---|---|---|
| ndvi | 10m | 10m | [-1, 1] |
| lst_c | 100m | 30m | °C [-10, 60] |
| flow_acc | 5m | 5m | m² |
| bluespot_depth | 5m | 5m | meters |
| ndsm | 5m | 5m | meters |
| canopy_fraction | 10m | 10m | [0, 1] |
| air_no2 | 1000m | 1000m | µg/m³ |
| rain_annual_mm | 5500m | 5500m | mm/year |

## Gold — M3/M4
- gold/master/master_table (PK: h3_id)
- gold/master/h3_cells
- gold/master/building_cell_map
- gold/risk/final_livability_table
