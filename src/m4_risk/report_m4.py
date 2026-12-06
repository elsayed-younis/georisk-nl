"""Indicator diagnostics for the M4 decisions (polarity, context vs scored, weights). Local only, never published.

Per indicator: NaN count, completeness, distribution (p1/p50/p99), cells cut by winsorizing, missing_reason counts,
flags (near_constant / heavy_tail / low_coverage); plus Spearman correlation between the non-context indicators.
No score and no composite is computed here (ADR-014).

    .venv/bin/python src/m4_risk/report_m4.py      # -> data/m4[/prod]/out/indicator_diagnostics/{report.md,report.json}
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import numpy as np
import pandas as pd

import scoring as sc
from m4_utils import load_yaml, model_version, now_iso, paths, run_mode

CORR_FLAG = 0.7          # |Spearman rho| at or above this = likely double counting inside the composite
LOW_COVERAGE_PCT = 20.0  # % NaN cells
HEAVY_TAIL = 5.0         # max / p99


def diagnose(master, scoring):
    rows, inds = [], scoring["indicators"]
    for i in inds:
        iid, v = i["indicator_id"], master[i["indicator_id"]].astype("float64")
        comp = sc.completeness(master, iid)
        p = sc.scaling_params(v)
        d = {"indicator_id": iid, "unit": i["unit"], "polarity": i["polarity"], "n": p["n"],
             "nan": int(v.isna().sum()), "nan_pct": round(100 * float(v.isna().mean()), 2),
             "mean_completeness": round(float(comp.mean()), 4), "cells_completeness_lt_0_5": int((comp < 0.5).sum()),
             "distinct": int(v.nunique()), "min": None, "p1": None, "p50": None, "p99": None, "max": None,
             "cut_low": 0, "cut_high": 0, "flags": []}
        if p["n"]:
            d.update({"min": float(v.min()), "p1": p["winsorize"]["p1"], "p50": float(v.median()),
                      "p99": p["winsorize"]["p99"], "max": float(v.max()),
                      "cut_low": int((v < p["winsorize"]["p1"]).sum()),
                      "cut_high": int((v > p["winsorize"]["p99"]).sum())})
            if d["p1"] == d["p99"] or d["distinct"] <= 3:
                d["flags"].append("near_constant")
            if d["p99"] > 0 and d["max"] > HEAVY_TAIL * d["p99"]:
                d["flags"].append("heavy_tail")
        else:
            d["flags"].append("all_nan")
        if d["nan_pct"] > LOW_COVERAGE_PCT:
            d["flags"].append("low_coverage")
        mr = f"missing_reason_{iid}"
        d["missing_reasons"] = master[mr].value_counts().to_dict() if mr in master else {}
        rows.append(d)
    scored = [i["indicator_id"] for i in inds if i["polarity"] != "context"]
    rho = master[scored].astype("float64").corr(method="spearman")
    pairs = [{"a": a, "b": b, "rho": round(float(rho.loc[a, b]), 3)}
             for k, a in enumerate(scored) for b in scored[k + 1:]
             if pd.notna(rho.loc[a, b]) and abs(rho.loc[a, b]) >= CORR_FLAG]
    return rows, rho, sorted(pairs, key=lambda x: -abs(x["rho"]))


def fmt(x):
    return "—" if x is None else (f"{x:.4g}" if isinstance(x, float) else str(x))


def markdown(rows, pairs, meta):
    out = [f"# M4 indicator diagnostics ({meta['run_mode']})", "",
           f"Input: master_table run `{meta['master_run_id']}` · {meta['rows']} cells · model_version "
           f"`{meta['model_version']}` · {meta['generated_at'][:19]}Z", "",
           "Local decision aid, not a gold product (no scores or composite here).", "",
           "| indicator | unit | polarity | NaN % | mean compl. | p1 | p50 | p99 | max | cut lo/hi | flags |",
           "|---|---|---|---|---|---|---|---|---|---|---|"]
    for d in rows:
        out.append(f"| `{d['indicator_id']}` | {d['unit']} | {d['polarity']} | {d['nan_pct']} | "
                   f"{d['mean_completeness']} | {fmt(d['p1'])} | {fmt(d['p50'])} | {fmt(d['p99'])} | {fmt(d['max'])} | "
                   f"{d['cut_low']}/{d['cut_high']} | {', '.join(d['flags']) or ''} |")
    out += ["", f"## Correlated non-context indicators (|Spearman ρ| ≥ {CORR_FLAG})", ""]
    out += [f"- `{p['a']}` × `{p['b']}`: ρ = {p['rho']}" for p in pairs] or ["- none"]
    out += ["", "## Missing reasons (from master_table)", ""]
    out += [f"- `{d['indicator_id']}`: {d['missing_reasons']}" for d in rows if d["missing_reasons"]] or ["- none"]
    out += ["", "Flags: `near_constant` (p1 = p99 or ≤ 3 distinct values: cannot rank cells), `heavy_tail` "
            f"(max > {HEAVY_TAIL}× p99), `low_coverage` (> {LOW_COVERAGE_PCT} % NaN), `all_nan`.", ""]
    return "\n".join(out)


def main():
    mode = run_mode()
    in_dir, out_dir, _ = paths(mode)
    src = in_dir / "master_table"
    master = pd.read_parquet(src / "master_table.parquet")
    scoring = load_yaml("scoring.yaml")
    sc.validate(scoring, load_yaml("weights.yaml"), load_yaml("thresholds.yaml"), set(master.columns))
    rows, rho, pairs = diagnose(master, scoring)
    meta = {"run_mode": mode, "rows": len(master), "model_version": model_version(), "generated_at": now_iso(),
            "master_run_id": json.loads((src / "_source.json").read_text(encoding="utf-8"))["run_id"]}
    dest = out_dir / "indicator_diagnostics"
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "report.json").write_text(json.dumps(
        {**meta, "indicators": rows, "correlated_pairs": pairs,
         "spearman": rho.round(3).replace({np.nan: None}).to_dict()}, indent=2, default=str), encoding="utf-8")
    (dest / "report.md").write_text(markdown(rows, pairs, meta), encoding="utf-8")
    # the report has non-ASCII signs (ρ, ≥, ×) that a cp1252 console (Windows) cannot print
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    print((dest / "report.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    main()
