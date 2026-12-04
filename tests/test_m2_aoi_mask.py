"""Tests for src/m2_raster/aoi_mask.py on tiny synthetic geometries.
No GEE, Azure, network or real AOI file.
"""
import sys
from pathlib import Path

import numpy as np
from rasterio.transform import from_origin
from shapely.geometry import box

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "m2_raster"))
import aoi_mask  # noqa: E402


def _tr(res=10, x0=0, y1=100):
    return from_origin(x0, y1, res, res)


def test_inside_mask_basic_square():
    geom = box(20, 20, 60, 60)  # 40 x 40 m inside a 100 x 100 m window, 10 m pixels
    m = aoi_mask.inside_mask(geom, _tr(), (10, 10))
    assert m.sum() == 16
    assert m[5, 3] and not m[0, 0]


def test_geometry_outside_window_is_all_false():
    m = aoi_mask.inside_mask(box(500, 500, 600, 600), _tr(), (10, 10))
    assert not m.any()


def test_all_touched_covers_at_least_centre_rule():
    geom = box(25, 25, 55, 55)  # edges cut through pixel interiors
    centre = aoi_mask.inside_mask(geom, _tr(), (10, 10), all_touched=False)
    touched = aoi_mask.inside_mask(geom, _tr(), (10, 10), all_touched=True)
    assert touched.sum() > centre.sum()
    assert (touched | ~centre).all()  # centre-only is a subset of all_touched


def test_margin_grows_the_mask():
    aoi = box(40, 40, 60, 60)
    fine = aoi_mask.fine_geometry(aoi, margin_m=20)
    a = aoi_mask.inside_mask(aoi, _tr(), (10, 10)).sum()
    b = aoi_mask.inside_mask(fine, _tr(), (10, 10)).sum()
    assert b > a


def test_windowed_equals_full_mask():
    geom = box(13, 7, 187, 163).buffer(5)
    full_tr = _tr(res=10, x0=0, y1=200)
    full = aoi_mask.inside_mask(geom, full_tr, (20, 20))
    parts = []
    for r0 in range(0, 20, 6):
        n = min(6, 20 - r0)
        tr = _tr(res=10, x0=0, y1=200 - r0 * 10)
        parts.append(aoi_mask.inside_mask(geom, tr, (n, 20)))
    assert np.array_equal(full, np.vstack(parts))


def test_apply_mask_float32_and_uint8():
    inside = np.array([[True, False], [False, True]])
    f = aoi_mask.apply_mask(np.array([[1, 2], [3, 4]], dtype="float32"), inside, -9999.0)
    assert f.dtype == np.float32
    assert f.tolist() == [[1.0, -9999.0], [-9999.0, 4.0]]
    u = aoi_mask.apply_mask(np.array([[0, 1], [1, 0]], dtype="uint8"), inside, 255)
    assert u.dtype == np.uint8
    assert u.tolist() == [[0, 255], [255, 0]]


def test_apply_mask_does_not_turn_missing_into_zero():
    inside = np.array([[True, True]])
    arr = np.array([[-9999.0, 5.0]], dtype="float32")
    out = aoi_mask.apply_mask(arr, inside, -9999.0)
    assert out[0, 0] == -9999.0
