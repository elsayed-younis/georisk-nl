
# 🌍 GeoRisk-NL



### *Which neighborhoods in the Netherlands face the most overlapping environmental risks?*



> An end-to-end, reproducible spatial data engineering & multi-hazard screening platform mapping **environmental hazards**, **population exposure**, and **service accessibility** across the **Randstad region (Netherlands)** on an H3 hexagonal grid.



[![Status](https://img.shields.io/badge/status-production%20ready-brightgreen)]()

[![Live 3D Explorer](https://img.shields.io/badge/Live%203D%20Dashboard-Vercel-000000?logo=vercel)](https://georisk-randstad-preview.vercel.app/#view=terrain&ind=risk_class&dim=3d)

[![Region](https://img.shields.io/badge/region-Randstad%20NL-orange)]()

[![Architecture](https://img.shields.io/badge/architecture-Medallion%20%2B%20H3-blue)]()

[![Python](https://img.shields.io/badge/python-3.11%2B-blue)]()

[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)



---



## 🌐 Live Interactive 3D Explorer



👉 **[Launch GeoRisk-NL 3D Randstad Explorer](https://georisk-randstad-preview.vercel.app/#view=terrain&ind=risk_class&dim=3d)**



> ⏳ **Initial Load Note (~45–60 seconds):** This static WebGL explorer streams the full **Randstad production dataset** (**103,065 H3 Res-9 cells**, 3D terrain relief, multi-domain risk scores, aerial imagery overlays, and the Golden Tile 5 m hydrological flow network) directly in the browser with zero server-side sampling. Please allow ~1 minute on first load; all filtering, layer toggles, and 3D navigation run smoothly afterward.



---



## ⚡ TL;DR



| Question | Answer |

|---|---|

| **What?** | Multi-hazard environmental risk & livability screening platform across 4 Dutch provinces |

| **Why?** | Identify where heat, flood exposure, air pollution, and service gaps overlap with resident populations |

| **Where?** | Randstad: **Noord-Holland, Zuid-Holland, Utrecht, Flevoland** (`8,850.3 km²` land only) |

| **How?** | Cloud-automated Medallion Lakehouse on Azure + native-resolution rasters/vectors fused onto **H3 Resolution 9** |

| **Is it a forecast?** | ❌ No — it is a **transparent screening tool**, not an operational disaster forecast |



---



## 🗺️ Study Area & Delivered Production Scale



| Metric | Verified Production Value |

|---|---|

| 📏 **Land Area (AOI)** | **8,850.3 km²** (`EPSG:28992`, 4 provinces, land-only) |

| 👥 **Population Covered** | **8,537,225 residents** across `139,003` CBS 100 m squares |

| 🏠 **3D Buildings** | **4,297,918 buildings** (`3D BAG LoD 1.3`, real `height_m`) |

| 🎯 **H3 Analysis Grid** | **103,065 H3 Res-9 cells** across **77 Res-5 processing tiles** |

| 💧 **Water Network** | **69,711 km** waterways (`737,076` lines) + `1,361 km²` waterbodies (`TOP10NL`) |

| 🌳 **Public Green Space** | **960.31 km²** planar-partitioned (`0` geometric overlaps) |

| 🛣️ **Drive Network** | **292,349 nodes** & **688,776 edges** (`88.8%` population within 15 min of 49 emergency hospitals) |



---



## 🏗️ Architecture — Automated Cloud Medallion Lakehouse



    📥 AUTHORITATIVE APIS      🔧 CLOUD VM PIPELINES (AZURE)       🎯 GOLD & SERVING

    ─────────────────────      ─────────────────────────────       ─────────────────

    3D BAG · CBS · OSM   ──┐   ┌─ M1: Vector & Networks ──┐

    PDOK TOP10NL         ──┼──▶│   8 published Silver     │───┐

                           │   └──────────────────────────┘   │

                           │   ┌─ M2: Rasters & Hydro ────┐   ├──▶ 🥇 GOLD (103,065 H3)

    AHN5 · GEE (S2/L8)   ──┼──▶│  13 published COGs &     │───┤     • master_table (71 cols)

    RIVM · ERA5 · CLMS   ──┘   │     terrain_rgb.pmtiles  │   │     • final_livability (56 cols)

         🥉 BRONZE             └──────────────────────────┘   │     • hydro flow_paths (5 m)

       (Raw Immutable)                 🥈 SILVER              │             │

                               (EPSG:28992 · QA PASS)         │             ▼

                                                              └──▶ 🌐 3D WebGL · PostGIS · FastAPI · Power BI



### 🔑 Core Engineering Principles

* **Full Provenance & Immutability:** Azure SAS write-once tokens (`racwl` — no Delete), `SHA-256` manifests (`_manifest.json`), and `--supersede` lineage tracking.

* **Strict Missing-Data Integrity (`NULL ≠ 0`):** Suppressed CBS cells (`-99997`), raster `NoData` (`-9999`), and external outages (Copernicus CLMS 403 flagged `upstream_clms_outage`) are never silently filled with zeros.

* **Native Resolution Preserved:** Every raster stays at its native resolution (`5 m` AHN/hydrology, `10 m` NDVI/canopy, `30 m` LST, `1 km` RIVM air, `9 km` ERA5-Land rain) and is fused cleanly onto H3 Res-9 via coverage-weighted zonal statistics.

* **Deterministic Cross-Platform Geometry:** Reprojection-safe union in `EPSG:28992` guarantees identical H3 cell universes (`103,065` cells / `77` tiles) across Linux and macOS, backed by `164+` automated `pytest` checks.



---



## 📊 Risk Domains & Delivered Scope



| Domain | Indicators | Source & Resolution |

|---|---|---|

| 🌊 **Flood & Hydrology** | `bluespot_max_m`, `bluespot_mean_m`, `flow_acc_p90`, 5 m D8 `flow_paths` & `outlets` | AHN5 DTM (`5 m`), TOP10NL (`waterdeel`), ERA5-Land (`9 km`) |

| 🌡️ **Urban Heat** | `lst_mean_c`, `canopy_fraction` *(+ `imperv_frac` flagged `upstream_clms_outage`)* | Landsat/Sentinel-2 via GEE (`30 m`), AHN nDSM (`10 m`), CLMS (`10 m`) |

| 🏭 **Air Quality** | `no2_ugm3`, `pm25_ugm3` | RIVM GCN (`1 km`) |

| 🌳 **Green Space** | `ndvi_mean`, `green_m2_per_capita` (k=1 ring, overlap-free) | Sentinel-2 (`10 m`), OpenStreetMap |

| 🏥 **Service Access** | `svc_hospital_m`, `pop_share_within_15min` (Dijkstra drive time) | OpenStreetMap (`49` vetted emergency hospitals), CBS (`100 m`) |

| 🏘️ **Urban Context** | `pop_total`, `n_buildings`, `mean_height_m`, `built_ratio`, `dem_mean_m`, `downstream_h3_id` | CBS 2024 (`100 m`), 3D BAG LoD 1.3, AHN5 DTM |



> **Full Randstad Classification (`model_version: cad694784ec4468b`):** `3,462` Low · `80,658` Moderate (`7.10M` residents) · `9,192` Elevated (`1.42M` residents) · `1` High · `9,752` Unknown (coastal/unpopulated fringes holding only `64` residents in total).



---



## 📦 Repository Structure & Modules



| Module | Scope | Code Folder | Key Docs |

|---|---|---|---|

| **M0 — Architecture & Governance** | Contracts, ADRs (`001–020`), Azure Lakehouse, `release.json` | `src/common/` · `config/` | [`SCHEMA.md`](docs/SCHEMA.md) · [`WORKFLOW.md`](docs/WORKFLOW.md) |

| **M1 — Vector & Networks** | 8 published Silver layers (3D BAG, CBS, OSM, TOP10NL) | `src/m1_vector/` | [`m1_layers.md`](docs/m1_layers.md) |

| **M2 — Rasters & Hydrology** | 13 published COG / PMTiles assets (AHN, GEE, RIVM, ERA5) | `src/m2_raster/` | [`m2_layers.md`](docs/m2_layers.md) · [`m2_prod_design.md`](docs/m2_prod_design.md) |

| **M3 — H3 Spatial Fusion** | `103,065`-cell master table + 5 m burned D8 flow routing | `src/m3_fusion/` | [`m3_fusion.md`](docs/m3_fusion.md) · [`ADR-020.md`](docs/ADRs/ADR-020.md) |

| **M4 — Risk & Livability Scoring** | Multi-domain normalization, completeness gate, model card | `src/m4_risk/` | [`MODEL_CARD.md`](docs/MODEL_CARD.md) · [`m4_m5_handoff.md`](docs/m4_m5_handoff.md) |

| **M5 — Serving, API & Dashboards** | PostGIS + FastAPI + PMTiles + Power BI (`GeoRisk_Pro.end.pbix`) + 3D Explorer | `src/m5_serving/` · `src/m5_api/` · `src/m5_dashboard/` · `tools/preview/` | [`M5_DELIVERY.md`](docs/M5_DELIVERY.md) · [`m5_golden_tile_validation.md`](docs/m5_golden_tile_validation.md) |



---



## 🚀 Getting Started (Reproducibility)



    git clone https://github.com/elsayed-younis/georisk-nl.git

    cd georisk-nl

    cp .env.example .env



    # Install core & fusion dependencies

    pip install -r infrastructure/requirements.in

    pip install -r infrastructure/requirements-m3.txt



    # Run automated offline verification suite

    pytest tests/test_m1_*.py tests/test_m3_*.py tests/test_m4_*.py



    # Launch M5 Serving Stack (PostGIS + FastAPI + HTML Dashboard)

    docker compose up -d --build



*Pinned release artifacts are tracked in [`release.json`](release.json).*



---



## 📜 Data Sources & Licenses



| Source | Publisher | License |

|---|---|---|

| 3D BAG (LoD 1.3) | TU Delft / Kadaster | CC BY 4.0 |

| Vierkantstatistieken 100 m & Wijken en Buurten | CBS (via PDOK) | CC BY 4.0 |

| Bestuurlijke Gebieden & BRT TOP10NL | Kadaster (PDOK) | CC BY 4.0 |

| AHN5 (DTM / DSM) | Rijkswaterstaat / Het Waterschapshuis | CC0 / CC BY 4.0 |

| Sentinel-2 & Landsat 8/9 | ESA / USGS (via Google Earth Engine) | Free & Open |

| ERA5-Land Climate Reanalysis | ECMWF / Copernicus CDS | Copernicus License |

| RIVM GCN Air Quality (`NO₂`, `PM2.5`) | RIVM | CC BY 4.0 |

| OpenStreetMap (Services, Green, Roads) | OSM Contributors | ODbL 1.0 |

| Copernicus HRL Imperviousness | EEA / CLMS *(flagged `upstream_clms_outage`)* | Copernicus License |



Full attribution details: [`docs/ATTRIBUTIONS.md`](docs/ATTRIBUTIONS.md)



---



## ⚠️ Disclaimer

This platform produces **screening indicators**, not operational flood or disaster forecasts. Hydrological paths model gravity flow over the AHN terrain with burned TOP10NL waterways and do not simulate polder pumping stations, weirs, or urban sewer networks. Always interpret scores alongside their units, completeness flags, and [`docs/MODEL_CARD.md`](docs/MODEL_CARD.md).

