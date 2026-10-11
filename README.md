# 🌍 GeoRisk-NL: 3D Smart City Climate Risk & Accessibility Platform
### *End-to-End Spatial Data Engineering Pipeline — Gemeente Utrecht Pilot*

![Status](https://img.shields.io/badge/Status-Active_Development-success?style=flat-square)
![Cloud](https://img.shields.io/badge/Azure-ADLS_Gen2_(Medallion)-0078D4?style=flat-square&logo=microsoftazure)
![CRS](https://img.shields.io/badge/CRS-EPSG:28992_(RD_New)-orange?style=flat-square)
![Grid](https://img.shields.io/badge/Spatial_Index-Uber_H3_(Res_9)-6c5ce7?style=flat-square)
![Docker](https://img.shields.io/badge/Environment-Docker_%26_PostGIS-2496ED?style=flat-square&logo=docker)

**GeoRisk-NL** is an enterprise-grade, cloud-native Spatial Data Platform designed to model urban climate risks, environmental quality, and emergency healthcare accessibility at the individual building level for **Gemeente Utrecht, Netherlands**.

By fusing 3D municipal vector datasets, street networks, ground-level terrain models, and multi-spectral satellite imagery into a unified **Uber H3 Hexagonal Grid (Resolution 9)**, the platform delivers actionable 3D urban intelligence and automated high-risk alerts for decision-makers.

---

## 🎯 1. Key Capabilities & Urban Indicators

* **🏢 3D Building-Level Risk Profiling:** Integrates **3D BAG** building footprints and elevation attributes without the overhead of raw point-cloud LiDAR processing.
* **🌊 Flood & Terrain Hydrology:** Models surface water collection paths using **D8 Flow Accumulation** on high-resolution ground-level **AHN DEM**.
* **🌡️ Urban Heat Island (UHI) & Green Canopy:** Offloads heavy multi-spectral satellite computation to **Google Earth Engine (GEE)** to extract Land Surface Temperature (**Landsat 8/9 LST**), Vegetation Health (**Sentinel-2 NDVI**), Soil Moisture (**Sentinel-1 SAR**), and Urban Activity (**VIIRS Nighttime Lights**).
* **🚑 15-Minute Emergency Accessibility:** Computes real-world driving and walking isochrones to Utrecht hospitals using directed road graphs (**NWB** + **OSM**) via `NetworkX`.
* **💨 Demographic & Air Quality Exposure:** Incorporates **CBS 100m** population grids and **RIVM / Samen Meten** air sensor stations to weight environmental hazards by human exposure.
* **🚨 Interactive 3D Serving & Automated Alerts:** Serves final spatial marts through **PostGIS** and **FastAPI** into a **MapLibre GL 3D Dashboard**, supported by a real-time **Telegram Bot** that triggers alerts when hexagonal risk scores exceed `85%`.

---

## 🏗️ 2. System Architecture & Hybrid Compute Model

To achieve enterprise scalability while maintaining strict cloud cost governance, the platform enforces a **Decoupled Storage & Distributed Compute Architecture**:

1. **Central Single Source of Truth (Azure ADLS Gen2):**
   * Hosted in `Germany West Central` utilizing a **Medallion Architecture**:
     * 🥉 **`bronze/` (Raw Immutable):** Untouched backups of extracted municipal vector files and DEM tiles.
     * 🥈 **`silver/` (Cleaned & Aligned):** Geometrically validated layers reprojected to **`EPSG:28992`**, saved strictly as **`GeoParquet`** (vectors) and **`Cloud Optimized GeoTIFF - COG`** (rasters) clipped to the Utrecht bounding box.
     * 🥇 **`gold/` (Unified Analytics Mart):** Consolidated H3 Resolution 9 Master Table containing spatial joins, zonal statistics, and normalized composite `Risk_Score` (`0–100`).
2. **Zero-Cost Satellite Offloading:** All raw satellite filtering, cloud masking, and band math run remotely on **Google Earth Engine** servers; only final clipped indices are exported.
3. **Containerized Local & Distributed Compute:** Engineers develop and validate pipelines locally using a standardized **Docker + PostGIS** environment on sample subsets before executing full-scale Utrecht runs and syncing outputs to Azure via scoped **SAS Tokens**.

> *(Optional: Place workflow diagram image here using `![Architecture Diagram](docs/workflow_diagram.png)`)*

---

## 🛠️ 3. Modern Spatial Tech Stack

| Layer | Technologies & Libraries |
| :--- | :--- |
| **Cloud Storage & Security** | Azure Data Lake Storage Gen2 (HNS Enabled), Scoped SAS Tokens (`Read/Write/List/Add` — `No Delete`), `.env` Secret Management |
| **Vector & Network Engine** | `Python`, `GeoPandas`, `Shapely`, `PyProj`, `NetworkX` (Isochrone Routing), `PyArrow` (`GeoParquet`) |
| **Raster & Earth Observation** | `Google Earth Engine (GEE) Python API`, `Rasterio`, `RichDEM` / `WhiteboxTools` (Flow Accumulation), `rio-cogeo` (`COG`) |
| **Spatial Fusion & Modeling** | `H3-py` (Uber H3 Res 9), `DuckDB Spatial`, `Rasterstats` (Zonal Stats), `SciPy` / `Scikit-Learn` (Z-Score Normalization), `dbt` |
| **Serving, 3D UI & Alerting** | `PostgreSQL + PostGIS`, `FastAPI`, `MapLibre GL JS`, `Telegram Bot API` |
| **DataOps & Governance** | `Docker & Docker Compose`, `Apache Airflow` (DAGs), `GitHub Branch Rulesets` (Protected `main` & `dev`), `GitHub Projects (Kanban)` |

---

## 👥 4. Engineering Team & Ownership Matrix (`M0` – `M5`)

The project is structured into six specialized engineering stations with strict data handoff contracts (`DELIVERY` checkpoints):

| Station | Role Title | Core Responsibilities & Pipeline Scope | Primary Deliverables |
| :--- | :--- | :--- | :--- |
| **👑 M0** | **Platform, Cloud & DataOps Lead** | Provision Azure ADLS Gen2 (`bronze`, `silver`, `gold`), manage scoped SAS security, architect the unified Docker/PostGIS environment, enforce GitHub branch protection (`main`/`dev`), manage Kanban workflows, and conduct Pull Request code & data quality reviews. | Cloud Infrastructure, `docker-compose.yml`, `.gitignore`, CI/CD Guardrails, PR Approvals |
| **🟦 M1** | **Vector & Network Engineer** | Extract PDOK (`3D BAG` buildings with height, `NWB` roads), `CBS 100m` population, `RIVM` air quality points, and `OSM` hospitals. Fix invalid geometries, reproject to `EPSG:28992`, and compute 15-min hospital isochrones via `NetworkX`. | **`silver/`**: Clean `GeoParquet` files (`buildings`, `roads`, `population`, `air_stations`, `isochrones`) |
| **🟩 M2** | **Raster & Environment Engineer** | Write GEE Python scripts for cloud-masked `NDVI` (Sentinel-2), `LST` (Landsat 8/9), `Soil Moisture` (Sentinel-1), and `Night Lights` (VIIRS). Process `AHN DEM` for D8 Flow Accumulation. Clip and align all grids to Utrecht BBox (`EPSG:28992`). | **`silver/`**: Aligned `COG (.tif)` rasters (`ndvi`, `lst`, `soil_moisture`, `night_lights`, `flow_accumulation`) |
| **🟨 M3** | **H3 Spatial Fusion Engineer** | Generate H3 Resolution 9 hexagonal grid across Gemeente Utrecht. Execute spatial joins on `M1` vector layers and compute zonal statistics (`mean`/`max`) on `M2` COG rasters per `h3_id`. | **`gold/`**: One unified Master Table (`Parquet`) keyed by `h3_id` with all urban/climate indicators |
| **🟪 M4** | **Risk Scoring Data Scientist** | Pull Gold Master Table, apply **Z-Score Normalization** to unify indicator scales, engineer the configurable weighted risk function (`Flood + Heat + Pollution - Green`), and author scientific documentation. | **`gold/`**: Updated Master Table with `Risk_Score` (`0–100`) + `model_card.md` |
| **🟥 M5** | **Serving & 3D Dashboard Developer** | Load Gold table and Silver 3D buildings into Docker `PostGIS`. Build `FastAPI` endpoints, render 3D extruded buildings colored by `Risk_Score` with 2D NDVI/Flood base layers in `MapLibre`, and configure the `Telegram Bot` (>85% risk alerts). | **`dev` Branch**: Production Backend, 3D Web Application & Telegram Alert Service |

---

## 📊 5. Data Sources & Spatial Specifications

* **Target Study Area:** Gemeente Utrecht, Netherlands
* **Standard Coordinate Reference System (CRS):** `EPSG:28992` (Amersfoort / RD New)
* **Standard Spatial Aggregation Unit:** Uber H3 Hexagon Grid — `Resolution 9` (~0.1 km² average cell area)

| Dataset | Source / Provider | Type | Key Extracted Feature | Station |
| :--- | :--- | :--- | :--- | :--- |
| **3D BAG** | PDOK / TU Delft | Vector (Polygon) | Building footprints + ready-made 3D `height` | `M1` |
| **NWB Wegen & OSM** | PDOK / OpenStreetMap | Vector (Line/Point) | Directed road graph & hospital target locations | `M1` |
| **CBS Vierkanten (100m)** | Statistics Netherlands | Vector (Grid) | Resident population density per 100m cell | `M1` |
| **Samen Meten / RIVM** | RIVM API | Vector (Point) | Ground-level air pollution sensor measurements | `M1` |
| **Sentinel-2 & Landsat 8/9**| Copernicus / USGS (via GEE) | Raster (Optical/Thermal)| Vegetation index (`NDVI`) & Surface heat (`LST`) | `M2` |
| **Sentinel-1 & VIIRS** | ESA / NOAA (via GEE) | Raster (SAR/Night) | Surface soil moisture & nighttime radiance | `M2` |
| **AHN DEM** | PDOK (AHN) | Raster (Terrain) | Ground-level elevation & hydrological flow paths | `M2` |

---

## 📂 6. Repository Directory Structure

```text
georisk-nl/
├── notebooks/          # 🧪 Phase 1 (Sandbox): Sample extraction, EDA, CRS checks & visual validation (.ipynb)
├── src/                # ⚙️ Phase 2 (Production): Modular Python scripts for full Utrecht processing & Azure sync (.py)
├── infrastructure/     # 🐳 Dockerfile & reproducible geospatial system dependencies (GDAL, PROJ, GEOS)
├── dbt_project/        # 📊 In-database SQL transformations and analytical marts (PostGIS)
├── dags/               # ⏱️ Apache Airflow DAGs for end-to-end pipeline scheduling and orchestration
├── tests/              # ✅ Automated schema, geometry validity, and EPSG:28992 unit tests
├── .gitignore          # 🛡️ Strict exclusion rules blocking local data (data/, *.parquet, *.tif) & secrets (.env)
├── .env.example        # 🔑 Environment variable template for Azure ADLS SAS tokens and local DB credentials
├── docker-compose.yml  # 🚀 One-command orchestration for local PostGIS and container runtime
└── README.md           # 📘 Project documentation, architecture, and team SOP
