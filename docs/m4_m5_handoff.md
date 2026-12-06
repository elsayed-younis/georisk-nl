# M4 → M5 handoff: reading `final_livability_table`

**For:** M5 (dashboards, map, API). **Owner of the content:** M4. Everything here is also in the release files
(`product.json`, `qa_report.json`); this page only says how to use them. The method itself is in `docs/MODEL_CARD.md`.

> M5 reads only from `gold/` through M0's `release.json` (charter). The run_ids below are the Golden Tile runs as of
> 3 Dec 2026; if `release.json` says something else, `release.json` wins.

## 1. What to read

| Product | Golden Tile run (gold/samples/...) | Use |
|---|---|---|
| `risk/final_livability_table` | `20261203T014002785Z-ed24` (supersedes `...-08ba`) | scores, classes, values, completeness |
| `master/h3_cells` | `20261128T112439064Z-527a` | cell geometry (EPSG:28992), join on `h3_id` |
| `master/master_table` | `20261128T113713728Z-0464` | only if you need a column M4 does not carry |

Newer Golden Tile runs were published on 6 Dec 2026. Use them once M0 pins them in `release.json`:
`master/master_table` `20261206T004924396Z-89a9` (same values as `...-0464`, plus `dem_mean_m`, `dem_min_m`,
`downstream_h3_id` and `ring_partly_outside_aoi`) and `risk/final_livability_table` `20261206T004951268Z-d3b6`
(identical scores and classes, built on that master run).

- One row per res 9 H3 cell: **4116 rows** on the Golden Tile, `h3_id` unique, same cell set as `h3_cells`.
- The table has **no geometry**: join `final_livability_table.h3_id = h3_cells.h3_id` (1:1). For web maps reproject to
  EPSG:3857 (or use `h3_id` directly with an H3-aware layer).
- `product.json` of the run carries everything a dashboard needs: `indicator_units`, `polarity`, `domains`,
  `weights`, `thresholds`, `risk_class_colors`, `visualization_rule` (per indicator), `column_labels`, `notes`.
  Read labels and colours from there instead of hard-coding them, so a new model version flows through.

## 2. Columns (56)

| Column | Type | Meaning |
|---|---|---|
| `h3_id` | string | key |
| `livability_score` | float32 0..1 | **1 = best**. Weighted mean of the indicator scores present in the cell |
| `risk_class` | string | `low` / `moderate` / `elevated` / `high` / `unknown`, from `livability_score` |
| `flood_domain_score` | float32 0..1 | 1 = best. Must be labelled **"pluvial screening proxy (not hydrodynamic)"** (`column_labels`) |
| `<id>_score` | float32 0..1 | 1 = best, for the 12 scored indicators (none for context indicators) |
| `<id>_value` | float32 | the raw indicator in its unit (`indicator_units`), 19 indicators, NaN kept |
| `<id>_completeness` | float32 0..1 | how much of the cell had valid data for that indicator; 0 where the value is NaN |
| `scaling_params` | JSON string | Winsorize p1/p99 + MinMax per indicator (for the "how was this scored" page) |
| `model_version` | string | `cad694784ec4468b` for this run; show it in the dashboard footer |

Scored indicators by domain (weights in `product.json → weights`, 0.2 per domain):

| Domain | Indicators |
|---|---|
| Heat | `lst_mean_c`, `imperv_frac`, `canopy_fraction` |
| Flood | `bluespot_max_m`, `bluespot_mean_m`, `flow_acc_p90` |
| Air | `no2_ugm3`, `pm25_ugm3` |
| Access | `svc_hospital_m`, `pop_share_within_15min` |
| Green | `ndvi_mean`, `green_m2_per_capita` |

Context only (value + completeness, no score): `rain_annual_mm`, `built_ratio`, `ndsm_p90`, `mean_height_m`,
`building_volume_m3`, `pop_total`, `n_buildings`.

## 3. Classes and colours (`config/thresholds.yaml`, approved)

| `risk_class` | `livability_score` | Colour | Golden Tile cells |
|---|---|---|---|
| low | ≥ 0.75 | `#fef0d9` | 475 |
| moderate | ≥ 0.50 | `#fdcc8a` | 3067 |
| elevated | ≥ 0.25 | `#fc8d59` | 487 |
| high | < 0.25 | `#d7301f` | 0 |
| unknown | NaN, or weighted completeness < 0.7 | `#bdbdbd` **hatched** | 87 |

- Low **risk** = high **livability**: the colour ramp goes light (good) → dark red (bad). Don't invert it.
- `unknown` must look different from every real class (grey + hatch), so missing data never reads as "low risk".
- 0 `high` cells is a real result on this tile (the class skew is documented in `MODEL_CARD.md` §6), not a bug.
  Keep `high` in the legend anyway.

## 4. Rules that keep the dashboard honest

1. **Never turn NaN into 0.** A missing value or score is "no data", not "no risk" or "worst". Filter or show it as
   `unknown`; Power BI: don't use "show items with no data = 0"; pandas: no `fillna(0)`.
2. **Averages over cells:** use the plain mean of `livability_score` over cells with a value, and show the count of
   `unknown` cells next to it. For a "people affected" view, weight by `pop_total_value` (some cells have 0 people).
3. **Scores are relative to the Golden Tile.** p1/p99 scaling is computed on these 4116 cells, so a score says "better
   or worse than the rest of this tile", not an absolute standard. Prod (full Randstad) will be rescaled and is not
   comparable cell-by-cell with the sample.
4. **Flood:** always the label from `column_labels`; never call it flood risk or inundation.
5. **Show the provenance:** `model_version`, the `final_livability_table` run_id and the master run_id
   (`product.json → source_run_ids`) on an "About" page.

## 5. Ideas for the three pages (`docs/M5_DELIVERY.md` §4)

Suggestions only; the dashboard design is M5's call.

- **Overview:** map of `risk_class`; cards: cells, mean livability, % per class, `unknown` count, population per class
  (sum of `pop_total_value`).
- **Analysis:** per domain, the indicator scores and raw values (unit from `indicator_units`, colour ramp from
  `visualization_rule`); completeness filter (e.g. hide cells with `<id>_completeness < 0.5`).
- **Comparison:** pick two cells or two areas and compare the 5 domain profiles (mean score per domain from the
  indicator scores in `domains`); show which indicators drive the difference.

## 6. Prod

The prod table (`gold/risk/final_livability_table`, full Randstad, ~103 k cells) has the same columns. It comes after
M3 publishes the prod master table and M0 gives the prod go. Only the run_ids in `release.json` change.

Questions on content: M4 on #16.
