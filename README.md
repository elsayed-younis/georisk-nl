# 🌍 GeoRisk-NL

## Start Here — Team Navigation (Active Branch: `dev`)

Every engineer works on a personal `feature/mX-...` branch and opens Pull Requests to **`dev`** (`main` is reserved for verified releases by M0).

| Role | Read First (In Order) | Code Folder |
| --- | --- | --- |
| **All Engineers** | `docs/WORKFLOW.md` · `docs/CHARTERS.md` · `docs/SCHEMA.md` (v1.1) · `docs/ATTRIBUTIONS.md` | `src/common/` (read-only) |
| **M1 (Vector & Networks)** | `docs/WORKFLOW.md` (§4 M1) · `docs/SCHEMA.md` (§1) · `config/aoi.yaml` · `config/golden_tile.yaml` | `src/m1_vector/` |
| **M2 (Rasters & RS)** | `docs/WORKFLOW.md` (§4 M2) · `docs/SCHEMA.md` (§2) · `docs/ADRs/ADR-018.md` & `ADR-019.md` | `src/m2_raster/` |
| **M3 (H3 Fusion)** | `docs/WORKFLOW.md` (§4 M3) · `docs/SCHEMA.md` (§3) · `config/randstad_tiles.yaml` | `src/m3_fusion/` |
| **M4 (Risk & Scoring)** | `docs/WORKFLOW.md` (§4 M4) · `docs/SCHEMA.md` (§4) · `docs/ADRs/ADR-013.md` & `ADR-014.md` | `src/m4_risk/` |
| **M5 (Delivery & UI)** | `docs/M5_DELIVERY.md` · `docs/WORKFLOW.md` (§4 M5) · `docs/SCHEMA.md` (§5) | `src/m5_serving/` |

---

### *Which neighborhoods in the Netherlands face the most environmental risks?*

> An open-source platform that maps **environmental hazards**, **population exposure**, and **service access** across the Randstad region — built with transparency and reproducibility as core principles.

[![Status](https://img.shields.io/badge/status-active%20development-yellow)]()
[![Region](https://img.shields.io/badge/region-Randstad%20🇳🇱-orange)]()
[![Architecture](https://img.shields.io/badge/architecture-Medallion%20%2B%20H3-blue)]()
[![Python](https://img.shields.io/badge/python-3.11%2B-blue)]()
[![License](https://img.shields.io/badge/license-MIT-green)]()

---

## ⚡ TL;DR

| Question | Answer |
|---|---|
| **What?** | A data platform mapping environmental risks across 4 Dutch provinces |
| **Why?** | To help decision-makers see where risks overlap with vulnerable populations |
| **Where?** | Randstad: Noord-Holland, Zuid-Holland, Utrecht, Flevoland |
| **How?** | By combining satellite imagery, government data, and population stats on a hexagonal grid |
| **Is it a prediction?** | ❌ No — it's a **screening tool**, not a forecast |

---

## 🤔 The Problem We're Solving

The Randstad is home to **8.6 million people** living in a dense, complex environment. Decision-makers face questions like:

> *"Where are residents most exposed to heat, flooding, and poor air quality — while also lacking access to healthcare and green spaces?"*

Today, this data exists in **dozens of disconnected sources**: satellite imagery, government registries, sensor networks. No single view exists.

```
🏭 Pollution data     →   RIVM
🌡️ Heat data          →   KNMI / Sentinel
🏠 Building data      →   BAG / Kadaster
👥 Population data    →   CBS
🌳 Green space        →   BGT
💧 Water risk         →   AHN
🏥 Services           →   OpenStreetMap
```

**Result:** Analysts spend 80% of their time gathering data and 20% analyzing it. Insights stay fragmented.

---

## 💡 Our Approach

We built a **transparent pipeline** that:

1. 📥 **Collects** data from authoritative Dutch sources
2. 🔍 **Validates** every dataset with documented quality checks
3. 🧩 **Integrates** everything onto a common hexagonal grid (H3)
4. 📊 **Produces** comparable indicators — no hidden assumptions
5. 🌐 **Publishes** results that anyone can verify and reproduce

### 🔑 Core Principles

> ✨ **Every number on our map can be traced back to its source**
>
> 🚫 **We never silently convert missing data to zero**
>
> 🎨 **We don't decide "good" vs "bad" — we let the data speak, and let analysts interpret**
>
> 📏 **We preserve the original resolution of every dataset — no forced averaging**
>
> 🗂️ **Raw data is never overwritten — every version is preserved**

---

## 🗺️ Where We Work

```
         🌊 North Sea
              │
    ┌─────────┴──────────┐
    │  NOORD-HOLLAND     │  🏙️ Amsterdam, Haarlem
    ├────────────────────┤
    │  FLEVOLAND         │  🏙️ Almere, Lelystad
    ├────────────────────┤
    │  UTRECHT           │  🏙️ Utrecht, Amersfoort
    ├────────────────────┤
    │  ZUID-HOLLAND      │  🏙️ Rotterdam, The Hague
    └────────────────────┘
```

| Statistic | Value |
|---|---|
| 📏 **Area** | 8,850 km² (land only) |
| 👥 **Population** | ~8.6 million |
| 🏠 **Buildings** | ~3.5 million |
| 🎯 **Analysis grid** | ~95,000 hexagonal cells (H3 Res 9) |

---

## 🏗️ How It Works

```
   📥 SOURCES              🔧 PROCESSING             🎯 OUTPUTS
   ──────────              ──────────────            ──────────
   
   Satellites ─┐           ┌─ Vector Pipeline ─┐
   Government ─┤           │  (buildings,      │
   Surveys ────┼──→ 🥉 ──→ │   roads, people)  │──→ 🥇 ──→ 🗺️ Interactive Map
   Sensors ────┤  BRONZE   │                   │  GOLD     📊 Dashboards
   OSM ────────┘           └───────────────────┘           📈 Research APIs
                                   ↑
   Satellites ─┐           ┌─ Raster Pipeline ─┐
   AHN/Lidar ──┼──→ 🥈 ──→ │  (vegetation,     │
   Climate ────┘  SILVER   │   heat, terrain)  │
                            └───────────────────┘
```

### The Medallion Architecture

| Layer | Purpose | Example |
|---|---|---|
| 🥉 **Bronze** | Raw source data, never modified | Original satellite image |
| 🥈 **Silver** | Cleaned & validated | Cloud-masked NDVI |
| 🥇 **Gold** | Integrated & analyzed | Risk score per hex cell |

---

## 📊 What We Measure

We produce **screening indicators** — transparent metrics that highlight where multiple risks may overlap.

| Category | Example Indicators | Source |
|---|---|---|
| 🌡️ **Heat** | Land surface temperature, urban heat islands | Sentinel-2, Landsat |
| 💧 **Water** | Terrain-based flood screening | AHN, RIVM |
| 🌳 **Green space** | Vegetation cover, canopy height, park access | Sentinel-2, BGT, OSM |
| 🏭 **Air quality** | NO₂, PM2.5 exposure | RIVM GCN |
| 👥 **Vulnerability** | Population density, age distribution | CBS |
| 🏥 **Access** | Distance to hospitals, schools, grocery | OSM |
| 🏠 **Built environment** | Building density, impervious surfaces | BAG, BGT |

> ⚠️ **Important:** These are *screening indicators*, not predictions. We flag areas that deserve attention — we don't forecast disasters.

---

## 🔬 What Makes Us Different

| Traditional Approach | GeoRisk-NL |
|---|---|
| ❌ Hidden data transformations | ✅ Every step documented and versioned |
| ❌ "Missing data" silently becomes zero | ✅ Missing stays missing — transparently flagged |
| ❌ One-size-fits-all color schemes | ✅ Analysts define interpretation per indicator |
| ❌ Proprietary models, closed code | ✅ Open-source, fully reproducible |
| ❌ Forced 10m resolution for everything | ✅ Each dataset keeps its native resolution |
| ❌ Single monolithic pipeline | ✅ Independent modules (M1–M5) with clear contracts |

---

## 👥 The Team

| Role | Responsibility |
|---|---|
| 🏛️ **M0 — Tech Lead** | Architecture, contracts, governance |
| 🗺️ **M1 — Vector Engineer** | Buildings, roads, population data |
| 🛰️ **M2 — Raster Engineer** | Satellite imagery, elevation models |
| 🧩 **M3 — Integration Engineer** | H3 spatial grid, data fusion |
| 📊 **M4 — Analytical Engineer** | Indicators, scoring methodology |
| 🌐 **M5 — Delivery Engineer** | APIs, maps, dashboards |

Each engineer works independently with strict **data contracts** — ensuring compatibility without tight coupling.

---

## 🚀 For Engineers: Getting Started

<details>
<summary><b>👨‍💻 Click to expand technical setup instructions</b></summary>

### Prerequisites
- Python 3.11+
- Git
- Docker (optional, for PostGIS)
- Azure SAS tokens (distributed privately by M0)

### Quick Start

```bash
# Clone the repo
git clone https://github.com/elsayed-younis/georisk-nl.git
cd georisk-nl

# Create your feature branch
git checkout -b feature/m1-vector

# Set up your environment
cp .env.example .env
# Add your SAS tokens to .env

# Install dependencies
pip install -r infrastructure/requirements.in

# Read your charter
cat docs/CHARTERS.md
```

📖 **Full technical documentation:**
- [Architecture](docs/ARCHITECTURE.md)
- [Data Contracts](docs/SCHEMA.md)
- [Team Charters](docs/CHARTERS.md)
- [Design Decisions (ADRs)](docs/ADRs/)
- [Data Attributions](docs/ATTRIBUTIONS.md)

</details>

---

## 🤝 Contributing

We welcome contributions! Here's how:

1. 📖 Read our [Architecture docs](docs/ARCHITECTURE.md)
2. 🔍 Check [open issues](../../issues)
3. 🌱 Start with a `good first issue`
4. 🍴 Fork, branch, and PR to `dev`
5. ✅ Wait for M0 review

---

## 📜 Data Sources & Attribution

We use **open, authoritative Dutch data**:

| Source | Publisher | License |
|---|---|---|
| 3D BAG | TU Delft / Kadaster | CC BY 4.0 |
| CBS Population | CBS | CC BY 4.0 |
| PDOK Boundaries | Kadaster | CC BY 4.0 |
| BGT | Kadaster | CC BY 4.0 |
| AHN DTM | Rijkswaterstaat | CC BY 4.0 |
| Sentinel-2 | ESA | Free & Open |
| OpenStreetMap | OSM contributors | ODbL 1.0 |
| RIVM (air, noise) | RIVM | CC BY 4.0 |
| KNMI | KNMI | CC BY 4.0 |

Full attribution: [ATTRIBUTIONS.md](docs/ATTRIBUTIONS.md)

---

## ⚠️ Disclaimer

> **This platform produces *screening indicators*, not authoritative predictions.**
>
> - 🌊 Water-related outputs are terrain-based screening, **not** flood forecasts
> - 👥 Population × hazard products are comparison indices, **not** counts of affected individuals
> - 🎨 Color schemes reflect analyst-defined interpretations, not universal "good/bad" judgments
>
> **A complete map is not necessarily a correct map.** Always interpret indicators alongside their units, coverage, completeness, and documented limitations.

---

## 📞 Contact

**Project Lead:** M0 (Tech Lead)
**GitHub:** [@elsayed-younis](https://github.com/elsayed-younis)

- 💬 **Technical questions** → Open an [Issue](../../issues)
- 🔐 **Security issues** → Email privately (see SECURITY.md)
- 📧 **Data/access requests** → DM M0

---

<div align="center">

**Built with 🧡 for transparent, reproducible geospatial analysis**

*If this project helped you, please ⭐ the repo!*

</div>

---

## 🚀 M5 Delivery Architecture
M5 converts Gold into live products (PostGIS + FastAPI + MapLibre + Power BI + HTML Demo).
**No fake data:** every value traces to a real Gold product.
