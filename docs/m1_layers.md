# M1 layers (vector and network)

Owner: M1 · Stage: Golden Tile sample (SCHEMA v1.1) · Code: `src/m1_vector/`

## Products of this stage

| Product | Container / path | Source | Notes |
|---|---|---|---|
| `bronze/bag3d_lod13` | bronze | 3D BAG LOD 1.3 national GeoParquet (source.coop mirror) | sample extract of the Golden Tile bbox (+50 m), raw: EPSG:7415, with Z, 13 columns, nothing cleaned |
| `silver/aoi/randstad_land` | silver, **prod** | PDOK Provinciegebied minus CBS large inland water | 4 provinces, land only, 8,850.3 km2 (ADR-017) |
| `silver/vector/buildings` | silver/samples | 3D BAG LOD 1.3 | one row per building (SCHEMA 1.2) |
| `silver/vector/population_100m` | silver/samples | CBS Vierkantstatistieken 100 m via PDOK OGC API, `jaarcode=2024` | SCHEMA 1.3, `-99997` kept verbatim |

The `run_id` of every upload is listed in the pull request.

## Scripts

| Script | What it does |
|---|---|
| `m1_utils.py` | paths, SHA-256, `product.json` / `qa_report.json` writer, Golden Tile polygons from `common.tiles.golden_cells()` |
| `build_aoi.py` | provinces minus big inland water (CBS `water = JA`) -> `randstad_land` |
| `build_buildings.py` | bronze extract with DuckDB (bbox filter) -> `force_2d`, `EPSG:7415 -> 28992`, `make_valid`, dissolve parts by `identificatie` -> `buildings` |
| `build_population.py` | CBS squares of one year, `EPSG:4326 -> 28992`, `pop_status` -> `population_100m` |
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

## Not delivered yet

`services` (5 types), `green_public`, `landuse`, `road_graph_drive` / `road_graph_walk`, `hospital_drive`, `water/*` (9 products): next pull request.
