# M1 layers (vector and network)

Owner: M1 · Stage: **prod** (Randstad, `silver/aoi/randstad_land`) + Golden Tile samples · Code: `src/m1_vector/`

## Run modes

Every build script reads `RUN_MODE` (default `sample`):

| | `sample` | `prod` |
|---|---|---|
| Area | Golden Tile (12 H3 res 6 cells around Utrecht) | `silver/aoi/randstad_land` (4 provinces, land only, ADR-017) |
| Buffer | services / green / networks: + 5 km; buildings / population: tile; water: + 500 m | **+ 500 m for all layers** (M0, 5 Dec 2026) |
| Local output | `data/m1/out/<product>/` | `data/m1/prod/out/<product>/` |
| Lake path | `silver/samples/...` | `silver/...`, upload needs `--confirm-prod` |
| Where | laptop | Azure VM (prod data is pulled from the APIs on the VM, not from the laptop) |

In prod, Overpass is queried with the AOI outline + 500 m simplified by 250 m (a smaller query); results are then cut to the exact area.

## Prod products (uploaded 5-6 Dec 2026, all QA PASS)

| Product | run_id | Source | Result |
|---|---|---|---|
| `silver/vector/services` | `20261205T230530206Z-5a62` | OSM (Overpass, osmnx) | 10,849 points: school 4,203, grocery 4,114, green_space 1,633, pharmacy 850, hospital 49 |
| `silver/vector/green_public` | `20261205T230531161Z-f3ae` | OSM (Overpass, osmnx) | 172,284 non-overlapping polygons, 960.31 km2 = dissolved area: forest 146,799 (681.96 km2), park 2,496 (248.56 km2), garden 22,607 (12.86 km2), recreation_ground 382 (16.92 km2) |
| `silver/vector/population_100m` | `20261205T230533994Z-1c4b` | CBS Vierkantstatistieken 100 m via PDOK OGC API, `jaarcode=2024` | 139,003 squares, 8,537,225 inhabitants (published values), 854 suppressed (`-99997`) |
| `silver/vector/buildings` | `20261205T230535096Z-53ce` | 3D BAG LOD 1.3 | 4,297,918 buildings, 3,812 MultiPolygon, 3,619 geometries repaired; median height 6.16 m |
| `silver/network/road_graph` (`road_graph_drive.graphml`) | `20261205T230549765Z-067c` | OSM drive network (osmnx) | 292,349 nodes, 688,776 edges, 82,986 km; 6,182 edges without maxspeed got the highway-class mean; 830 strongly connected components |
| `silver/access/hospital_drive` | `20261205T230605516Z-6ce6` | population_100m + services + road_graph_drive | 139,003 squares: reachable 132,782, snap > 300 m 6,130, no path 91, within 15 min 123,481; p50 419 s, p95 975 s, max 2,276 s |
| `silver/water/waterways` | `20261206T040551247Z-5dc2` | BRT TOP10NL (Kadaster) via PDOK OGC API, `waterdeel_lijn` | 737,076 LineString, 69,711 km: waterloop 677,188, greppel / droge sloot 59,888 |
| `silver/water/waterbodies` | `20261206T040554592Z-9a88` | BRT TOP10NL (Kadaster) via PDOK OGC API, `waterdeel_vlak` | 134,514 polygons (52 MultiPolygon), 1,361.25 km2, clipped to the area |
| `silver/aoi/randstad_land` | listed in the PR | PDOK Provinciegebied minus CBS large inland water | 4 provinces, land only, 8,850.3 km2 (ADR-017) |

The run_ids are also posted on Issue #16, where M3 pins them.

## Golden Tile samples (`silver/samples/...`)

The first-stage samples (buildings, population, services, green_public, road_graph_drive, hospital_drive, `bronze/bag3d_lod13`) are kept; their run_ids are in the earlier PRs. New in this stage:

| Product | run_id | Result |
|---|---|---|
| `silver/water/waterways` | `20261206T025647742Z-d385` | 35,083 lines, 3,259 km |
| `silver/water/waterbodies` | `20261206T025802690Z-d9ca` | 5,748 polygons, 25.2 km2 (built before the clip rule; see Decisions) |
| `silver/vector/landuse` | not uploaded (v2 cancelled) | 80,228 polygons, QA PASS locally |

## Scripts

| Script | What it does |
|---|---|
| `m1_utils.py` | `RUN_MODE`, paths per mode, `study_area()` / `query_area()` / `coverage_area()`, SHA-256, `product.json` / `qa_report.json` writer |
| `osm_utils.py` | Overpass with pause, retries and cache; OSM ids; polygons -> representative points |
| `build_aoi.py` | provinces minus big inland water (CBS `water = JA`) -> `randstad_land` (always prod) |
| `build_buildings.py` | bronze extract with DuckDB -> 32 chunks (crc32 of `identificatie` % 32) -> `force_2d`, `EPSG:7415 -> 28992`, `make_valid`, keep polygon parts only, dissolve by `identificatie` |
| `build_population.py` | CBS squares of one year (resumable pages), `EPSG:4326 -> 28992`, `pop_status` |
| `build_services.py` | services (hospital, school, grocery, pharmacy, green_space) + green_public; rules in `config/services.yaml` |
| `build_road_graph.py` | OSM drive graph -> GraphML (walk graph: v2, cancelled) |
| `build_access.py` | hospital drive time per CBS square |
| `build_landuse.py` | OSM landuse polygons (Golden Tile only; v2 cancelled) |
| `build_water.py` | TOP10NL `waterways` / `waterbodies` (resumable pages); `build_water.py waterbodies` builds one layer |
| `publish_m1.py` | uploads with `lake.publish()` only (ADR-016). Dry run by default; refuses QA not PASS, a `run_mode` that differs from the upload mode, prod without `--confirm-prod`, and a product already uploaded (`--supersedes` for a correction) |

Tests: `tests/test_m1_services_rules.py` (config rules, exclusions, dedupe) and `tests/test_m1_publish_gate.py` (publish guards).

Run from the repo root:

```
# sample (laptop)
.venv\Scripts\python.exe src\m1_vector\build_water.py
.venv\Scripts\python.exe src\m1_vector\publish_m1.py --only waterways            # dry run
.venv\Scripts\python.exe src\m1_vector\publish_m1.py --only waterways --upload   # silver/samples

# prod (VM)
RUN_MODE=prod .venv/bin/python src/m1_vector/build_water.py
RUN_MODE=prod .venv/bin/python src/m1_vector/publish_m1.py --only waterways --upload --confirm-prod
```

## Decisions

- **Land area:** the PDOK `Landgebied` layer still contains inland water (41,543 km2 for the whole country), so land only is obtained by removing the CBS large inland water neighbourhoods (`water = JA`) from the four provinces. Small water bodies inside land neighbourhoods stay in the area (ADR-017).
- **Prod buffer + 500 m** for every layer (M0, 5 Dec 2026), so hospitals and roads just outside the provinces count.
- **Building height:** `height_m = max(height)` over the building parts with `clip(lower=0)`. In LOD 1.3 `height` is already relative to the ground (checked against the LOD 1.2 WFS data: 69.8 % of 164,729 buildings within 1 m). It is a representative height, not the highest roof point (M0).
- **MultiPolygon buildings are kept** so that `identificatie` stays unique (M0). After `make_valid` only Polygon parts are kept (a GeometryCollection broke the prod QA).
- **Source version:** the 3D BAG download page publishes no version tag, so `source_version = 3dbag_lod13_<year>-<month of download>` (M0 rule).
- **Population year:** 2024, the latest of the 25 years (2000-2024) in the service; the service has one row per square and year, so the year filter is mandatory. Values are rounded to multiples of 5 by CBS.
- **Population squares** come as single-part MultiPolygon and are converted to Polygon (lossless).
- **`-99997`** (CBS suppressed) is kept verbatim with `pop_status = suppressed`; zero is `published` (M0). Conversion to NULL happens in M3.
- **Hospitals = emergency hospitals only** (M0, 5 Dec 2026). Of 90 OSM features: 4 removed by speciality, 10 by `emergency=no`, 23 by name (`name_contains` in `config/services.yaml`: clinics, GGZ, rehabilitation, eye hospitals, ...), 4 duplicates (point inside polygon) -> 49. UMC Utrecht and WKZ are kept.
- **`service_id`** = `<osm element>/<osm id>:<service_type>` (one OSM object may carry two service types).
- **green_public has no overlaps** (planar partition): OSM polygons overlap (parks inside woods, woods drawn twice). Overlapping area goes to the highest rank park > garden > recreation_ground > forest (then lowest `green_id`). Prod: 93.46 km2 of overlap removed, 19,570 rows fully covered by a higher-ranked polygon dropped, 2,778 private / no-access polygons removed; `sum(area_m2)` = dissolved union = 960.31 km2.
- **`snapshot_date` / `retrieval_date`** = download date of the raw source files, not the build date.
- **Drive times** are free-flow (no congestion); the snap distance (centroid -> node) is not converted to time.
- **Water source = TOP10NL** (suggested by M3): one national, consistent source with width class and tidal flag.
- **Waterways are kept whole**; lines that intersect the area are not cut. `width_m` = middle of the TOP10NL width class (half the limit for `< x`, the limit for `> x`); empty for the 59,888 dry ditches, which have no class. Culverts, covered and dry ditches are kept (water still flows there).
- **Waterbodies are clipped to the area** (6 Dec 2026): unclipped, TOP10NL sea and big-lake polygons reached far outside it (one `zee` polygon alone was 6,530 km2; total 15,552 km2 against a 9,629 km2 area). The boundary cut 286 polygons, 52 of them into MultiPolygon (ids stay unique). The Golden Tile sample was built before this rule and is unclipped.

## Licences and attribution

| Source | Products | Licence | Attribution |
|---|---|---|---|
| CBS (Vierkantstatistieken 100 m, Wijken en Buurten) | `population_100m`, `randstad_land` | CC BY 4.0 | Bron: CBS |
| 3D BAG (tudelft3d / 3DGI) | `buildings`, `bronze/bag3d_lod13` | CC BY 4.0 | 3D BAG by tudelft3d and 3DGI |
| Kadaster BRT TOP10NL (PDOK) | `waterways`, `waterbodies` | CC BY 4.0 | Bron: Kadaster / BRT TOP10NL |
| OpenStreetMap | `services`, `green_public`, `road_graph`, `landuse` | ODbL 1.0 | © OpenStreetMap contributors |
| OSM + CBS | `hospital_drive` | ODbL 1.0 (OSM) + CC BY 4.0 (CBS) | both lines above |

The licence of every product is also in its `product.json`.

## Known caveats
- **3D BAG heights:** 63 buildings are above 150 m and 3 above 300 m (777, 571, 316 m). Two groups: 3D BAG errors (777 m Amsterdam, 571 and 235 m Hoeksche Waard, 316 m Rotterdam, 246 m Gouda; the tallest building in the Netherlands is about 215 m) and real structures registered as BAG panden (Gerbrandy tower in IJsselstein 221 m, an Amsterdam chimney 173 m, wind turbines in Dronten ~169 m with 29 m2 footprints). Kept as delivered; downstream: drop `footprint_m2 < 50 and height_m > 100`, cap at 220 m.
- `leisure=garden` without `access=private` stays in green_public (OSM tagging limit).
- CBS Wijken en Buurten (used for `randstad_land`) still has to be added to `docs/ATTRIBUTIONS.md`.
- `config.py` and `fetch_aoi.py` are from the first stage (Utrecht municipality boundary) and are superseded by `build_aoi.py`.
- The first uploads used a local copy of the longer timeouts (4 MB chunks, 6 retries) that were added to `lake.py` afterwards (Issue #10); the values are identical.

## Not delivered (v2 cancelled by M0, 6 Dec 2026)

- `silver/vector/landuse` prod (the script works on the Golden Tile: 80,228 polygons, QA PASS; not uploaded).
- `silver/network/road_graph_walk`.
- The other 7 `water/*` products.

None of them is used by the M3 master table (SCHEMA 3.1).
