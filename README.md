# GeoRisk-NL 🌍

**Geospatial Environmental Risk & Vulnerability Intelligence Platform**

## Scope
Randstad region, Netherlands — 4 provinces (Noord-Holland, Zuid-Holland, Utrecht, Flevoland).
~8,255 km² land | ~8.6M population | ~3.5M buildings.

## Architecture
Medallion Data Lake (Bronze → Silver → Gold) + H3 Spatial Grid.

| Module | Owner | Responsibility |
|---|---|---|
| M0 | Tech Lead | Architecture, contracts, releases |
| M1 | Vector Engineer | All vector data |
| M2 | Raster Engineer | All raster data |
| M3 | H3 Engineer | Spatial integration |
| M4 | Analytical Engineer | Indicators, scoring |
| M5 | Delivery Engineer | API, map, dashboards |

## Documentation
- **Constitution:** v4.1 (team channel)
- **Data Contracts:** `docs/SCHEMA.md`
- **Per-Engineer Charters:** `docs/CHARTERS.md`
- **Architecture:** `docs/ARCHITECTURE.md`
- **Decisions (ADRs):** `docs/ADRs/`

## Quick Start
1. `cp .env.example .env` and fill your SAS tokens
2. Read your Charter in `docs/CHARTERS.md`
3. Read the data contract for your products in `docs/SCHEMA.md`
4. Start with the Golden Tile (`config/golden_tile.yaml`)

## Non-negotiable rules
1. Every upload goes through `lake.publish()` — no manual paths
2. Missing ≠ Zero. `-99997` = suppressed, never convert to zero
3. Raster keeps native resolution — no forced 10m
4. Every product needs: `product.json` + `qa_report.json` + `_manifest.json` + `_SUCCESS`
5. Every PR reviewed by M0 before merge to `dev`
