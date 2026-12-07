# M4 — Model Card: GeoRisk-NL livability & risk indicators

Owner: M4 · Contract: `docs/SCHEMA.md` §4 (v1.1) · Code: `src/m4_risk/` · Stage: Golden Tile sample (prod-ready code) · **Status: APPROVED (M0, 2026-12-03)**

> Polarity and interpretation rules were proposed by M4 and **approved by M0 on 2026-12-03** (ADR-013), together with
> the weights and thresholds (ADR-014). The table therefore carries `<id>_score` for the 12 scored indicators,
> `livability_score` and `risk_class`. Any change to `config/scoring.yaml` changes `model_version` and needs a new
> approval round.

## 1. Purpose and intended use

Screening-level comparison of H3 res 9 cells (~0.1 km²) in the Randstad on heat, pluvial flooding, air quality,
hospital access and public green. Intended for exploration and prioritisation dashboards (M5), not for decisions
about individual properties, insurance, or emergency planning.

## 2. Input

`config/m4_inputs.yaml` pins one gold master_table run per `RUN_MODE`; `fetch_master.py` checks every file by
SHA-256 against the run manifest.

| RUN_MODE | Input | Output | Status |
|---|---|---|---|
| `sample` | `gold/samples/master/master_table`, run `20261206T004924396Z-89a9` (4116 cells; supersedes `...-0464`) | `gold/samples/risk/final_livability_table` | ready to run (needs `AZURE_SAS_GOLD`) |
| `prod` | `gold/master/master_table`, run `20261207T002132383Z-38b2` (103,065 cells) | `gold/risk/final_livability_table`, run `20261207T002137946Z-6aaf` | published 7 Dec 2026 (§6b); upload needs `--confirm-prod` |

`RUN_MODE` comes from the shell, then `.env`, default `sample`. Sample and prod use separate local folders
(`data/m4/` vs `data/m4/prod/`) and separate upload logs, and every script refuses a build made in the other mode.

## 3. Output — `gold/risk/final_livability_table` (SCHEMA 4.1)

| Column | Rule |
|---|---|
| `h3_id` | PK, = master table |
| `<id>_value` | master column as float32, NaN kept (19 indicators) |
| `<id>_completeness` | 0..1 (19 indicators) |
| `<id>_score` | 0..1, 1 = best; only approved indicators with polarity ≠ `context` (12) |
| `flood_domain_score` | 0..1, 1 = best; weighted mean of the flood scores present — **pluvial screening proxy (not hydrodynamic)** |
| `livability_score` | weighted mean of the scores present (only while the methodology is approved) |
| `risk_class` | `low`/`moderate`/`elevated`/`high`/`unknown` from `thresholds.yaml` |
| `scaling_params` | JSON (p1, p99, min, max, n) per non-context indicator |
| `model_version` | `sha256(config/scoring.yaml)[:16]` |

If any weighted indicator or the methodology goes back to `draft`, the gates in `scoring.py` drop the affected
`_score` columns, `flood_domain_score` and `livability_score`, and every `risk_class` becomes `unknown` (ADR-014).

`product.json` also carries, for M5: `indicator_units`, `polarity`, `visualization_rule` per indicator, the effective
`weights` and `domains`, the `thresholds`, `column_labels` (`flood_domain_score` → "pluvial screening proxy (not
hydrodynamic)") and `risk_class_colors` (`config/thresholds.yaml`: sequential OrRd — low `#fef0d9`, moderate `#fdcc8a`,
elevated `#fc8d59`, high `#d7301f`, unknown `#bdbdbd` drawn hatched so missing never reads as low risk).

## 4. Indicators (`config/scoring.yaml`) — approved

| indicator_id | Domain | Polarity | Interpretation |
|---|---|---|---|
| `lst_mean_c` | heat | higher_is_worse | hotter summer surface = more heat stress (surface, not air) |
| `imperv_frac` | heat | higher_is_worse | more sealed surface = more heat retention + runoff |
| `ndvi_mean` | green | higher_is_better | more vegetation = more cooling and green amenity |
| `canopy_fraction` | heat | higher_is_better | more tree canopy = more shade |
| `green_m2_per_capita` | green | higher_is_better | more public green per resident |
| `bluespot_max_m` | flood | higher_is_worse | deeper depression = more ponding (pluvial screening proxy) |
| `bluespot_mean_m` | flood | higher_is_worse | deeper mean ponding (pluvial screening proxy) |
| `flow_acc_p90` | flood | higher_is_worse | more flow concentration (pluvial screening proxy) |
| `no2_ugm3` | air | higher_is_worse | worse air quality |
| `pm25_ugm3` | air | higher_is_worse | worse air quality |
| `svc_hospital_m` | access | higher_is_worse | farther from a hospital |
| `pop_share_within_15min` | access | higher_is_better | more residents within 15 min of a hospital |
| `rain_annual_mm` | — | context | ~constant at 9 km; cannot rank cells |
| `built_ratio` | — | context | density is neither good nor bad on its own |
| `ndsm_p90` | — | context | trees and buildings mixed |
| `mean_height_m` | — | context | no livability direction |
| `building_volume_m3` | — | context | urban mass / exposure |
| `pop_total` | — | context | exposure, not livability |
| `n_buildings` | — | context | exposure count |

Not indicators: `pop_suppressed_squares`, `area_m2`, `coverage_fraction`, `h3_resolution` (QA / geometry).

### Decisions (M0, PR #18 review, 2026-12-03)
1. Polarity / interpretation table above approved as proposed (ADR-013).
2. Context only: `rain_annual_mm` (915–957 mm, negligible spatial variance), `built_ratio`, `ndsm_p90`,
   `mean_height_m`, `building_volume_m3`, `pop_total`, `n_buildings`.
3. Flood indicators (`bluespot_*`, `flow_acc_p90`) are in the flood domain and the composite, so all 5 domains count;
   the standalone `flood_domain_score` is exposed and labelled **"pluvial screening proxy (not hydrodynamic)"**.
4. Weights (`config/weights.yaml`): 0.2 per domain for v1 interpretability. Collinearity is handled inside domains:
   - Heat: `lst_mean_c`, `imperv_frac`, `canopy_fraction` (⅓ each)
   - Flood: `bluespot_max_m`, `bluespot_mean_m`, `flow_acc_p90` (⅓ each)
   - Air: `no2_ugm3`, `pm25_ugm3` averaged (½ each; ρ = 0.83, so Air is not double-counted)
   - Access: `svc_hospital_m`, `pop_share_within_15min` (½ each)
   - Green: `ndvi_mean`, `green_m2_per_capita` (½ each) — NDVI moved here so it is never paired with
     imperviousness (ρ = −0.83) in one domain
5. Thresholds (`config/thresholds.yaml`) approved for v1: livability ≥ 0.75 low, ≥ 0.50 moderate, ≥ 0.25 elevated,
   else high; `unknown` if weighted completeness < 0.7. Class distribution checked in §6.
6. `risk_class` colours (`config/thresholds.yaml → colors`).
7. Publish only the scored table, after PR #18 is approved (the lake has no Delete).
8. Scaling scope: p1/p99 are computed per run (Golden Tile now, full Randstad in prod); scores are not comparable
   across scopes.

Evidence used: `report_m4.py` (§9) lists, per indicator, NaN share, completeness, p1/p50/p99, cells
cut by winsorizing, near-constant / heavy-tail flags and the pairs with |Spearman ρ| ≥ 0.7.

## 5. Method

1. **Value**: `<id>_value` = master column, cast to float32. Missing stays NaN (SCHEMA 0.3; no `fillna(0)`).
2. **Completeness**: raster indicators use `valid_pixel_frac_<id>`; other indicators 1 if present. Always 0 where
   the value (or its coverage fraction) is NaN.
3. **Scaling** (non-context indicators): Winsorize at p1/p99 of the non-NaN values, then MinMax to 0..1;
   `higher_is_worse` is flipped so that **score 1 = best livability**. A constant indicator scores NaN.
4. **Composite** (approved only): weighted mean of the scores present in the cell; NaN scores drop out and the
   remaining weights renormalize (never treated as 0).
5. **Risk class** (approved only): bins on `livability_score`; `unknown` when the score is NaN or the weighted
   completeness is below the threshold.
6. **Indicator not delivered for the run** (no value in any cell, for example `imperv_frac` in the prod run while
   the CLMS download is down; M3 writes `missing_reason_imperv_frac = upstream_clms_outage`): the indicator is left
   out of the run. The other indicators of its domain take its weight in proportion to their own, so the domain
   keeps its weight (Heat stays 0.2: `lst_mean_c` and `canopy_fraction` ~0.1 each), and the indicator is not part
   of the weighted completeness: its completeness of 0 is not counted against the 0.7 gate, which is computed on
   the indicators that exist. Cells near the gate can still change, because the remaining indicators weigh more.
   Simulated on the Golden Tile (`imperv_frac` set to NULL): `unknown` 87 → 91 (4 cells with weighted completeness
   0.71 to 0.72 and low canopy / bluespot coverage); without this rule it is 87 → 126, and Heat would weigh 0.143
   instead of 0.2. Leaving the indicator out also moves the scores themselves (|Δ livability| median 0.025, max
   0.069 in that simulation). The table still carries
   `<id>_value` = NaN, `<id>_score` = NaN and `<id>_completeness` = 0. `product.json` lists `unavailable_indicators`
   and `effective_weights`; `weights` stays the approved set. This differs from rule 4 (NaN in some cells), which
   is unchanged. The rule is detected from the values only (all NaN), not from the `missing_reason_*` string, which
   is only reported. Scores of such a run are not comparable with a run that has the indicator: when it is
   delivered, M3 and M4 publish new runs.

## 6. Golden Tile results (master run `20261128T113713728Z-0464`, model_version `cad694784ec4468b`)

Rebuilt on 6 Dec 2026 on master run `20261206T004924396Z-89a9` (same values, plus the terrain columns): published as
`final_livability_table` run `20261206T004951268Z-d3b6`, which supersedes `...-ed24`. Every number in this section is
unchanged (same class counts, same model_version).

QA PASS · 4116 cells · 56 columns · no NaN in `livability_score` or `flood_domain_score`.

| Score | min | p5 | median | p95 | max |
|---|---|---|---|---|---|
| `livability_score` | 0.25 | 0.45 | 0.62 | 0.80 | 0.94 |
| `flood_domain_score` | 0.25 | — | 0.86 | — | 1.00 |

| risk_class | cells | % | inhabited cells (`pop_total` > 0) |
|---|---|---|---|
| low | 475 | 11.5 | 120 |
| moderate | 3067 | 74.5 | 1805 |
| elevated | 487 | 11.8 | 320 |
| high | **0** | 0.0 | 0 |
| unknown | 87 | 2.1 | 0 |

**Skew (flag for M0):** the fixed quarter bins compress the tile into `moderate` (74.5 %) and leave `high` empty —
the lowest livability is 0.251, just above the 0.25 cut. A weighted mean of 12 MinMax scores clusters around the
middle by construction, so absolute quarters rarely reach the tails. Options for v2 (needs a new approval): bins on
livability quantiles of the study area, or narrower fixed bins. v1 keeps the approved bins.

- `unknown` (87 cells) = weighted completeness < 0.7; all 87 are uninhabited cells (`pop_total = 0`) whose access
  and green indicators are undefined. (Before NDVI moved to Green there were 677.)
- Correlated pairs (|ρ| ≥ 0.7) and their handling: see §4 decision 4; LST × NDVI (−0.80) and LST × imperviousness
  (0.76) remain across / inside Heat.

## 6b. Randstad prod results (master run `20261207T002132383Z-38b2`, model_version `cad694784ec4468b`)

`gold/risk/final_livability_table` run `20261207T002137946Z-6aaf`: 103,065 res 9 cells (77 res 5 tiles), QA PASS.
Built on an Azure VM from `dev` (`31a6270`) with `src/m3_fusion/run_pipeline.py`.

| risk_class | cells | share | residents (`pop_total`) |
|---|---|---|---|
| low | 3,462 | 3.4 % | 2,932 |
| moderate | 80,658 | 78.3 % | 7,095,700 |
| elevated | 9,192 | 8.9 % | 1,422,164 |
| high | 1 | 0.0 % | 0 |
| unknown | 9,752 | 9.5 % | 64 |

- **`imperv_frac` is not in this run** (rule 6 of §5): the CLMS download was down, so the indicator is NULL for every
  cell (`missing_reason_imperv_frac = upstream_clms_outage`). Heat is `lst_mean_c` and `canopy_fraction` at ~0.1 each;
  `product.json` lists `unavailable_indicators` and `effective_weights`. When M2 delivers the raster, M3 and M4
  publish new runs with `--supersede`, and scores will move.
- **`unknown` is almost entirely uninhabited land**: only 11 of the 9,752 cells have any population, 64 residents in
  total. They lack the access and green indicators (no population, no road within 1 km).
- **Scaling is on the full Randstad** (p1 / p99): `lst_mean_c` 21.0 – 35.8 °C, `no2_ugm3` 5.5 – 21.8, `pm25_ugm3`
  6.2 – 10.4, `svc_hospital_m` 1.3 – 45.7 km, `bluespot_max_m` 0 – 3.3 m. Scores are **not comparable** with the Golden
  Tile run (§6), which is scaled on the tile.
- Mean completeness: `pop_share_within_15min` 0.37 and `green_m2_per_capita` 0.61 (both undefined without residents),
  `svc_hospital_m` 0.89, the raster indicators 0.93 – 1.00.
- Context indicators with known gaps (not scored): `rain_annual_mm` is NULL in 14.1 % of the cells (12,150 of them fully
  on land; reported to M2), and `mean_height_m` has outliers (one cell at 571 m, 49 above 150 m; reported to M1).
- On the 4,116 Golden Tile cells the prod master table equals the sample table in most columns (median difference 0);
  differences are at the tile edge and in hospital distance, where the prod hospital rules are stricter.

## 7. Missing data and M3 dependencies

M4 relies only on NaN and `valid_pixel_frac_*`, never on `missing_reason_*` strings, so M3 decision **D5** (rename
`ring_outside_golden_tile` → `ring_outside_study_area`) does not affect M4. **D1** (green at the AOI edge, approved): in prod, ring
neighbours outside the AOI count as 0 population / 0 green, so edge cells get a value (completeness 1) and are flagged
by `ring_partly_outside_aoi`; in the Golden Tile they stay NaN (completeness 0). **D3** (partly-land raster cells): completeness
is taken directly from `valid_pixel_frac_*`, so whatever M3 decides flows through.

## 8. Limitations

- Golden Tile only (4116 cells); percentiles and therefore the scores are relative to this tile.
- Flood indicators are static DEM screening (no sewers, no rainfall event) — `Screening only` (M2).
- Air (1 km) and rain (9 km) are much coarser than a res 9 cell; neighbouring cells share values.
- LST is surface, not air temperature. OSM green completeness varies. CBS suppression makes `pop_total` NaN.
- Indicators are correlated (e.g. NDVI vs canopy vs imperviousness); equal weighting double-counts vegetation.

## 9. Reproduce

```bash
.venv/bin/python src/m4_risk/fetch_master.py     # needs AZURE_SAS_GOLD in .env (read only)
.venv/bin/python src/m4_risk/build_risk.py       # data/m4/out/final_livability_table + QA
.venv/bin/python src/m4_risk/report_m4.py        # decision aid: data/m4/out/indicator_diagnostics/report.md
.venv/bin/python src/m4_risk/publish_m4.py       # dry run; --upload publishes once (new run_id, never overwrites)
.venv/bin/python -m pytest tests/test_m4_*.py

# before M3 publishes a new master table: check M4 on the local build (not publishable, publish_m4.py refuses it)
.venv/bin/python src/m4_risk/fetch_master.py --local && .venv/bin/python src/m4_risk/build_risk.py
# M3 and M4 in one command: src/m3_fusion/run_pipeline.py (docs/m3_fusion.md)

# prod (after M3 publishes the Randstad master table and its run_id is set in config/m4_inputs.yaml)
RUN_MODE=prod .venv/bin/python src/m4_risk/fetch_master.py
RUN_MODE=prod .venv/bin/python src/m4_risk/build_risk.py
RUN_MODE=prod .venv/bin/python src/m4_risk/publish_m4.py --upload --confirm-prod   # only after M0's prod go
```

### Changing the approved methodology
1. Edit `config/scoring.yaml` / `weights.yaml` / `thresholds.yaml`; record the decision in `scoring.yaml → decisions`
   with `approved_by` / `approved_on` (a change without approval: set the status back to `draft`).
2. Rebuild (`model_version` changes) and publish with `--supersede` (new run_id; earlier runs stay untouched).

## 10. QA (`qa_report.json`)

rows = master rows · `h3_id` unique and equal to the master set · `_score` only for approved indicators ·
`livability_score` only when the methodology is approved · `risk_class` in the allowed set · completeness in 0..1 ·
every `_value` equals the master column with NaN preserved · one `model_version`.
