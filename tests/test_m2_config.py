"""Tests for the prod target area in src/m2_raster/config.py.
No GEE, Azure or network. The sample test reads config/golden_tile.yaml
from the repo.
"""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "m2_raster"))
import config  # noqa: E402


def test_prod_bbox_matches_design():
    assert config.prod_bbox() == (46230, 407370, 198150, 581520)


def test_prod_bbox_snapped_and_contains_aoi_with_margin():
    b = config.prod_bbox()
    assert all(v % config.GRID_SNAP_M == 0 for v in b)
    minx, miny, maxx, maxy = config.PROD_AOI_BOUNDS
    assert b[0] <= minx - config.PROD_AOI_MARGIN_M
    assert b[1] <= miny - config.PROD_AOI_MARGIN_M
    assert b[2] >= maxx + config.PROD_AOI_MARGIN_M
    assert b[3] >= maxy + config.PROD_AOI_MARGIN_M


def test_prod_pixel_counts_match_design():
    b = config.prod_bbox()
    w, h = b[2] - b[0], b[3] - b[1]
    assert round(w / 5 * h / 5 / 1e6) == 1058
    assert round(w / 10 * h / 10 / 1e6) == 265
    assert round(w / 30 * h / 30 / 1e6) == 29


def test_target_area_prod_is_blocked(monkeypatch):
    monkeypatch.setattr(config, "RUN_MODE", "prod")
    with pytest.raises(NotImplementedError):
        config.target_area()


def test_target_area_sample_is_golden_tile(monkeypatch):
    monkeypatch.setattr(config, "RUN_MODE", "sample")
    t = config.target_area()
    assert len(t["cells"]) == 12
