"""Unit tests for M4 scoring rules on tiny in-memory tables (no lake, no network).

The frames below are test fixtures for the rules only; they are never published.
"""
import copy
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src" / "m4_risk"))
import scoring as sc  # noqa: E402
from m4_utils import load_yaml, model_version  # noqa: E402

SCORING, WEIGHTS, THRESHOLDS = (load_yaml(f) for f in ("scoring.yaml", "weights.yaml", "thresholds.yaml"))
IDS = [i["indicator_id"] for i in SCORING["indicators"]]
RASTER = {"lst_mean_c", "imperv_frac", "ndvi_mean", "canopy_fraction", "bluespot_max_m", "bluespot_mean_m",
          "flow_acc_p90", "rain_annual_mm", "no2_ugm3", "pm25_ugm3", "ndsm_p90"}


def master(n=6):
    rng = np.random.default_rng(0)
    df = pd.DataFrame({"h3_id": [f"89196{i:04d}fff" for i in range(n)]})
    for c in IDS:
        df[c] = rng.uniform(0, 10, n).astype("float32")
    for c in RASTER:
        df[f"valid_pixel_frac_{c}"] = np.linspace(0.5, 1.0, n).astype("float32")
    df.loc[0, "lst_mean_c"] = np.nan                       # raster NaN with frac > 0 -> completeness 0
    df.loc[1, "green_m2_per_capita"] = np.nan              # non-raster NaN
    df.loc[2, "valid_pixel_frac_ndvi_mean"] = np.nan       # unknown coverage
    return df


def approved(scoring=SCORING, weights=WEIGHTS):
    s, w = copy.deepcopy(scoring), copy.deepcopy(weights)
    for i in s["indicators"]:
        i["approval_status"] = "approved"
    w["methodology_status"] = "approved"
    return s, w


# ── shipped configs ───────────────────────────────────────────────────────────────────────────────────────
def draft():
    """In-memory draft copies of the shipped (approved) configs, to test the ADR-014 gates."""
    s, w = copy.deepcopy(SCORING), copy.deepcopy(WEIGHTS)
    for i in s["indicators"]:
        i["approval_status"] = "draft"
    w["methodology_status"] = "draft"
    return s, w


def test_registry_has_all_13_fields_and_is_approved():
    inds = sc.validate(SCORING, WEIGHTS, THRESHOLDS)
    assert len(inds) == 19
    for i in inds:
        assert set(sc.REGISTRY_FIELDS) <= set(i)
        assert i["approval_status"] == "approved"
        assert "PROPOSAL" not in i["interpretation_rule"]
    assert WEIGHTS["methodology_status"] == "approved" and THRESHOLDS["status"] == "approved"
    assert SCORING["approved_by"] == "M0" and sc.composite_approved(inds, WEIGHTS)


def test_model_version_is_hash_of_scoring_yaml(tmp_path):
    (tmp_path / "scoring.yaml").write_text("a: 1\n")
    v1 = model_version(tmp_path)
    (tmp_path / "scoring.yaml").write_text("a: 2\n")
    assert len(v1) == 16 and v1 != model_version(tmp_path)


# ── draft gates (ADR-014) ─────────────────────────────────────────────────────────────────────────────────
def test_draft_has_no_scores_no_livability_all_unknown():
    m = master()
    ds, dw = draft()
    t, info = sc.build(m, ds, dw, THRESHOLDS, "mv")
    assert not [c for c in t if c.endswith("_score")]
    assert "livability_score" not in t
    assert (t["risk_class"] == "unknown").all()
    assert info["scored_indicators"] == [] and not info["composite_approved"]
    assert sc.qa(m, t, ds, dw)["status"] == "PASS"
    assert set(json.loads(t["scaling_params"][0])) == {i["indicator_id"] for i in SCORING["indicators"]
                                                       if i["polarity"] != "context"}


def test_values_keep_nan_no_fillna_zero():
    m = master()
    t, _ = sc.build(m, SCORING, WEIGHTS, THRESHOLDS, "mv")
    assert t.loc[t["h3_id"] == m.loc[0, "h3_id"], "lst_mean_c_value"].isna().all()
    assert t.loc[t["h3_id"] == m.loc[1, "h3_id"], "green_m2_per_capita_value"].isna().all()
    for c in IDS:
        assert t[f"{c}_value"].isna().sum() == m[c].isna().sum()


def test_completeness_rules():
    m = master()
    c = sc.completeness(m, "lst_mean_c")
    assert c[0] == 0 and c[5] == pytest.approx(1.0)            # NaN value -> 0; else valid_pixel_frac
    assert c[3] == pytest.approx(m.loc[3, "valid_pixel_frac_lst_mean_c"])
    assert sc.completeness(m, "ndvi_mean")[2] == 0             # unknown coverage -> 0
    g = sc.completeness(m, "green_m2_per_capita")              # no valid_pixel_frac -> presence
    assert g[1] == 0 and g[0] == 1
    assert c.dtype == np.float32


# ── scaling ───────────────────────────────────────────────────────────────────────────────────────────────
def test_winsorize_then_minmax():
    v = pd.Series(np.r_[np.arange(1, 101, dtype=float), [10_000.0, np.nan]])
    p = sc.scaling_params(v)
    assert p["n"] == 101
    assert p["winsorize"]["p99"] < 10_000 and p["minmax"]["max"] == p["winsorize"]["p99"]
    s = sc.score(v, p, "higher_is_better")
    assert s.max() == pytest.approx(1) and s.min() == pytest.approx(0) and np.isnan(s.iloc[-1])
    assert sc.score(v, p, "higher_is_worse").iloc[-2] == pytest.approx(0)   # outlier capped, worst


def test_constant_or_empty_indicator_scores_nan():
    assert sc.score(pd.Series([3.0, 3.0]), sc.scaling_params([3.0, 3.0]), "higher_is_better").isna().all()
    assert sc.scaling_params([np.nan])["n"] == 0


# ── approved path ────────────────────────────────────────
def test_approved_writes_scores_livability_and_classes():
    m = master(40)
    s, w = approved()
    t, info = sc.build(m, s, w, THRESHOLDS, "mv")
    scored = [i["indicator_id"] for i in s["indicators"] if i["polarity"] != "context"]
    assert sorted(info["scored_indicators"]) == sorted(scored)
    assert not [c for c in t if c.endswith("_score") and c[:-6] in {"pop_total", "built_ratio", "rain_annual_mm"}]
    assert t["livability_score"].between(0, 1).all()
    assert set(t["risk_class"]) <= set(sc.RISK_CLASSES)
    assert sc.qa(m, t, s, w)["status"] == "PASS"


def test_flood_domain_score_and_weights_layout():
    m = master(40)
    t, info = sc.build(m, SCORING, WEIGHTS, THRESHOLDS, "mv")
    flood = WEIGHTS["domains"]["flood"]["indicators"]
    exp = sum(t[f"{k}_score"].astype(float) * v for k, v in flood.items()) / sum(flood.values())
    assert np.allclose(t["flood_domain_score"], exp, atol=1e-6)
    assert info["column_labels"] == {"flood_domain_score": "pluvial screening proxy (not hydrodynamic)"}
    heat, green = WEIGHTS["domains"]["heat"]["indicators"], WEIGHTS["domains"]["green"]["indicators"]
    assert "ndvi_mean" in green and "imperv_frac" in heat and "ndvi_mean" not in heat
    assert set(WEIGHTS["domains"]["air"]["indicators"].values()) == {0.5}
    assert sc.qa(m, t, SCORING, WEIGHTS)["status"] == "PASS"


def test_draft_has_no_domain_score():
    ds, dw = draft()
    t, info = sc.build(master(), ds, dw, THRESHOLDS, "mv")
    assert "flood_domain_score" not in t and info["column_labels"] == {}


def test_validate_rejects_unknown_domain_score():
    w = copy.deepcopy(WEIGHTS)
    w["domain_scores"] = {"water": "x"}
    with pytest.raises(ValueError, match="domain_scores.water"):
        sc.validate(SCORING, w, THRESHOLDS)


def test_one_unapproved_weighted_indicator_blocks_composite():
    s, w = approved()
    next(i for i in s["indicators"] if i["indicator_id"] == "no2_ugm3")["approval_status"] = "draft"
    t, _ = sc.build(master(), s, w, THRESHOLDS, "mv")
    assert "livability_score" not in t and "no2_ugm3_score" not in t and "pm25_ugm3_score" in t
    assert (t["risk_class"] == "unknown").all()


def test_composite_renormalizes_over_present_indicators():
    s, w = approved()
    w["domains"] = {"a": {"weight": 0.5, "indicators": {"ndvi_mean": 1.0}},
                    "b": {"weight": 0.5, "indicators": {"lst_mean_c": 1.0}}}
    w["domain_scores"] = {"b": "test label"}
    m = master()
    t, _ = sc.build(m, s, w, THRESHOLDS, "mv")
    row0 = t[t["h3_id"] == m.loc[0, "h3_id"]].iloc[0]         # lst NaN -> livability = ndvi score alone
    assert row0["livability_score"] == pytest.approx(row0["ndvi_mean_score"])
    assert np.isnan(row0["b_domain_score"])                     # domain with no present score -> NaN, not 0


def test_classify_bins_and_completeness_gate():
    lv = pd.Series([0.9, 0.6, 0.3, 0.1, np.nan, 0.9])
    wc = pd.Series([1, 1, 1, 1, 1, 0.5])
    assert list(sc.classify(lv, wc, THRESHOLDS)) == ["low", "moderate", "elevated", "high", "unknown", "unknown"]


# ── validation ────────────────────────────────────────────────────────────────────────────────────────────
def test_validate_rejects_bad_configs():
    s = copy.deepcopy(SCORING)
    del s["indicators"][0]["limitations"]
    s["indicators"][1]["polarity"] = "up"
    w = copy.deepcopy(WEIGHTS)
    w["domains"]["air"]["indicators"] = {"no2_ugm3": 0.5, "pop_total": 0.5}   # context weighted
    with pytest.raises(ValueError) as e:
        sc.validate(s, w, THRESHOLDS, set(IDS))
    msg = str(e.value)
    assert "limitations" in msg and "polarity" in msg and "pop_total is context" in msg


def test_validate_rejects_bad_colors():
    t = copy.deepcopy(THRESHOLDS)
    t["colors"]["high"] = "red"
    with pytest.raises(ValueError, match="colors"):
        sc.validate(SCORING, WEIGHTS, t)


def test_validate_rejects_unknown_master_column():
    with pytest.raises(ValueError, match="not a master_table column"):
        sc.validate(SCORING, WEIGHTS, THRESHOLDS, set(IDS) - {"ndvi_mean"})


def test_qa_catches_fillna_zero():
    m = master()
    t, _ = sc.build(m, SCORING, WEIGHTS, THRESHOLDS, "mv")
    t["lst_mean_c_value"] = t["lst_mean_c_value"].fillna(0)
    chk = sc.qa(m, t, SCORING, WEIGHTS)
    assert chk["status"] == "FAIL" and not chk["nan_preserved"]


def test_source_has_no_fillna_zero():
    for f in (ROOT / "src" / "m4_risk").glob("*.py"):
        assert ".fillna(0" not in f.read_text(), f   # method call, not the doc rule


# ── an indicator with no value in any cell (upstream input not delivered, e.g. imperv_frac in the CLMS outage) ──
def outage(n=40, frac=1.0):
    """Every indicator present and fully covered, except imperv_frac: NULL for every cell, as M3 writes it."""
    rng = np.random.default_rng(1)
    df = pd.DataFrame({"h3_id": [f"89196{i:04d}fff" for i in range(n)]})
    for c in IDS:
        df[c] = rng.uniform(0, 10, n).astype("float32")
    for c in RASTER:
        df[f"valid_pixel_frac_{c}"] = np.float32(frac)
    df["imperv_frac"] = np.float32(np.nan)
    df["valid_pixel_frac_imperv_frac"] = np.float32(0)
    df["missing_reason_imperv_frac"] = "upstream_clms_outage"
    return df


def test_effective_weights_keep_the_domain_weight():
    assert sc.effective_weights(WEIGHTS, []) is WEIGHTS                 # nothing unavailable: approved weights as is
    used = sc.effective_weights(WEIGHTS, ["imperv_frac"])
    heat = used["domains"]["heat"]["indicators"]
    assert set(heat) == {"lst_mean_c", "canopy_fraction"} and sum(heat.values()) == pytest.approx(1.0)
    assert heat["lst_mean_c"] / heat["canopy_fraction"] == pytest.approx(0.3333 / 0.3334)
    fw, approved_fw = sc.flat_weights(used), sc.flat_weights(WEIGHTS)
    assert fw["lst_mean_c"] + fw["canopy_fraction"] == pytest.approx(0.2)      # heat still weighs 0.2
    assert sum(fw.values()) == pytest.approx(1.0) and "imperv_frac" not in fw
    assert all(fw[k] == approved_fw[k] for k in fw if k not in heat)             # other domains untouched
    assert WEIGHTS["domains"]["heat"]["indicators"]["imperv_frac"] == 0.3333     # the approved config is not edited
    # a domain with nothing left is dropped
    assert "air" not in sc.effective_weights(WEIGHTS, ["no2_ugm3", "pm25_ugm3"])["domains"]


def test_unavailable_indicator_is_left_out_of_composite_and_completeness():
    m = outage()
    t, info = sc.build(m, SCORING, WEIGHTS, THRESHOLDS, "v")
    assert info["unavailable_indicators"] == {"imperv_frac": {"upstream_clms_outage": len(m)}}
    assert t["imperv_frac_value"].isna().all() and t["imperv_frac_score"].isna().all()
    assert (t["imperv_frac_completeness"] == 0).all()                  # reported as missing, never as 0 sealing
    # the missing layer's completeness of 0 is not counted: every other indicator is complete here, so no unknown
    assert (t["risk_class"] != "unknown").all()
    # heat = lst and canopy only, each ~half of the domain's 0.2
    fw = info["effective_weights"]
    exp = sum(t[f"{k}_score"].astype("float64") * w for k, w in fw.items()) / sum(fw.values())
    assert np.allclose(t["livability_score"], exp, atol=1e-6)
    assert fw["lst_mean_c"] == pytest.approx(0.1, abs=1e-4) and fw["canopy_fraction"] == pytest.approx(0.1, abs=1e-4)
    assert sc.qa(m, t, SCORING, WEIGHTS)["status"] == "PASS"

    # the completeness gate still works on the indicators that do exist: 0.69 coverage everywhere -> unknown
    low = outage(frac=0.69)
    for c in ("svc_hospital_m", "pop_share_within_15min", "green_m2_per_capita"):      # non-raster: 1 if present
        low[c] = np.float32(np.nan)
    t2, _ = sc.build(low, SCORING, WEIGHTS, THRESHOLDS, "v")
    assert (t2["risk_class"] == "unknown").all()


def test_partial_nan_is_not_unavailable():
    m = outage()
    m["imperv_frac"] = np.float32(5.0)
    m.loc[m.index[::2], "imperv_frac"] = np.nan          # NaN in half the cells: a per-cell gap, not an outage
    m["imperv_frac"] = m["imperv_frac"] + np.arange(len(m), dtype="float32")
    assert sc.unavailable_indicators(m, WEIGHTS) == []
    t, info = sc.build(m, SCORING, WEIGHTS, THRESHOLDS, "v")
    assert "unavailable_indicators" not in info and "effective_weights" not in info
