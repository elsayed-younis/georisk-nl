# 📐 GeoRisk-NL — Data Contracts (SCHEMA.md)

> **Single source of truth** for every dataset exchanged between modules.
> If a field is not defined here, it does not exist.
> Need a new field? Open an issue to M0 — **do not invent it**.

Version: 1.1 | Owner: M0 | Status: APPROVED

---

## 0. Global Rules (All Modules)

### 0.1 Naming & Versioning
- Folders, files, fields: `snake_case` only.
- Source identifiers (PDOK/CBS) kept **verbatim** — never rename in bronze; may be renamed in silver with a `source_<field>` alias column.
- Versions live in the path (`.../v1/`, `.../v2/`). **Never overwrite a published product.**
- Bronze product paths use flat raw-source `snake_case` slugs (`bronze/<source_dataset>/run_id=.../`, e.g., `bag3d_lod13`).

### 0.2 CRS Policy
| Purpose | CRS |
|---|---|
| Storage & metric analysis | EPSG:28992 |
| H3 indexing & geographic exchange | EPSG:4326 |
| Web display / tiles | EPSG:3857 |

### 0.3 Missing-Data Policy (Non-Negotiable)
| Meaning | Representation |
|---|---|
| Genuine zero | `0` |
| Missing / no observation | `NULL` (NaN in Parquet) |
| CBS suppressed | `-99997` kept verbatim in bronze and silver (`pop_status='suppressed'`); → `NULL` in gold (M3) |
| Raster NoData | `-9999` (`float32` rasters) · `255` (`uint8` masks such as `water_mask`) |

- **Never convert missing → zero.** Never impute without a documented flag column.

### 0.4 Common Metadata (every `product.json`)
`dataset_id`, `owner_module`, `source_id`, `crs`, `temporal_reference`, `retrieval_date`, `version`, `processing_version`, `license`, `checksum_sha256`, `qa_report_ref`.
- **Optional field:** `notes` — official place for caveats (e.g., `Screening only`), methodology clarifications (e.g., representative LOD1.3 height), sample-extract flags, and raw download URLs.

### 0.5 Release Envelope (every published product)
`product.json` + `qa_report.json` + `_manifest.json` + `_SUCCESS` (written **last**).

---

## 1. M1 — Vector Contracts (Silver)

### 1.1 `silver/aoi/randstad_land`
| Field | Type | Rules |
|---|---|---|
| province_code | string | PK (`NH`, `ZH`, `UT`, `FL`) |
| province_name | string | — |
| area_m2 | float64 | from geometry |
| geometry | polygon | EPSG:28992, valid, no Z |

### 1.2 `silver/vector/buildings` (source: 3D BAG)
| Field | Type | Unit | Rules |
|---|---|---|---|
| identificatie | string | — | **PK** = BAG `pand_id`, never reused |
| height_m | float32 | m | relative to ground; **NaN if missing** (count reported in QA) |
| footprint_m2 | float32 | m² | > 0 |
| bouwjaar | int16 | year | nullable |
| pand_status | string | — | source status kept verbatim |
| source_version | string | — | BAG release tag |
| geometry | polygon / multipolygon | m | EPSG:28992, valid, **no Z**, no empty (keep MultiPolygon to preserve PK uniqueness) |

**Rules:**
- `identificatie` unique → `qa_report.json: unique_id = PASS`
- `make_valid()` applied; count of repairs reported
- `force_2d()` applied (no Z)
- ≥99% of buildings intersect AOI

### 1.3 `silver/vector/population_100m` (source: CBS)
| Field | Type | Unit | Rules |
|---|---|---|---|
| grid_id | string | — | **PK** |
| aantal_inwoners | int32 | persons | **raw** value; if `-99997` → keep verbatim here |
| pop_status | enum | — | `published` (≥0) / `suppressed` (<0) / `not_covered` |
| reference_year | int16 | year | — |
| geometry | polygon | m | 100 m cell, EPSG:28992 |

**Rules:** `-99997` preserved; conversion to NULL happens in **M3**, not here.

### 1.4 `silver/vector/services` (source: OSM)
| Field | Type | Rules |
|---|---|---|
| service_id | string | PK |
| service_type | enum | `hospital` / `school` / `grocery` / `pharmacy` / `green_space` |
| name | string | nullable |
| geometry | point | EPSG:28992 |
| snapshot_date | date | OSM extraction date |

### 1.5 `silver/network/road_graph`
Serialized `networkx` graph (pickle or GraphML).
- Separate graphs: `road_graph_drive` (for hospitals), `road_graph_walk` (for schools, parks).
- Attributes per edge: `length_m`, `speed_kmh`, `travel_time_s`, `mode`.

### 1.6 `silver/access/hospital_drive`
| Field | Type | Unit | Rules |
|---|---|---|---|
| grid_id | string | — | PK |
| travel_time_s | float32 | s | NaN if unreachable |
| snap_dist_m | float32 | m | distance from cell centroid to nearest graph node |
| reachable | bool | — | false if `snap_dist_m > 300` |
| within_15min | bool | — | `travel_time_s <= 900` |

### 1.7 `silver/water/*` — 9 products
| Product | Geometry | Key fields |
|---|---|---|
| waterways | LineString | `waterway_type`, `width_m`, `tidal` |
| waterbodies | Polygon | `water_type`, `area_m2` |
| dikes | LineString/Polygon | `dike_type`, `height_m`, `standard_category` |
| pumping_stations | Point | `name`, `capacity_m3_s`, `operator` |
| discharge_points | Point | `discharge_type`, `capacity_m3_s` |
| weirs | Point | `weir_type`, `width_m` |
| locks | Point | `lock_type`, `width_m`, `length_m` |
| culverts | Point | `diameter_m` |
| polders | Polygon | `polder_id`, `target_water_level_m` |

**All in EPSG:28992.**

### 1.8 `silver/vector/landuse` (source: OSM)
| Field | Type | Rules |
|---|---|---|
| landuse_id | string | PK |
| landuse_class | enum | `residential` / `commercial` / `industrial` / `agricultural` / `forest` / `recreation` / `other` |
| geometry | polygon | EPSG:28992 |

### 1.9 `silver/vector/green_public` (source: OSM, `access != private`)
| Field | Type | Rules |
|---|---|---|
| green_id | string | PK |
| green_type | enum | `park` / `garden` / `recreation_ground` / `forest` |
| area_m2 | float32 | — |
| geometry | polygon | EPSG:28992 |

**Vector QA (all):** CRS=28992 · geometry valid · no Z · PK unique · no empty geometries · row count vs source · `qa_report.json` present.

---

## 2. M2 — Raster Contracts (Silver)

**File rules:** COG (`rio cogeo validate` = valid) · float32 · NoData `-9999` · EPSG:28992 ·
**native resolution preserved** · sidecar `<name>.json` mandatory.

### 2.1 Products

| Product path | Source | Native res | Delivered | Unit | Range |
|---|---|---|---|---|---|
| `silver/rasters/ndvi` | Sentinel-2 SR | 10 m | 10 m | index | [-1, 1] |
| `silver/rasters/lst_c` | Landsat 8/9 | 100 m (TIRS) | 30 m | °C | [-10, 70] (widened from 60 after verifying 62.4 °C industrial roofs) |
| `silver/rasters/ndsm` | AHN DSM − DTM | 0.5 m | 5 m | m | ≥0 (ADR-019) |
| `silver/rasters/flow_acc` | pysheds D8 | 5 m | 5 m | m² | ≥0 |
| `silver/rasters/bluespot_depth` | DTM filled − original | 5 m | 5 m | m | ≥0 (min 2cm, ≤1 ha filter, no depth cap; ADR-019) |
| `silver/rasters/water_mask` | Sentinel-2 SCL=6 | 10 m | 10 m | uint8 (0/1/255) | {0=land, 1=water, 255=nodata} |
| `silver/rasters/air_no2` | RIVM GCN | 1000 m | 1000 m | µg/m³ | ≥0 |
| `silver/rasters/air_pm25` | RIVM GCN | 1000 m | 1000 m | µg/m³ | ≥0 |
| `silver/rasters/rain_annual_mm` | ERA5-Land Daily (2022-2025) | 9000 m | 9000 m | mm/year | ≥0 (ADR-018) |
| `silver/rasters/rain_max_daily_mm` | ERA5-Land Daily (p95 >=1mm, 2022-2025) | 9000 m | 9000 m | mm | ≥0 (ADR-018) |
| `silver/rasters/canopy_fraction` | nDSM (buildings NOT removed) | 10 m | 10 m | 0..1 | [0, 1] |
| `silver/rasters/imperviousness` | Copernicus HRL IMD (latest/2024; 2018 rejected) | 10 m | 10 m | % | [0, 100] |
| `silver/rasters/dtm` | AHN DTM (PDOK WCS, gap-filled) | 0.5 m | 5 m | m NAP | real (same 5 m grid as `flow_acc`/`bluespot_depth`; input to M3 terrain) |

### 2.2 Mandatory sidecar JSON fields
`source_resolution_m`, `output_resolution_m`, `resampling_method`, `pixel_grid_origin`, `nodata`, `crs`, `acquisition_period`, `processing_steps[]`, `effective_resolution_note`, `checksum_sha256`.

**Raster QA (all):** COG valid · CRS · dtype float32 · nodata=-9999 · plausible value range · valid-pixel % recorded · sidecar present.

---

## 3. M3 — H3 Contracts (Gold)

### 3.1 `gold/master/master_table` (H3 res 9 — one row per cell)
| Field | Type | Unit | Rules |
|---|---|---|---|
| h3_id | string | — | **PK**, resolution 9, hex string |
| h3_resolution | int8 | — | = 9 |
| area_m2 | float64 | m² | geometric area of cell |
| coverage_fraction | float32 | 0..1 | cell area inside AOI |
| pop_total | float32 | persons | area-weighted from CBS; **NaN** if all source cells suppressed |
| pop_suppressed_squares | int32 | n | count of suppressed source cells |
| n_buildings | int32 | n | unique buildings (centroid rule) |
| built_ratio | float32 | 0..1 | footprint / cell area |
| mean_height_m | float32 | m | NaN if all missing |
| building_volume_m3 | float32 | m³ | P1 |
| ndvi_mean | float32 | index | coverage-weighted mean |
| lst_mean_c | float32 | °C | pixel-center inclusion |
| bluespot_max_m | float32 | m | max depth |
| bluespot_mean_m | float32 | m | mean depth |
| flow_acc_p90 | float32 | m² | 90th percentile |
| ndsm_p90 | float32 | m | 90th percentile |
| canopy_fraction | float32 | 0..1 | buildings removed via M1 mask |
| imperv_frac | float32 | 0..1 | P1 |
| no2_ugm3 | float32 | µg/m³ | `all_touched=True` for 1km raster |
| pm25_ugm3 | float32 | µg/m³ | `all_touched=True` |
| rain_annual_mm | float32 | mm/year | `all_touched=True` for 9km raster |
| svc_hospital_m | float32 | m | network distance; NaN if unreachable |
| pop_share_within_15min | float32 | 0..1 | population-weighted |
| green_m2_per_capita | float32 | m²/person | ring k=1; ring cells outside the AOI count as 0 pop / 0 green (prod, M3 D1) |
| ring_partly_outside_aoi | bool | — | the k=1 ring has neighbours outside the study area (M3 D1) |
| dem_mean_m | float32 | m NAP | AHN DTM 5 m (grid of `bluespot_depth` / `flow_acc`), coverage-weighted mean (not `all_touched`) |
| dem_min_m | float32 | m NAP | minimum DTM pixel of the cell, same inclusion; coverage in `valid_pixel_frac_dem`, `n_contrib_dem`, `missing_reason_dem` (shared by both dem columns) |

- `upstream_clms_outage`: declared upstream source outage (e.g., CLMS/EEA imperviousness 403); value stays `NULL`, never `0`.
| downstream_h3_id | string | — | res 9 neighbour (`grid_disk` k=1, cell excluded) with the lowest `dem_min_m`, only if strictly lower than the cell's; ties → smallest `h3_id`; neighbours outside the table or with NULL DEM ignored. NULL with `missing_reason_downstream_h3_id` = `local_sink` or `dem_not_available`. Never loops |
| valid_pixel_frac_<x> | float32 | 0..1 | **mandatory per raster indicator** |
| n_contrib_<x> | int32 | n | contributing features/pixels |
| missing_reason_<x> | string | — | present only when value is NULL |
| source_run_ids | json | — | map of dataset → run_id |

**Rules:** every value column has its `aggregation_method` recorded in `product.json` · missingness preserved · coverage columns mandatory for all raster statistics.

### 3.2 `gold/master/h3_cells`
| Field | Type | Rules |
|---|---|---|
| h3_id | string | PK |
| resolution | int8 | = 9 |
| area_m2 | float64 | — |
| coverage_fraction | float32 | 0..1 |
| geometry | polygon | EPSG:28992 |

### 3.3 `gold/master/building_cell_map`
| Field | Type | Rules |
|---|---|---|
| identificatie | string | FK → `silver/vector/buildings` |
| h3_id | string | res 9 |

### 3.4 `gold/hydro/flow_paths` (*v1.2 proposed* — water flow toward the outlet)
D8 flow paths on the AHN DTM with M1 waterways burned in. **Screening only** (ADR-020).
| Field | Type | Unit | Rules |
|---|---|---|---|
| segment_id | int64 | — | **PK**, stream reach between confluences |
| downstream_segment_id | int64 | — | FK → `segment_id`; NULL at an outlet; acyclic |
| strahler_order | int16 | — | ≥1 |
| flow_acc_m2 | float64 | m² | contributing area at the downstream end |
| length_m | float64 | m | — |
| outlet_id | int64 | — | terminal `segment_id` this reach drains to |
| z_start_m / z_end_m | float64 | m | conditioned DTM; `z_end_m ≤ z_start_m` |
| geometry | LineString | m | EPSG:28992, **digitised in flow direction** (first vertex upstream); last vertex = first vertex of the downstream segment |

A `flow_paths_4326.geojson` copy is published in the same run for M5 (deck.gl / MapLibre).
`product.json` records `threshold_km2`, `burn_depth_m`, `burning_applied` and a `display_hint` (vertical exaggeration ×15–30).

### 3.5 `gold/hydro/outlets` (*v1.2 proposed*)
| Field | Type | Rules |
|---|---|---|
| outlet_id | int64 | PK = terminal `segment_id` |
| flow_acc_m2 | float64 | — |
| strahler_order | int16 | — |
| geometry | Point | EPSG:28992 |

**Hydro QA:** CRS · valid LineStrings · `segment_id` unique · every `downstream_segment_id` exists · no cycles · no uphill segment · segments connected head-to-tail · outlets = terminal segments. Flow routing is **not** tile-separable (catchments cross tiles), so `tiled == monolithic` applies to the terrain columns only; flow paths run monolithic per processing area (ADR-020).

**H3 QA:** `h3_id` valid for res · coverage consistent with AOI · `tiled == monolithic` on Golden Tile · population totals conserved (±1%).

---

## 4. M4 — Indicator Contracts (Gold)

### 4.1 `gold/risk/final_livability_table`
| Field | Type | Rules |
|---|---|---|
| h3_id | string | PK |
| `<indicator_id>_value` | float32 | raw value; unit in indicator registry |
| `<indicator_id>_score` | float32 | **only if** `approval_status = approved` |
| `<indicator_id>_completeness` | float32 | 0..1 |
| livability_score | float32 | composite; **column absent** until methodology approved |
| risk_class | string | `low`/`moderate`/`elevated`/`high`/`unknown` (NaN → `unknown`) |
| scaling_params | json | Winsorize bounds (p1, p99), MinMax (min, max) per indicator |
| model_version | string | hash of `config/scoring.yaml` |

### 4.2 Indicator Registry (mandatory per indicator)
Stored in `config/scoring.yaml`. Fields required per indicator:
`indicator_id`, `name`, `unit`, `source_ids`, `calculation_method`, `transformation`, `interpretation_rule` (**analyst-owned**), `polarity`, `visualization_rule`, `missing_data_policy`, `limitations`, `approval_status`, `version`.

**Rule:** no `_score` column ships while `approval_status ≠ approved`.

---

## 5. M5 — Delivery Contract
- Reads **only** from `gold/` via `release.json`.
- PostGIS (GiST index, `geom_3857` precomputed).
- FastAPI (5 endpoints, bounded queries).
- Multi-page dashboards (Power BI / Streamlit).
- **No fake data**: Demo uses real 10-cell sample.
- **Display-tier assets (lightweight 3D/visual):** M5 may also read display-only assets from `silver/` (`silver/vector/buildings` for 3D extrusion PMTiles, and `silver/tiles/terrain_rgb/terrain_rgb.pmtiles` — 25–30 m Terrain-RGB, zoom 8–13, ~20–50 MB — for smooth 3D terrain toggle).

---

## 6. Change Control
- Any change to this file = PR to M0 + version bump + migration note.
- Engineers must **not** silently add, rename, or drop fields.
- Source identifiers (PDOK/CBS) are **sacrosanct** — renames happen only in silver with alias columns.

---

## Appendix A — Source-to-Field Mapping (Silver)

| Source field | Silver field | Where renamed |
|---|---|---|
| BAG `pand_id` | `identificatie` | kept as-is |
| BAG `height` (7415) | `height_m` | transformed + renamed |
| CBS `aantal_inwoners` | `aantal_inwoners` | kept verbatim |
| CBS `-99997` | `aantal_inwoners=-99997` + `pop_status=suppressed` | flagged, not converted |
| OSM `@id` | `service_id` | renamed |
