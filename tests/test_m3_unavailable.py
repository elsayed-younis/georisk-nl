"""Declared upstream outage (config/m3_inputs.yaml `unavailable: <reason>`): the raster's master columns are NULL for
every cell with that missing_reason (never 0) and the table stays publishable. A raster that is merely absent keeps
input_raster_not_available, an INCOMPLETE qa_report and a publish refusal. Synthetic world from test_m3_driver."""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "m3_fusion"))
import build_master as bm  # noqa: E402
import m3_utils  # noqa: E402
import publish_m3 as pub  # noqa: E402
from test_m3_driver import driver_world, monolithic, world  # noqa: E402,F401  (fixtures)
from test_m3_publish import release  # noqa: E402

REASON = "upstream_clms_outage"
RUN_IDS = {"aoi": "aoi-run", "buildings": "bld-run"}


def without_imperviousness(inp, declared):
    present = [r for r in inp["rasters_present"] if r != "imperviousness"]
    return {**inp, "rasters_present": present, "missing_inputs": [] if declared else ["imperviousness"],
            "unavailable": {"imperviousness": REASON} if declared else {}}


def prod_main(inp, tmp_path, monkeypatch):
    monkeypatch.setattr(bm, "RUN_MODE", "prod")
    monkeypatch.setattr(bm, "load_vectors", lambda: dict(inp))
    monkeypatch.setattr(bm, "source_run_ids", lambda: RUN_IDS)
    monkeypatch.setattr(bm, "ROOT", tmp_path)
    monkeypatch.setattr(bm, "DATA", tmp_path / "data" / "m3" / "prod")
    monkeypatch.setattr(bm, "OUT", tmp_path / "data" / "m3" / "prod" / "out")
    monkeypatch.setattr(sys, "argv", ["build_master.py"])
    bm.main()
    out = tmp_path / "data" / "m3" / "prod" / "out" / "master_table"
    return (pd.read_parquet(out / "master_table.parquet"), json.loads((out / "qa_report.json").read_text()),
            json.loads((out / "product.json").read_text()))


def test_config_declares_the_clms_outage_in_prod_only():
    assert m3_utils.unavailable_rasters("prod") == {"imperviousness": REASON}
    assert m3_utils.unavailable_rasters("sample") == {}
    prod = m3_utils.inputs_cfg("prod")
    assert prod["raster"]["imperviousness"]["run_id"] is None
    # every other prod input is pinned to a published run
    assert all(v["run_id"] for kind in ("vector", "raster") for n, v in prod[kind].items() if n != "imperviousness")


def test_declaration_is_validated(monkeypatch):
    def cfg(entry):
        return lambda mode=None: {"vector": {}, "raster": {"imperviousness": entry, "dtm": {"run_id": "x"}}}

    monkeypatch.setattr(m3_utils, "inputs_cfg", cfg({"run_id": "20261205T000000000Z-aaaa", "unavailable": REASON}))
    with pytest.raises(RuntimeError, match="keep one of the two"):
        m3_utils.unavailable_rasters()
    for bad in ("CLMS outage", "", True):
        monkeypatch.setattr(m3_utils, "inputs_cfg", cfg({"run_id": None, "unavailable": bad}))
        with pytest.raises(RuntimeError, match="snake_case reason"):
            m3_utils.unavailable_rasters()
    # the DTM carries the terrain columns and downstream_h3_id: it cannot be declared away
    monkeypatch.setattr(bm, "unavailable_rasters", lambda: {"dtm": REASON})
    with pytest.raises(SystemExit, match="cannot be declared unavailable"):
        bm.declared_unavailable()
    # rasters M3 does not aggregate are ignored
    monkeypatch.setattr(bm, "unavailable_rasters", lambda: {"water_mask": REASON, "imperviousness": REASON})
    assert bm.declared_unavailable() == {"imperviousness": REASON}


def test_declared_raster_with_a_file_present_is_refused(driver_world, tmp_path, monkeypatch):
    inp, _ = driver_world                       # raster_path -> the synthetic tifs, imperviousness included
    monkeypatch.setattr(bm, "OUT", tmp_path / "out")
    monkeypatch.setattr(bm, "unavailable_rasters", lambda: {"imperviousness": REASON})
    (tmp_path / "out" / "h3_cells").mkdir(parents=True)
    f = tmp_path / "x.parquet"
    inp["cells"].to_parquet(tmp_path / "out" / "h3_cells" / "h3_cells.parquet")
    inp["cells"].to_parquet(f)
    monkeypatch.setattr(bm, "vector_path", lambda name: f)
    monkeypatch.setattr(bm.ox, "load_graphml", lambda p: None)
    monkeypatch.setattr(bm.pd, "read_parquet", lambda p: None)
    with pytest.raises(SystemExit, match="declared unavailable .* exists"):
        bm.load_vectors()


def test_declared_outage_gives_null_columns_and_a_publishable_table(driver_world, tmp_path, monkeypatch):
    inp, _ = driver_world
    monkeypatch.setattr(bm, "RUN_MODE", "prod")
    full, _ = monolithic(inp, RUN_IDS)          # same world with the imperviousness raster present
    table, qa, product = prod_main(without_imperviousness(inp, declared=True), tmp_path, monkeypatch)

    assert table["imperv_frac"].isna().all() and not (table["imperv_frac"] == 0).any()
    assert (table["missing_reason_imperv_frac"] == REASON).all()
    assert (table["valid_pixel_frac_imperv_frac"] == 0).all() and (table["n_contrib_imperv_frac"] == 0).all()
    assert full["imperv_frac"].notna().any()                       # the fixture does have values when delivered
    # nothing else moves: every other column equals the run with all rasters
    imperv = ["imperv_frac", "valid_pixel_frac_imperv_frac", "n_contrib_imperv_frac", "missing_reason_imperv_frac"]
    assert list(table.columns) == list(full.columns)
    pd.testing.assert_frame_equal(table.drop(columns=imperv), full.drop(columns=imperv), check_exact=False,
                                  rtol=1e-6)

    c = qa["checks"]
    assert c["status"] == "PASS" and c["missing_inputs"] == []
    assert c["declared_unavailable"] == {"imperviousness": REASON} and c["declared_unavailable_columns_null"]
    assert qa["stats"]["missing_reasons"]["missing_reason_imperv_frac"] == {REASON: len(table)}
    assert qa["stats"]["nulls_per_value_column"]["imperv_frac"] == len(table)
    assert product["unavailable_inputs"] == {"imperviousness": REASON}
    assert "CLMS" not in product["temporal_reference"] and "RIVM GCN 2025" in product["temporal_reference"]
    assert product["aggregation_method"]["imperv_frac"].startswith("not computed in this run")
    assert any("imperv_frac is NULL for every cell" in n for n in product["notes"])
    assert "imperviousness" not in product["source_run_ids"]
    # an all-NULL column must not put NaN tokens in the report (strict JSON for M5 / jq)
    out = tmp_path / "data" / "m3" / "prod" / "out" / "master_table"

    def no_constants(c):
        raise AssertionError(f"non-strict JSON constant {c}")
    for f in ("qa_report.json", "product.json"):
        json.loads((out / f).read_text(), parse_constant=no_constants)
    assert qa["stats"]["describe"]["imperv_frac"]["count"] == 0 and qa["stats"]["describe"]["imperv_frac"]["mean"] is None

    # publish_m3 accepts it (dry run) and shows the declaration
    monkeypatch.setattr(pub, "RUN_MODE", "prod")
    monkeypatch.setattr(pub, "OUT", tmp_path / "data" / "m3" / "prod" / "out")
    monkeypatch.setattr(pub, "LOG", tmp_path / "work" / "run_ids.json")
    monkeypatch.setattr(sys, "argv", ["publish_m3.py", "--only", "master_table"])
    pub.main()


def test_undeclared_missing_raster_stays_unpublishable(driver_world, tmp_path, monkeypatch, capsys):
    inp, _ = driver_world
    table, qa, product = prod_main(without_imperviousness(inp, declared=False), tmp_path, monkeypatch)
    assert table["imperv_frac"].isna().all()
    assert (table["missing_reason_imperv_frac"] == "input_raster_not_available").all()
    assert qa["checks"]["status"] == "INCOMPLETE" and qa["checks"]["missing_inputs"] == ["imperviousness"]
    assert "declared_unavailable" not in qa["checks"] and "unavailable_inputs" not in product
    assert "CLMS IMD 2024" in product["temporal_reference"]
    monkeypatch.setattr(pub, "RUN_MODE", "prod")
    monkeypatch.setattr(pub, "OUT", tmp_path / "data" / "m3" / "prod" / "out")
    monkeypatch.setattr(sys, "argv", ["publish_m3.py", "--only", "master_table"])
    with pytest.raises(SystemExit, match="INCOMPLETE, missing inputs"):
        pub.main()


def test_publish_plan_shows_the_declaration(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(pub, "RUN_MODE", "prod")
    monkeypatch.setattr(pub, "OUT", tmp_path / "out")
    monkeypatch.setattr(pub, "LOG", tmp_path / "work" / "run_ids.json")
    release(tmp_path / "out")
    d = tmp_path / "out" / "master_table" / "product.json"
    d.write_text(json.dumps({**json.loads(d.read_text()), "unavailable_inputs": {"imperviousness": REASON}}))
    monkeypatch.setattr(sys, "argv", ["publish_m3.py", "--only", "master_table"])
    pub.main()
    out = capsys.readouterr().out
    assert "DECLARED UNAVAILABLE" in out and REASON in out and "DRY RUN" in out


def test_tile_cache_follows_the_declaration(driver_world, tmp_path):
    """A resumed run must not read back tiles built before the declaration (no run_id changes with it)."""
    inp, _ = driver_world
    cells = inp["cells"]
    universe = set(cells["h3_id"])
    work, log = tmp_path / "tiles", []
    undeclared = without_imperviousness(inp, declared=False)
    a, _ = bm.run_tiles(undeclared, cells, universe, RUN_IDS, work=work, log=log.append)
    b, _ = bm.run_tiles(without_imperviousness(inp, declared=True), cells, universe, RUN_IDS, work=work,
                        log=log.append)
    assert all("computed" in m for m in log) and len(log) == 6      # 3 tiles twice, none read back
    assert (a["missing_reason_imperv_frac"] == "input_raster_not_available").all()
    assert (b["missing_reason_imperv_frac"] == REASON).all()
    c, _ = bm.run_tiles(without_imperviousness(inp, declared=True), cells, universe, RUN_IDS, work=work,
                        log=log.append)
    assert all("cached" in m for m in log[6:])
    pd.testing.assert_frame_equal(b, c)
    # without a declaration the key is the one existing caches were written with
    t = sorted({bm.h3.cell_to_parent(x, 5) for x in cells["h3_id"]})[0]
    assert bm._tile_key(t, cells, RUN_IDS) == bm._tile_key(t, cells, RUN_IDS, {})
    assert bm._tile_key(t, cells, RUN_IDS) != bm._tile_key(t, cells, RUN_IDS, {"imperviousness": REASON})
    assert np.isnan(b["imperv_frac"]).all()
