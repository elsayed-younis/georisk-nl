"""RUN_MODE switch for M3: sample stays the Golden Tile, prod reads its own pins and the Randstad universe."""
import json
import os
import subprocess
import sys
from pathlib import Path

import geopandas as gpd
import h3
import pytest
from shapely.geometry import box

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src" / "m3_fusion"))
import m3_utils  # noqa: E402


def _in_mode(mode, code):
    env = {**os.environ, "RUN_MODE": mode}
    return subprocess.run([sys.executable, "-c", f"import sys; sys.path.insert(0, 'src/m3_fusion'); {code}"],
                          cwd=ROOT, env=env, capture_output=True, text=True)


def test_sample_universe_is_the_published_golden_tile():
    desc, cells = m3_utils.universe("sample")
    cfg = json.loads((ROOT / "config" / "golden_tile_cells.json").read_text())
    assert cells == cfg["res9_cells"] and len(cells) == 4116
    assert desc["res6_cells"] == cfg["res6_cells"]


def test_paths_per_mode():
    r = _in_mode("sample", "import m3_utils as u; print(u.DATA.relative_to(u.ROOT))")
    assert r.stdout.strip() == "data/m3"
    r = _in_mode("prod", "import m3_utils as u; print(u.DATA.relative_to(u.ROOT))")
    assert r.stdout.strip() == "data/m3/prod"


def test_unknown_mode_is_refused():
    r = _in_mode("staging", "import m3_utils")
    assert r.returncode != 0 and "RUN_MODE must be one of" in r.stderr


def test_inputs_cfg_sample_unchanged_and_prod_complete():
    sample, prod = m3_utils.inputs_cfg("sample"), m3_utils.inputs_cfg("prod")
    assert sample["vector"]["buildings"]["run_id"] == "20261120T235825612Z-0acc"
    assert set(sample["vector"]) == set(prod["vector"]) and set(sample["raster"]) == set(prod["raster"])
    assert all(v["run_mode"] == "prod" for kind in ("vector", "raster") for v in prod[kind].values())
    assert prod["vector"]["aoi"]["run_id"] == sample["vector"]["aoi"]["run_id"]   # the AOI is a prod run


def test_prod_universe_matches_tiles_or_refuses(tmp_path, monkeypatch):
    aoi = gpd.GeoDataFrame(geometry=[box(128000, 448000, 136000, 454000)], crs=28992)
    f = tmp_path / "aoi.parquet"
    aoi.to_parquet(f)
    monkeypatch.setattr(m3_utils, "vector_path", lambda name: f)
    cells = sorted(m3_utils.aoi_cells(aoi))
    tiles = sorted({h3.cell_to_parent(c, 5) for c in cells})
    monkeypatch.setattr(m3_utils, "randstad_tiles_cfg",
                        lambda: {"tiles_res5": tiles, "res9_cells_overlapping_aoi": len(cells)})
    desc, got = m3_utils.universe("prod")
    assert got == cells and desc["name"] == "randstad"
    # an AOI that no longer matches config/randstad_tiles.yaml must stop the run
    monkeypatch.setattr(m3_utils, "randstad_tiles_cfg",
                        lambda: {"tiles_res5": tiles, "res9_cells_overlapping_aoi": len(cells) + 1})
    with pytest.raises(RuntimeError, match="re-run generate_tiles.py"):
        m3_utils.universe("prod")


def test_prod_publish_still_guarded():
    r = subprocess.run([sys.executable, "src/m3_fusion/publish_m3.py"], cwd=ROOT,
                       env={**os.environ, "RUN_MODE": "prod"}, capture_output=True, text=True)
    assert r.returncode != 0 and "not built yet" in r.stderr


def test_missing_inputs_stop_cleanly(tmp_path, monkeypatch):
    import build_master as bm
    monkeypatch.setattr(bm, "OUT", tmp_path / "out")
    monkeypatch.setattr(bm, "vector_path", lambda name: tmp_path / "in" / f"{name}.parquet")
    with pytest.raises(SystemExit, match="missing inputs"):
        bm.load_vectors()
