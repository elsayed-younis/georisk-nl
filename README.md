# 🌍 GeoRisk-NL: Urban Risk & Environmental Quality Platform

Welcome to the **GeoRisk-NL** project repository. This is an enterprise-grade, cloud-native Spatial Data Platform designed to evaluate urban risks (flood, heat), environmental quality (air, canopy), and service accessibility across the Netherlands.

## 🏗️ Architecture Overview (Modern Spatial Data Stack)
We utilize a **Medallion Architecture (Bronze, Silver, Gold)** combined with a unified **H3 Hexagonal Spatial Index** to fuse raster, vector, and network data at scale.

### 🛠️ Tech Stack & Tools
* **Orchestration & DataOps:** Apache Airflow, Docker, GitHub Actions (CI/CD).
* **Big Data & Geo-Computation:** PySpark, Apache Sedona, GeoPandas, Rasterio.
* **Analytics & Fusion (Gold Layer):** dbt (Data Build Tool), DuckDB Spatial, H3-py.
* **Storage & Cloud:** Azure Data Lake Storage Gen2 (Immutable GeoParquet/COGs).
* **Serving & UI:** PostgreSQL + PostGIS, FastAPI, MapLibre GL JS, Power BI.

---

## 📂 Repository Structure
```text
georisk-nl/
├── dags/                  # Apache Airflow DAGs for pipeline orchestration
├── dbt_project/           # dbt models for the Gold Layer (H3 Fusion & Metrics)
├── infrastructure/        # Terraform scripts, Dockerfiles, and CI/CD configs
├── notebooks/             # Jupyter notebooks for exploratory data analysis (EDA)
├── src/                   # Core Python modules (Ingestion, Vector/Raster ETL)
│   ├── ingestion/         # API connectors (PDOK, CBS, RIVM)
│   ├── vector_etl/        # Cleaning and Routing Graph (OSMnx/pgRouting)
│   └── raster_etl/        # Sentinel/AHN processing & Green Canopy engines
├── tests/                 # Data Quality Checks and unit tests (Pytest)
├── .gitignore             # Ignored large data files and secrets
└── README.md              # Project documentation