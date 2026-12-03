# M4 — Model Card: GeoRisk-NL livability & risk indicators

Owner: M4 · Contract: `docs/SCHEMA.md` §4 (v1.1) · Code: `src/m4_risk/` · Stage: Golden Tile sample (prod-ready code) · **Status: DRAFT**

> **Nothing in this model is approved.** Polarity and interpretation rules are M4 *proposals* awaiting the analyst
> (M4) + M0 decision (ADR-013). Until the methodology is approved (ADR-014), the published table carries raw values
> and completeness only: **no `<id>_score`, no `livability_score`, every `risk_class` = `unknown`.**

## 1. Purpose and intended use

Screening-level comparison of H3 res 9 cells (~0.1 km²) in the Randstad on heat, pluvial flooding, air quality,
hospital access and public green. Intended for exploration and prioritisation dashboards (M5), not for decisions
about individual properties, insurance, or emergency planning.

## 2. Input

`config/m4_inputs.yaml` pins one gold master_table run per `RUN_MODE`; `fetch_master.py` checks every file by
SHA-256 against the run manifest.

| RUN_MODE | Input | Output | Status |
|---|---|---|---|
| `sample` | `gold/samples/master/master_table`, run `20261128T113713728Z-0464` (4116 cells) | `gold/samples/risk/final_livability_table` | ready to run (needs `AZURE_SAS_GOLD`) |
| `prod` | `gold/master/master_table` (full Randstad) | `gold/risk/final_livability_table` | waits for M3 prod (`run_id: null`); upload needs `--confirm-prod` |

`RUN_MODE` comes from the shell, then `.env`, default `sample`. Sample and prod use separate local folders
(`data/m4/` vs `data/m4/prod/`) and separate upload logs, and every script refuses a build made in the other mode.

## 3. Output — `gold/risk/final_livability_table` (SCHEMA 4.1)

| Column | Now (draft) | Once approved |
|---|---|---|
| `h3_id` | ✓ | ✓ |
| `<id>_value` | ✓ master column as float32, NaN kept | ✓ |
| `<id>_completeness` | ✓ 0..1 | ✓ |
| `<id>_score` | **absent** | only for indicators with `approval_status: approved` and polarity ≠ `context` |
| `livability_score` | **absent** | only when `weights.yaml` `methodology_status: approved` and every weighted indicator is approved |
| `risk_class` | `unknown` everywhere | `low`/`moderate`/`elevated`/`high`/`unknown` from `thresholds.yaml` |
| `scaling_params` | ✓ JSON (p1, p99, min, max, n) per non-context indicator | ✓ |
| `model_version` | ✓ `sha256(config/scoring.yaml)[:16]` | ✓ |

`product.json` also carries, for M5: `indicator_units`, `polarity_proposed`, `visualization_rule` per indicator and
`risk_class_colors` (PROPOSAL, `config/thresholds.yaml`: sequential OrRd — low `#fef0d9`, moderate `#fdcc8a`,
elevated `#fc8d59`, high `#d7301f`, unknown `#bdbdbd` drawn hatched so missing never reads as low risk).

## 4. Indicators (`config/scoring.yaml`) — polarity and interpretation are PROPOSALS

| indicator_id | Domain | Polarity (proposed) | Interpretation (proposed) |
|---|---|---|---|
| `lst_mean_c` | heat | higher_is_worse | hotter summer surface = more heat stress (surface, not air) |
| `imperv_frac` | heat | higher_is_worse | more sealed surface = more heat retention + runoff |
| `ndvi_mean` | heat | higher_is_better | more vegetation = more cooling |
| `canopy_fraction` | heat | higher_is_better | more tree canopy = more shade |
| `green_m2_per_capita` | green | higher_is_better | more public green per resident |
| `bluespot_max_m` | flood | higher_is_worse | deeper depression = more ponding (screening only) |
| `bluespot_mean_m` | flood | higher_is_worse | deeper mean ponding (screening only) |
| `flow_acc_p90` | flood | higher_is_worse | more flow concentration (screening only) |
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

### Open decisions (M4 + M0)
1. Accept the polarity / interpretation table above (ADR-013).
2. `rain_annual_mm` and `built_ratio`: context or scored?
3. Keep the screening-only flood indicators (`bluespot_*`, `flow_acc_p90`) in the composite, or show them separately?
4. Weights (`config/weights.yaml`): proposal = equal across 5 domains, equal within each domain.
5. Thresholds (`config/thresholds.yaml`): proposal = livability ≥ 0.75 low, ≥ 0.50 moderate, ≥ 0.25 elevated,
   else high; `unknown` if weighted completeness < 0.7.
6. Scaling scope: p1/p99 are computed on the Golden Tile now; prod must recompute on the full Randstad (scores are
   not comparable across scopes).
7. `risk_class` colours (`config/thresholds.yaml → colors`).

Evidence for these decisions: `report_m4.py` (§8) lists, per indicator, NaN share, completeness, p1/p50/p99, cells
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

## 6. Missing data and M3 dependencies

M4 relies only on NaN and `valid_pixel_frac_*`, never on `missing_reason_*` strings, so M3 decision **D5** (rename
`ring_outside_golden_tile` → `ring_outside_study_area`) does not affect M4. **D1** (green at the AOI edge): edge
cells get `green_m2_per_capita_completeness = 0` until M3 decides. **D3** (partly-land raster cells): completeness
is taken directly from `valid_pixel_frac_*`, so whatever M3 decides flows through.

## 7. Limitations

- Golden Tile only (4116 cells); percentiles and therefore any future scores are relative to this tile.
- Flood indicators are static DEM screening (no sewers, no rainfall event) — `Screening only` (M2).
- Air (1 km) and rain (9 km) are much coarser than a res 9 cell; neighbouring cells share values.
- LST is surface, not air temperature. OSM green completeness varies. CBS suppression makes `pop_total` NaN.
- Indicators are correlated (e.g. NDVI vs canopy vs imperviousness); equal weighting double-counts vegetation.

## 8. Reproduce

```bash
.venv/bin/python src/m4_risk/fetch_master.py     # needs AZURE_SAS_GOLD in .env (read only)
.venv/bin/python src/m4_risk/build_risk.py       # data/m4/out/final_livability_table + QA
.venv/bin/python src/m4_risk/report_m4.py        # decision aid: data/m4/out/indicator_diagnostics/report.md
.venv/bin/python src/m4_risk/publish_m4.py       # dry run; --upload publishes once (new run_id, never overwrites)
.venv/bin/python -m pytest tests/test_m4_*.py

# prod (after M3 publishes the Randstad master table and its run_id is set in config/m4_inputs.yaml)
RUN_MODE=prod .venv/bin/python src/m4_risk/fetch_master.py
RUN_MODE=prod .venv/bin/python src/m4_risk/build_risk.py
RUN_MODE=prod .venv/bin/python src/m4_risk/publish_m4.py --upload --confirm-prod   # only after M0's prod go
```

### Approving the methodology (after the M4 + M0 decision)
1. Edit `config/scoring.yaml`: final `polarity` / `interpretation_rule` (drop the `PROPOSAL` prefix), then
   `approval_status: approved` per accepted indicator; update `proposals_pending`.
2. `config/weights.yaml` → `methodology_status: approved`; `config/thresholds.yaml` → `status: approved`.
3. Rebuild: `_score` columns, `livability_score` and real `risk_class` appear; `model_version` changes.
4. Publish with `--supersede` (new run_id; the draft run stays in the lake untouched).

## 9. QA (`qa_report.json`)

rows = master rows · `h3_id` unique and equal to the master set · `_score` only for approved indicators ·
`livability_score` only when the methodology is approved · `risk_class` in the allowed set · completeness in 0..1 ·
every `_value` equals the master column with NaN preserved · one `model_version`.
