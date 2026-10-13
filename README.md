# 🌍 GeoRisk-NL: 3D Smart City Climate Risk & Accessibility Platform
### *End-to-End Big Data & Federated Compute Pipeline — Gemeente Utrecht Pilot*

![Status](https://img.shields.io/badge/Status-Active_Development-success?style=flat-square)
![Architecture](https://img.shields.io/badge/Architecture-Federated_Compute_%26_Medallion-0078D4?style=flat-square)
![CRS](https://img.shields.io/badge/CRS-EPSG:28992_(RD_New)-orange?style=flat-square)
![Grid](https://img.shields.io/badge/Spatial_Index-Uber_H3_(Res_9)-6c5ce7?style=flat-square)

**GeoRisk-NL** is an enterprise-grade, cloud-native Spatial Data Platform designed to model urban climate risks, environmental quality, and emergency healthcare accessibility at the individual building level for **Gemeente Utrecht, Netherlands**.

---

## 🏗️ 1. Architecture: Federated Compute & Zero-Egress Storage

To handle massive geospatial datasets (OSM, Satellite Imagery, DEM) without local hardware bottlenecks or exorbitant cloud costs, this project pioneers a **Decoupled Storage & Federated Compute** architecture across multiple Azure environments:

1. **Central Immutable Data Lake (Storage Node):** A single Azure Data Lake Gen2 acts as the ultimate source of truth, utilizing a strict Medallion Architecture (`bronze/` ➔ `silver/` ➔ `gold/`).
2. **Federated Cloud Compute (Compute Nodes):** Engineers deploy independent, high-RAM Ubuntu Virtual Machines on personal Azure accounts to ingest and process massive APIs at backbone speeds (Zero-Egress).
3. **Secure SAS Delivery:** Processed, cleaned, and heavily compressed artifacts (`GeoParquet` and `COG`) are pushed directly to the central Data Lake using scoped Azure SAS Tokens (`Write/Add` only, no `Delete` access).

---

## 🛠️ 2. Modern Spatial Tech Stack

- **Cloud Infrastructure:** Azure ADLS Gen2, Azure Ubuntu VMs, Scoped SAS Tokens, `.env` Secrets.
- **Big Data & Earth Observation:** `Google Earth Engine (GEE)` Python API, `Rasterio`, `RichDEM` (Flow Accumulation).
- **Vector & Network Engine:** `GeoPandas`, `Shapely`, `NetworkX` (15-min isochrones routing), `PyArrow`.
- **Analytics & Fusion:** Uber `H3-py` (Resolution 9), `DuckDB Spatial`, `Rasterstats`, `SciPy` (Z-Score Normalization).
- **Serving & 3D UI:** `PostgreSQL + PostGIS`, `FastAPI`, `MapLibre GL JS` (3D Extrusions), `Telegram Bot API` for automated alerts (>85% Risk).

---

## 👥 3. Engineering Team & Ownership Matrix (`M0` – `M5`)

| Role | Engineer | Core Responsibilities & Federated Tasks | Target Azure Delivery |
| :--- | :--- | :--- | :--- |
| **👑 M0** | **Tech Lead & Cloud Architect** | Architect the Federated Compute model, provision central Azure ADLS, manage SAS security, enforce GitHub CI/CD rules, and review PRs. | `docker-compose.yml`, `.gitignore`, SOP Guardrails |
| **🟦 M1** | **Vector & Network Eng.** | Spin up Azure VM, ingest PDOK (`3D BAG` with height, `NWB`), `CBS`, `RIVM`, and `OSM`. Compute 15-min routing graphs via `NetworkX`. | **`silver/`**: `GeoParquet` files (buildings, roads, population, isochrones) |
| **🟩 M2** | **Raster & Environment Eng.** | Offload multi-spectral math (NDVI, LST, Soil Moisture, Night Lights) to **GEE**. Compute D8 Flow Accumulation locally on `AHN DEM`. | **`silver/`**: `COG (.tif)` rasters (ndvi, lst, flow_accumulation) |
| **🟨 M3** | **H3 Spatial Fusion Eng.** | Generate Utrecht H3 Res 9 Grid. Execute spatial joins (Vectors) and zonal stats (Rasters) per `h3_id` on the cloud VM. | **`gold/`**: One unified Master Table (`Parquet`) |
| **🟪 M4** | **Risk Data Scientist** | Pull Gold table, apply **Z-Score Normalization**, engineer the weighted composite `Risk_Score` (0–100). | **`gold/`**: Final Risk Table + `model_card.md` |
| **🟥 M5** | **3D Dashboard Developer** | Load Gold table into local Docker `PostGIS`. Build `FastAPI` endpoints, render 3D colored buildings in `MapLibre`, deploy Telegram alerts. | **`dev` Branch**: Full 3D Web App & API backend |

---

## 📂 4. Repository Structure

```text
georisk-nl/
├── notebooks/          # 🧪 STEP 1: Sandbox EDA on micro-samples before cloud execution
├── src/                # ⚙️ STEP 2: Production Python scripts to run on Cloud VMs
├── infrastructure/     # 🐳 Dockerfiles & reproducible spatial environments (GDAL, GEOS)
├── tests/              # ✅ Automated EPSG:28992 validation and schema checks
├── dbt_project/        # 📊 In-database SQL transformations (PostGIS phase)
├── dags/               # ⏱️ Apache Airflow DAGs for future orchestration
├── .gitignore          # 🛡️ Strict exclusions blocking massive local data & secrets
└── docker-compose.yml  # 🚀 One-command local PostGIS environment for the UI dev
