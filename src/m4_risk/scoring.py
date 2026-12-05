"""M4 scoring rules (SCHEMA §4): pure functions on a master table DataFrame, no I/O.

Gates (ADR-013 / ADR-014):
  * <id>_score is written only for indicators with approval_status = approved and polarity != context.
  * livability_score is written only when weights.yaml methodology_status = approved AND every weighted
    indicator is approved. Otherwise the column does not exist and every risk_class is `unknown`.
  * Missing stays missing: no fillna(0). NaN values drop out of percentiles and of the composite.
"""
import json
import re

import numpy as np
import pandas as pd

REGISTRY_FIELDS = ("indicator_id", "name", "unit", "source_ids", "calculation_method", "transformation",
                   "interpretation_rule", "polarity", "visualization_rule", "missing_data_policy", "limitations",
                   "approval_status", "version")
POLARITIES = {"higher_is_better", "higher_is_worse", "context"}
STATUSES = {"draft", "under_review", "approved", "rejected"}
RISK_CLASSES = ("low", "moderate", "elevated", "high", "unknown")
WINSOR = (1.0, 99.0)          # percentiles (SCHEMA 4.1)
WEIGHT_TOL = 1e-3


# ── config validation ─────────────────────────────────────────────────────────────────────────────────────
def validate(scoring, weights, thresholds, master_columns=None):
    """Raise ValueError listing every problem; return the indicator list."""
    errs = []
    inds = scoring.get("indicators") or []
    ids = [i.get("indicator_id") for i in inds]
    if len(set(ids)) != len(ids):
        errs.append(f"duplicate indicator_id in {ids}")
    for i in inds:
        iid = i.get("indicator_id")
        miss = [f for f in REGISTRY_FIELDS if f not in i or i[f] in (None, "", [])]
        if miss:
            errs.append(f"{iid}: missing registry fields {miss}")
        if i.get("polarity") not in POLARITIES:
            errs.append(f"{iid}: polarity {i.get('polarity')!r} not in {sorted(POLARITIES)}")
        if i.get("approval_status") not in STATUSES:
            errs.append(f"{iid}: approval_status {i.get('approval_status')!r} not in {sorted(STATUSES)}")
        if master_columns is not None and iid not in master_columns:
            errs.append(f"{iid}: not a master_table column")
    by_id = {i.get("indicator_id"): i for i in inds}
    doms = weights.get("domains") or {}
    if doms and abs(sum(d["weight"] for d in doms.values()) - 1) > WEIGHT_TOL:
        errs.append("domain weights do not sum to 1")
    for dname, d in doms.items():
        if abs(sum(d["indicators"].values()) - 1) > WEIGHT_TOL:
            errs.append(f"weights.{dname}: indicator weights do not sum to 1")
        for iid in d["indicators"]:
            if iid not in by_id:
                errs.append(f"weights.{dname}: unknown indicator {iid}")
            elif by_id[iid]["polarity"] == "context":
                errs.append(f"weights.{dname}: {iid} is context and cannot be weighted")
    for dname, label in (weights.get("domain_scores") or {}).items():
        if dname not in doms or not str(label or "").strip():
            errs.append(f"weights.domain_scores.{dname}: unknown domain or empty label")
    flat = [iid for d in doms.values() for iid in d["indicators"]]
    if len(set(flat)) != len(flat):
        errs.append("an indicator is weighted in more than one domain")
    t = thresholds.get("livability_min") or {}
    if not (1 >= t.get("low", -1) >= t.get("moderate", -1) >= t.get("elevated", -1) >= 0):
        errs.append("thresholds.livability_min must satisfy 1 >= low >= moderate >= elevated >= 0")
    if tuple(thresholds.get("classes", ())) != RISK_CLASSES:
        errs.append(f"thresholds.classes must be {list(RISK_CLASSES)}")
    colors = thresholds.get("colors") or {}
    if set(colors) != set(RISK_CLASSES) or not all(re.fullmatch(r"#[0-9a-fA-F]{6}", str(c)) for c in colors.values()):
        errs.append(f"thresholds.colors needs one #rrggbb per class {list(RISK_CLASSES)}")
    if errs:
        raise ValueError("invalid M4 config:\n  " + "\n  ".join(errs))
    return inds


def flat_weights(weights):
    """indicator_id -> effective weight (domain weight x indicator weight)."""
    return {iid: d["weight"] * w for d in weights["domains"].values() for iid, w in d["indicators"].items()}


def is_scored(ind):
    return ind["approval_status"] == "approved" and ind["polarity"] != "context"


def composite_approved(inds, weights):
    by_id = {i["indicator_id"]: i for i in inds}
    return weights.get("methodology_status") == "approved" and all(
        is_scored(by_id[iid]) for iid in flat_weights(weights))


def unavailable_indicators(master, weights):
    """Weighted indicators with no value in any cell of this run: the upstream input was not delivered (for example
    M3's missing_reason upstream_clms_outage). Not the same as NaN in some cells, which stays a per-cell matter."""
    return sorted(iid for iid in flat_weights(weights) if master[iid].isna().all())


def effective_weights(weights, unavailable):
    """`weights` for a run where the indicators in `unavailable` do not exist: they are removed and the remaining
    indicator weights of their domain are rescaled to the domain's original total, so the domain keeps its weight
    in the composite and the missing layer's completeness of 0 is not counted in the gate. A domain with no
    indicator left is dropped. With nothing unavailable the approved weights are returned unchanged."""
    if not unavailable:
        return weights
    domains = {}
    for name, d in weights["domains"].items():
        keep = {iid: w for iid, w in d["indicators"].items() if iid not in unavailable}
        if not keep:
            continue
        k = sum(d["indicators"].values()) / sum(keep.values())
        domains[name] = {**d, "indicators": {iid: w * k for iid, w in keep.items()}}
    return {**weights, "domains": domains}


def weighted_mean(scores, w):
    """Weighted mean of the scores present per cell; NaN scores drop out and the weights renormalize (never 0)."""
    S = pd.DataFrame({k: scores[k] for k in w}).astype("float64")
    W = pd.DataFrame({k: np.where(S[k].notna(), v, 0.0) for k, v in w.items()}, index=S.index)
    wsum = W.sum(axis=1)
    return ((S * W).sum(axis=1, min_count=1) / wsum).where(wsum > 0).astype("float32")


def domain_columns(weights):
    """<domain>_domain_score column -> label, for the domains listed in weights.yaml domain_scores."""
    return {f"{d}_domain_score": label for d, label in (weights.get("domain_scores") or {}).items()}


# ── per-indicator rules ───────────────────────────────────────────────────────────────────────────────────
def completeness(master, iid):
    """0..1. Raster columns: valid_pixel_frac_<id>; others: 1 if present. Always 0 where the value is NaN."""
    present = master[iid].notna()
    frac = f"valid_pixel_frac_{iid}"
    c = master[frac].astype("float64").clip(0, 1) if frac in master else pd.Series(1.0, index=master.index)
    # completeness is a coverage share, not the indicator: 0 = nothing known (NaN value, or NaN frac)
    return pd.Series(np.where(present & c.notna(), c, 0.0), index=master.index, dtype="float32")


def scaling_params(values):
    """Winsorize bounds (p1, p99) and MinMax (min, max) of the winsorized values, NaN excluded."""
    v = pd.Series(values, dtype="float64").dropna()
    if v.empty:
        return {"winsorize": {"p1": None, "p99": None}, "minmax": {"min": None, "max": None}, "n": 0}
    p1, p99 = np.percentile(v, WINSOR)
    w = v.clip(p1, p99)
    return {"winsorize": {"p1": float(p1), "p99": float(p99)},
            "minmax": {"min": float(w.min()), "max": float(w.max())}, "n": int(len(v))}


def score(values, params, polarity):
    """0..1 with 1 = best livability. NaN stays NaN; a constant indicator (max == min) scores NaN."""
    v = pd.Series(values, dtype="float64")
    lo, hi = params["minmax"]["min"], params["minmax"]["max"]
    if lo is None or hi is None or hi <= lo:
        return pd.Series(np.nan, index=v.index, dtype="float32")
    s = (v.clip(params["winsorize"]["p1"], params["winsorize"]["p99"]) - lo) / (hi - lo)
    if polarity == "higher_is_worse":
        s = 1 - s
    return s.astype("float32")


def classify(livability, weighted_completeness, thresholds):
    t = thresholds["livability_min"]
    out = pd.Series("unknown", index=livability.index, dtype="string")
    ok = livability.notna() & (weighted_completeness >= thresholds["min_weighted_completeness"])
    out[ok & (livability < t["elevated"])] = "high"
    out[ok & (livability >= t["elevated"])] = "elevated"
    out[ok & (livability >= t["moderate"])] = "moderate"
    out[ok & (livability >= t["low"])] = "low"
    return out


# ── table ─────────────────────────────────────────────────────────────────────────────────────────────────
def build(master, scoring, weights, thresholds, model_version):
    """gold/risk/final_livability_table (SCHEMA 4.1) + info for product.json / qa_report.json."""
    inds = validate(scoring, weights, thresholds, set(master.columns))
    out = pd.DataFrame({"h3_id": master["h3_id"].astype("string")})
    params, scores, comp = {}, {}, {}
    for ind in inds:
        iid = ind["indicator_id"]
        out[f"{iid}_value"] = master[iid].astype("float32")        # raw value, NaN preserved
        if ind["polarity"] != "context":
            params[iid] = scaling_params(master[iid])
        if is_scored(ind):
            scores[iid] = out[f"{iid}_score"] = score(master[iid], params[iid], ind["polarity"])
        comp[iid] = out[f"{iid}_completeness"] = completeness(master, iid)

    composite = composite_approved(inds, weights)
    unavailable = unavailable_indicators(master, weights) if composite else []
    if composite:
        used = effective_weights(weights, unavailable)
        fw = flat_weights(used)
        if not fw:
            raise ValueError("no weighted indicator has a value in any cell: nothing to score")
        for d in weights.get("domain_scores") or {}:
            dom = used["domains"].get(d, weights["domains"][d])      # a dropped domain scores NaN in every cell
            out[f"{d}_domain_score"] = weighted_mean(scores, dom["indicators"])
        out["livability_score"] = weighted_mean(scores, fw)
        C = pd.DataFrame({k: comp[k] for k in fw}).astype("float64")
        wcomp = (C * pd.Series(fw)).sum(axis=1) / sum(fw.values())
        out["risk_class"] = classify(out["livability_score"], wcomp, thresholds)
    else:
        out["risk_class"] = pd.Series("unknown", index=out.index, dtype="string")
    out["scaling_params"] = json.dumps(params, sort_keys=True)
    out["model_version"] = model_version
    info = {"composite_approved": composite, "scored_indicators": sorted(scores), "scaling_params": params,
            "indicators": [i["indicator_id"] for i in inds],
            "column_labels": domain_columns(weights) if composite else {}}
    if unavailable:
        info["unavailable_indicators"] = {
            iid: (master[f"missing_reason_{iid}"].value_counts().to_dict() if f"missing_reason_{iid}" in master
                  else {}) for iid in unavailable}
        info["effective_weights"] = {k: round(v, 6) for k, v in fw.items()}
    return out.sort_values("h3_id").reset_index(drop=True), info


def qa(master, table, scoring, weights):
    """Contract checks; returns dict with status PASS/FAIL."""
    inds = {i["indicator_id"]: i for i in scoring["indicators"]}
    m = master.set_index("h3_id").reindex(table["h3_id"])
    dom_cols = [c for c in table if c.endswith("_domain_score")]
    score_cols = [c for c in table if c.endswith("_score") and c != "livability_score" and c not in dom_cols]
    approved = composite_approved(list(inds.values()), weights)
    comp_cols = [c for c in table if c.endswith("_completeness")]
    chk = {
        "rows_equal_master": len(table) == len(master),
        "h3_id_unique": bool(table["h3_id"].is_unique),
        "h3_ids_match_master": set(table["h3_id"]) == set(master["h3_id"]),
        "score_only_if_approved": all(is_scored(inds[c[:-6]]) for c in score_cols),
        "livability_only_if_approved": ("livability_score" in table) == approved,
        "domain_scores_only_if_approved": set(dom_cols) == (set(domain_columns(weights)) if approved else set()),
        "scores_in_0_1": bool(all(table[c].dropna().between(0, 1).all()
                                  for c in score_cols + dom_cols + ["livability_score"] if c in table)),
        "risk_class_domain": bool(table["risk_class"].isin(RISK_CLASSES).all()),
        "completeness_in_0_1": bool(all(table[c].between(0, 1).all() for c in comp_cols)),
        # no fillna(0): every NaN in master is NaN in _value, and nothing else changes
        "values_match_master": all(
            np.allclose(table[f"{i}_value"].to_numpy("float64"), m[i].to_numpy("float64"), equal_nan=True,
                        rtol=1e-6) for i in inds),
        "nan_preserved": all(int(table[f"{i}_value"].isna().sum()) == int(master[i].isna().sum()) for i in inds),
        "single_model_version": table["model_version"].nunique() == 1,
    }
    chk["status"] = "PASS" if all(chk.values()) else "FAIL"
    return chk
