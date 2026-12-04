# GeoRisk-NL M5 — Power BI Desktop Guide

## Connection Details (Local Docker PostGIS)
Power BI Desktop connects **only** to the local PostGIS container using the read-only `bi_reader` role and flat, geometry-free views (`v_bi_cells`, `v_bi_indicators_long`). Never connect directly to ADLS or embed credentials/SAS in `.pbix` or git.

- **Connector:** PostgreSQL database
- **Server:** `localhost:5432` (or Server `localhost`, Port `5432`)
- **Database:** `georisk`
- **Role / Username:** `bi_reader` (SELECT-only on `v_bi_cells` and `v_bi_indicators_long`)
- **Password:** Entered by the user at open time (local dev value is `BI_READER_PASSWORD` in `.env`, never stored in git or `.pbix`).
- **Data Connectivity Mode:** Import (recommended for responsive slicers & cross-filtering).

## Shared Design Theme
Import the generated theme file before building visuals:
- **View → Themes → Browse for themes →** `src/m5_dashboard/georisk.theme.json`
- Flood domain must always be labeled: **`pluvial screening proxy (not hydrodynamic)`**
- `unknown` risk class uses neutral `#bdbdbd` (never merged into another class or shown as `0`).
- `NULL` values remain blank (never `0`).

## Required Pages (6)
1. **Executive overview:** KPI cards (Total Cells `4,116`, Avg Livability `0.625`, % High + Elevated `11.8%`, Unknown count `87`, Data Completeness, Weakest Domain), Risk Class donut, Composite histogram, Top-N highest-risk cells table.
2. **Domains:** 5 domain means bar/radar chart (with Flood labeled `pluvial screening proxy (not hydrodynamic)`), domain ranking, domain vs. risk class matrix.
3. **Indicators:** 19 indicators from `v_bi_indicators_long` split by `is_scored` into **12 Scored** and **7 Context-only** (context-only values are never colored as scores).
4. **Data quality:** Completeness distribution, `unknown` cells count & share, NULL counts per indicator.
5. **Cell drill-through:** Drill-through filter on `h3_id` showing composite score, `risk_class`, 5 domain scores, and all 19 indicators.
6. **About / provenance:** Pinned `run_id`s, `model_version` (`cad694784ec4468b`), `thresholds.yaml` bins, `docs/MODEL_CARD.md` reference, and sample (`utrecht_golden_tile`) status note.