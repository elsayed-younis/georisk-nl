# M1 layers (vector and network)

Owner: M1 · Stage: Golden Tile sample (SCHEMA v1.1) · Code: `src/m1_vector/`

## Products of this stage

| Product | Container / path | Source | Notes |
|---|---|---|---|
| `bronze/bag3d_lod13` | bronze | 3D BAG LOD 1.3 national GeoParquet (source.coop mirror) | sample extract of the Golden Tile bbox (+50 m), raw: EPSG:7415, with Z, 13 columns, nothing cleaned |
| `silver/aoi/randstad_land` | silver, **prod** | PDOK Provinciegebied minus CBS large inland water | 4 provinces, land only, 8,850.3 km2 (ADR-017) |
| `silver/vector/buildings` | silver/samples | 3D BAG LOD 1.3 | one row per building (SCHEMA 1.2) |
| `silver/vector/population_100m` | silver/samples | CBS Vierkantstatistieken 100 m via PDOK OGC API, `jaarcode=2024` | SCHEMA 1.3, `-99997` kept verbatim |
| `silver/vector/services` | silver/samples | OSM (Overpass, osmnx) | SCHEMA 1.4, 5 types, Golden Tile + 5 km |
| `silver/vector/green_public` | silver/samples | OSM (Overpass, osmnx) | SCHEMA 1.9, `access` private/no removed |
| `silver/network/road_graph` | silver/samples | OSM drive network (osmnx) | SCHEMA 1.5, file `road_graph_drive.graphml` |
| `silver/access/hospital_drive` | silver/samples | population_100m + services + road_graph_drive | SCHEMA 1.6 |

The `run_id` of every upload is listed in the pull request.

## Scripts

| Script | What it does |
|---|---|
| `m1_utils.py` | paths, SHA-256, `product.json` / `qa_report.json` writer, Golden Tile polygons from `common.tiles.golden_cells()` |
| `build_aoi.py` | provinces minus big inland water (CBS `water = JA`) -> `randstad_land` |
| `build_buildings.py` | bronze extract with DuckDB (bbox filter) -> `force_2d`, `EPSG:7415 -> 28992`, `make_valid`, dissolve parts by `identificatie` -> `buildings` |
| `build_population.py` | CBS squares of one year, `EPSG:4326 -> 28992`, `pop_status` -> `population_100m` |
| `build_services.py` | OSM services (hospital, school, grocery, pharmacy, green_space) + green_public, Golden Tile + 5 km buffer |
| `build_access.py` | OSM drive graph (speeds: maxspeed or highway-class mean), hospital drive time per CBS square |
| `publish_m1.py` | uploads with `lake.publish()` only (ADR-016). Dry run by default, refuses to upload a product twice |

Results are written to `data/m1/out/<product>/` (ignored by Git). Run from the repo root:

```
.venv\Scripts\python.exe src\m1_vector\build_aoi.py
.venv\Scripts\python.exe src\m1_vector\build_buildings.py
.venv\Scripts\python.exe src\m1_vector\build_population.py
.venv\Scripts\python.exe src\m1_vector\publish_m1.py --only buildings            # dry run
.venv\Scripts\python.exe src\m1_vector\publish_m1.py --only buildings --upload   # RUN_MODE sample
.venv\Scripts\python.exe src\m1_vector\publish_m1.py --only aoi --upload --confirm-prod
```

## Decisions

- **Land area:** the PDOK `Landgebied` layer still contains inland water (41,543 km2 for the whole country), so land only is obtained by removing the CBS large inland water neighbourhoods (`water = JA`) from the four provinces. Small water bodies inside land neighbourhoods stay in the area (ADR-017).
- **Building height:** `height_m = max(height)` over the building parts with `clip(lower=0)`. In LOD 1.3 `height` is already relative to the ground (checked against the LOD 1.2 WFS data: 69.8 % of 164,729 buildings within 1 m). It is a representative height, not the highest roof point (M0).
- **MultiPolygon buildings are kept** so that `identificatie` stays unique (M0).
- **Source version:** the download page publishes no version tag, so `source_version = 3dbag_lod13_<year>-<month of download>` (M0 rule).
- **Population year:** 2024, the latest of the 25 years (2000-2024) in the service; the service has one row per square and year, so the year filter is mandatory. Values are rounded to multiples of 5 by CBS.
- **Population squares** come as single-part MultiPolygon and are converted to Polygon (lossless).
- **`-99997`** (CBS suppressed) is kept verbatim with `pop_status = suppressed`; zero is `published` (M0). Conversion to NULL happens in M3.
- **Bronze** contains the raw sample extract only. The national 3D BAG file (747 MiB) is uploaded from the Azure VM at prod.

## Known caveats

- CBS Wijken en Buurten is not listed in `docs/ATTRIBUTIONS.md` (to be confirmed by M0).
- `config.py` and `fetch_aoi.py` are from the first stage (Utrecht municipality boundary) and are superseded by `build_aoi.py`.
- The first uploads used a local copy of the longer timeouts (4 MB chunks, 6 retries) that were added to `lake.py` afterwards (Issue #10); the values are identical.

## Services, green and access (added 26 Nov 2026, built by M3 to unblock the master table)

| Product | Golden Tile result |
|---|---|
| services | 1,314 points: school 538, grocery 370, green_space 297, pharmacy 93, hospital 16 (678 from polygons -> representative_point) |
| green_public | 21,232 non-overlapping polygons: forest 20,159 (142.2 km2), garden 753, park 284 (15.1 km2), recreation_ground 36; total 158.93 km2 = dissolved area |
| road_graph_drive | 27,794 nodes, 65,955 edges, 7,463 km; 359 edges without maxspeed got the highway-class mean |
| hospital_drive | 9,674 squares; reachable 9,388; snap > 300 m 278; no path 8; within 15 min 9,373; p50 349 s, p95 696 s |

- Area = Golden Tile + 5 km (`buffer_km_for_networks`), so hospitals just outside the tile count.
- `service_id` = `<osm element>/<osm id>:<service_type>` (one OSM object may carry two service types).
- Drive times are free-flow (no congestion); the snap distance (centroid -> node) is not converted to time.
- `leisure=garden` without `access=private` stays in green_public (OSM tagging limit).
- **green_public has no overlaps** (planar partition, 28 Nov): OSM polygons overlap (parks inside woods, woods drawn twice), which double counted 5.62 km2 (3.4 %). Overlapping area now goes to the highest rank park > garden > recreation_ground > forest (then lowest `green_id`); 1,547 rows fully covered by a higher-ranked polygon were dropped. `sum(area_m2)` = dissolved union = 158.93 km2.
- `snapshot_date` / `retrieval_date` = download date of the raw Overpass files, not the build date.

## Not delivered yet

`landuse`, `road_graph_walk`, `water/*` (9 products): not used by the M3 master table (SCHEMA 3.1).
