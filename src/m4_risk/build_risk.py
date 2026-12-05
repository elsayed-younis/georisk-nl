"""M4: gold/risk/final_livability_table (SCHEMA §4.1) from gold/master/master_table.

Reads only data/m4[/prod]/in/master_table/ (fetch_master.py) and config/{scoring,weights,thresholds}.yaml.
Writes data/m4[/prod]/out/final_livability_table/{final_livability_table.parquet, product.json, qa_report.json}.

    .venv/bin/python src/m4_risk/build_risk.py                  # sample (Golden Tile)
    RUN_MODE=prod .venv/bin/python src/m4_risk/build_risk.py    # full Randstad (after fetch_master in prod)
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import pandas as pd

import scoring as sc
from m4_utils import (OWNER, PROCESSING_VERSION, PRODUCT, VERSION, load_yaml, model_version, now_iso, paths,
                      run_mode, write_release)

NAME = "final_livability_table"


def main():
    mode = run_mode()
    in_dir, out_dir, _ = paths(mode)
    src_dir = in_dir / "master_table"
    master = pd.read_parquet(src_dir / "master_table.parquet")
    master_meta = json.loads((src_dir / "product.json").read_text(encoding="utf-8"))
    source = json.loads((src_dir / "_source.json").read_text(encoding="utf-8"))
    if source.get("run_mode", mode) != mode:
        raise SystemExit(f"input was fetched in {source['run_mode']} mode, RUN_MODE={mode}: refetch")

    scoring, weights, thresholds = (load_yaml(f) for f in ("scoring.yaml", "weights.yaml", "thresholds.yaml"))
    mv = model_version()
    table, info = sc.build(master, scoring, weights, thresholds, mv)
    checks = sc.qa(master, table, scoring, weights)
    if checks["status"] != "PASS":
        raise SystemExit(f"QA FAIL: {json.dumps(checks, indent=1)}")

    out = out_dir / NAME
    out.mkdir(parents=True, exist_ok=True)
    f = out / f"{NAME}.parquet"
    table.to_parquet(f, index=False)

    inds = {i["indicator_id"]: i for i in scoring["indicators"]}
    status = {i: inds[i]["approval_status"] for i in inds}
    notes = [
        ("Golden Tile sample" if mode == "sample" else "Randstad prod") + f" ({len(table)} res 9 cells), "
        "one row per master_table cell",
        (f"APPROVED methodology (by {scoring.get('approved_by')} on {scoring.get('approved_on')}): "
         if info["composite_approved"] else "DRAFT methodology: ")
        + f"registry {scoring.get('registry_status')}, weights {weights.get('methodology_status')}, "
        f"thresholds {thresholds.get('status')}; polarity and interpretation_rule are analyst-owned (ADR-013)",
        "<id>_score (0..1, 1 = best) only for approved non-context indicators; livability_score = weighted mean of "
        "the scores present in the cell (weights renormalized over present scores, NaN never 0); risk_class from "
        "config/thresholds.yaml, unknown if livability is NaN or weighted completeness < min (ADR-014)"
        if info["composite_approved"] else
        "no <id>_score column while approval_status != approved; no livability_score column until the methodology "
        "is approved (ADR-014); risk_class = unknown for every cell until then",
        "<id>_value = master_table column as float32, NaN preserved (no fillna(0))",
        "<id>_completeness = valid_pixel_frac_<id> for raster indicators, else 1 if present; 0 where the value is NaN",
        "scaling_params = Winsorize (p1, p99) + MinMax (min, max) per non-context indicator, computed on "
        + ("the Golden Tile (not comparable with prod)" if mode == "sample" else "the full Randstad"),
        "model_version = sha256(config/scoring.yaml)[:16]",
        *[f"{c}: {label}" for c, label in info["column_labels"].items()],
    ]
    extra = {}
    if info.get("unavailable_indicators"):
        gone = info["unavailable_indicators"]
        notes.append(
            "not available in this run (no value in any cell): "
            + "; ".join(f"{i} ({', '.join(r) or 'all NaN'})" for i, r in gone.items())
            + ". Left out of the composite: the other indicators of the same domain take its weight (the domain "
            "keeps its weight), and it does not count in the weighted completeness. <id>_value and <id>_score are "
            "NaN and <id>_completeness is 0 for these; see effective_weights")
        extra = {"unavailable_indicators": gone, "effective_weights": info["effective_weights"]}
    write_release(out, f, {
        "dataset_id": f"gold/{PRODUCT}", "owner_module": OWNER,
        "source_id": "gold/master/master_table (see source_run_ids)",
        "crs": "n/a (H3 index; geometry in gold/master/h3_cells, EPSG:28992)",
        "temporal_reference": master_meta.get("temporal_reference"),
        "retrieval_date": now_iso()[:10], "version": VERSION, "processing_version": PROCESSING_VERSION,
        "license": master_meta.get("license"),
        "model_version": mv, "registry_version": scoring.get("registry_version"),
        "methodology_status": weights.get("methodology_status"), "approval_status": status,
        "indicator_units": {i: inds[i]["unit"] for i in inds},
        "polarity": {i: inds[i]["polarity"] for i in inds},
        "weights": sc.flat_weights(weights), "domains": {d: list(v["indicators"]) for d, v in weights["domains"].items()},
        "thresholds": thresholds["livability_min"], "column_labels": info["column_labels"],
        "risk_class_colors": thresholds["colors"], "visualization_rule": {i: inds[i]["visualization_rule"] for i in inds},
        "source_run_ids": {"master_table": source["run_id"]},
        "upstream_source_run_ids": master_meta.get("source_run_ids"), **extra,
        "notes": notes,
    }, {"dataset_id": f"gold/{PRODUCT}", "generated_at": now_iso(), "run_mode": mode, "checks": checks,
        "stats": {
            "rows": len(table), "columns": len(table.columns),
            "risk_class_counts": table["risk_class"].value_counts().to_dict(),
            "nulls_per_value": {i: int(table[f"{i}_value"].isna().sum()) for i in inds},
            "mean_completeness": {i: round(float(table[f"{i}_completeness"].mean()), 4) for i in inds},
            "scored_indicators": info["scored_indicators"], "composite_approved": info["composite_approved"],
            "scaling_params": info["scaling_params"], **extra,
        }})
    print(json.dumps({"checks": checks, "rows": len(table), "columns": list(table.columns)}, indent=1))


if __name__ == "__main__":
    main()
