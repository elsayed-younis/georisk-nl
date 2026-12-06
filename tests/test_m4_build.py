"""build_risk.main() end to end on a tiny in-memory master table written to tmp_path (no lake)."""
import json
import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "m4_risk"))
import build_risk  # noqa: E402
import publish_m4  # noqa: E402
from test_m4_scoring import master  # noqa: E402


def test_build_writes_release_that_publish_accepts(tmp_path, monkeypatch):
    src = tmp_path / "in" / "master_table"
    src.mkdir(parents=True)
    m = master(12)
    m.to_parquet(src / "master_table.parquet", index=False)
    (src / "product.json").write_text(json.dumps({"source_run_ids": {"ndvi": "r"}, "license": "CC BY 4.0"}))
    (src / "_source.json").write_text(json.dumps({"run_id": "20261128T113713728Z-0464"}))
    monkeypatch.setattr(build_risk, "paths", lambda mode: (tmp_path / "in", tmp_path / "out", tmp_path / "work"))
    monkeypatch.setenv("RUN_MODE", "sample")
    build_risk.main()

    out = tmp_path / "out" / build_risk.NAME
    t = pd.read_parquet(out / f"{build_risk.NAME}.parquet")
    prod = json.loads((out / "product.json").read_text())
    qa = json.loads((out / "qa_report.json").read_text())
    assert len(t) == 12 and qa["checks"]["status"] == "PASS"
    assert "livability_score" in t and "lst_mean_c_score" in t and "pop_total_score" not in t
    assert sum(qa["stats"]["risk_class_counts"].values()) == 12
    assert prod["source_run_ids"] == {"master_table": "20261128T113713728Z-0464"}
    assert set(prod["approval_status"].values()) == {"approved"} and prod["methodology_status"] == "approved"
    assert set(prod["risk_class_colors"]) == set(build_risk.sc.RISK_CLASSES) and qa["run_mode"] == "sample"
    files, prev, skip = publish_m4.plan(out, [], supersede=False)
    assert skip is None and prev is None


def test_build_refuses_input_fetched_in_other_mode(tmp_path, monkeypatch):
    src = tmp_path / "in" / "master_table"
    src.mkdir(parents=True)
    master(3).to_parquet(src / "master_table.parquet", index=False)
    (src / "product.json").write_text("{}")
    (src / "_source.json").write_text(json.dumps({"run_id": "r", "run_mode": "sample"}))
    monkeypatch.setattr(build_risk, "paths", lambda mode: (tmp_path / "in", tmp_path / "out", tmp_path / "work"))
    monkeypatch.setenv("RUN_MODE", "prod")
    with pytest.raises(SystemExit, match="refetch"):
        build_risk.main()


def test_report_flags_and_correlation(tmp_path, monkeypatch):
    import report_m4

    src = tmp_path / "in" / "master_table"
    src.mkdir(parents=True)
    m = master(50)
    m["rain_annual_mm"] = 800.0                                  # constant at 9 km
    m["bluespot_mean_m"] = m["bluespot_max_m"] * 0.5             # perfectly rank-correlated
    m["missing_reason_lst_mean_c"] = pd.Series([None] * 50, dtype="string")
    m.loc[0, "missing_reason_lst_mean_c"] = "no_valid_pixels"
    m.to_parquet(src / "master_table.parquet", index=False)
    (src / "_source.json").write_text(json.dumps({"run_id": "r1", "run_mode": "sample"}))
    monkeypatch.setattr(report_m4, "paths", lambda mode: (tmp_path / "in", tmp_path / "out", tmp_path / "work"))
    monkeypatch.setenv("RUN_MODE", "sample")
    report_m4.main()
    rep = json.loads((tmp_path / "out" / "indicator_diagnostics" / "report.json").read_text())
    by = {d["indicator_id"]: d for d in rep["indicators"]}
    assert "near_constant" in by["rain_annual_mm"]["flags"]
    assert by["lst_mean_c"]["missing_reasons"] == {"no_valid_pixels": 1}
    assert {"a": "bluespot_max_m", "b": "bluespot_mean_m", "rho": 1.0} in rep["correlated_pairs"]
    md = (tmp_path / "out" / "indicator_diagnostics" / "report.md").read_text()
    assert "_score" not in md and "livability_score" not in md


def test_prod_build_end_to_end_with_m3_d1_flag(tmp_path, monkeypatch):
    """RUN_MODE=prod: prod notes and run_mode, and a master table from M3 PR #19 (extra bool column
    ring_partly_outside_aoi, renamed missing reason) is accepted; publish_m4 plans it for prod only."""
    src = tmp_path / "in" / "master_table"
    src.mkdir(parents=True)
    m = master(40)
    m["ring_partly_outside_aoi"] = [i % 5 == 0 for i in range(40)]
    m["missing_reason_green_m2_per_capita"] = pd.Series([None] * 40, dtype="string")
    m.to_parquet(src / "master_table.parquet", index=False)
    (src / "product.json").write_text(json.dumps({"license": "CC BY 4.0"}))
    (src / "_source.json").write_text(json.dumps({"run_id": "prod-run", "run_mode": "prod"}))
    monkeypatch.setattr(build_risk, "paths", lambda mode: (tmp_path / "in", tmp_path / "out", tmp_path / "work"))
    monkeypatch.setenv("RUN_MODE", "prod")
    build_risk.main()

    out = tmp_path / "out" / build_risk.NAME
    t = pd.read_parquet(out / f"{build_risk.NAME}.parquet")
    prod = json.loads((out / "product.json").read_text())
    qa = json.loads((out / "qa_report.json").read_text())
    assert len(t) == 40 and qa["checks"]["status"] == "PASS" and qa["run_mode"] == "prod"
    assert prod["notes"][0].startswith("Randstad prod (40 res 9 cells)")
    assert any("computed on the full Randstad" in n for n in prod["notes"])
    assert prod["source_run_ids"] == {"master_table": "prod-run"}
    assert "ring_partly_outside_aoi" not in t                 # M4 carries only registry indicators
    files, prev, skip = publish_m4.plan(out, [], supersede=False, mode="prod")
    assert skip is None and prev is None
    with pytest.raises(SystemExit, match="rebuild in this mode"):
        publish_m4.plan(out, [], supersede=False, mode="sample")


def test_prod_build_with_an_undelivered_indicator(tmp_path, monkeypatch):
    """imperv_frac NULL for every cell (M3 missing_reason upstream_clms_outage): the release says so, heat keeps its
    weight on lst and canopy, and its completeness of 0 is not counted against the gate (fixture: all else complete)."""
    from test_m4_scoring import outage
    src = tmp_path / "in" / "master_table"
    src.mkdir(parents=True)
    outage(40).to_parquet(src / "master_table.parquet", index=False)
    (src / "product.json").write_text(json.dumps({"license": "CC BY 4.0"}))
    (src / "_source.json").write_text(json.dumps({"run_id": "prod-run", "run_mode": "prod"}))
    monkeypatch.setattr(build_risk, "paths", lambda mode: (tmp_path / "in", tmp_path / "out", tmp_path / "work"))
    monkeypatch.setenv("RUN_MODE", "prod")
    build_risk.main()

    out = tmp_path / "out" / build_risk.NAME
    t = pd.read_parquet(out / f"{build_risk.NAME}.parquet")
    prod = json.loads((out / "product.json").read_text())
    qa = json.loads((out / "qa_report.json").read_text())
    assert qa["checks"]["status"] == "PASS" and "unknown" not in qa["stats"]["risk_class_counts"]
    assert t["imperv_frac_value"].isna().all() and (t["imperv_frac_completeness"] == 0).all()
    assert prod["unavailable_indicators"] == {"imperv_frac": {"upstream_clms_outage": 40}}
    assert qa["stats"]["unavailable_indicators"] == prod["unavailable_indicators"]
    ew = prod["effective_weights"]
    assert "imperv_frac" not in ew and ew["lst_mean_c"] + ew["canopy_fraction"] == pytest.approx(0.2, abs=1e-5)
    assert prod["weights"]["imperv_frac"] == pytest.approx(0.2 * 0.3333)     # approved weights still listed as approved
    assert any(n.startswith("not available in this run") and "imperv_frac (upstream_clms_outage)" in n
               for n in prod["notes"])
