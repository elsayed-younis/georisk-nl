# GeoRisk-NL — Architecture

Reference: v4.1 §2, §17.

## Flow
M0 (Governance) → M1 (Vector) + M2 (Raster) → M3 (H3) → M4 (Indicators) → M5 (Delivery)

## Storage (Azure Data Lake Gen2)
- bronze/ (raw, never modified)
- silver/ (cleaned, EPSG:28992)
- gold/   (master + risk + releases)
- quarantine/ (failed outputs)

## Non-negotiable rules
1. Every upload through lake.publish() — no manual paths
2. -99997 ≠ zero (suppressed)
3. Raster keeps native resolution
4. _SUCCESS written last
5. Every PR reviewed by M0 before merge to dev
