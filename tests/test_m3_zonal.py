"""Unit tests for M3 zonal rules on tiny in-memory rasters (no lake, no network)."""
import sys
from pathlib import Path

import geopandas as gpd
import numpy as np
from affine import Affine
from rasterio.coords import BoundingBox
from shapely.geometry import box

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "m3_fusion"))
import zonal  # noqa: E402

ND = -9999.0


def meta(shape, res=10.0):
    h, w = shape
    return {"nodata": ND, "bounds": BoundingBox(0, 0, w * res, h * res), "res": res,
            "transform": Affine(res, 0, 0, 0, -res, h * res), "shape": shape, "crs": "EPSG:28992"}


def cells(*geoms):
    return gpd.GeoDataFrame({"h3_id": [f"c{i}" for i in range(len(geoms))]}, geometry=list(geoms), crs=28992)


def test_weighted_mean_and_nodata_not_zero():
    a = np.array([[1, 3], [ND, 5]], dtype="float32")
    c = cells(box(0, 0, 20, 20))
    px = zonal.pixel_arrays(a, meta(a.shape), c)
    v, frac, n = zonal.cell_stats(px, c, ND, 100.0, "weighted", ["mean"])
    assert np.isclose(v["mean"][0], 3.0)          # (1+3+5)/3, NoData ignored, not counted as 0
    assert np.isclose(frac[0], 0.75) and n[0] == 3


def test_partial_coverage_weights():
    a = np.array([[0, 10]], dtype="float32")
    c = cells(box(5, 0, 20, 10))                   # half of pixel 0, all of pixel 1
    px = zonal.pixel_arrays(a, meta(a.shape), c)
    v, frac, _ = zonal.cell_stats(px, c, ND, 100.0, "weighted", ["mean"])
    assert np.isclose(v["mean"][0], 10 * 1 / 1.5)
    assert np.isclose(frac[0], 1.0)


def test_center_rule_excludes_pixel_with_centre_outside():
    a = np.array([[100, 1]], dtype="float32")
    c = cells(box(6, 0, 20, 10))                   # touches pixel 0 but not its centre (5, 5)
    px = zonal.pixel_arrays(a, meta(a.shape), c)
    v, _, n = zonal.cell_stats(px, c, ND, 100.0, "center", ["mean"])
    assert v["mean"][0] == 1 and n[0] == 1


def test_touched_small_cell_inside_coarse_pixel():
    a = np.array([[7, 9]], dtype="float32")
    c = cells(box(990, 100, 1010, 120))            # tiny cell straddling two 1000 m pixels
    px = zonal.pixel_arrays(a, meta(a.shape, res=1000.0), c)
    v, frac, n = zonal.cell_stats(px, c, ND, 1000.0 ** 2, "touched", ["mean"])
    assert n[0] == 2 and np.isclose(v["mean"][0], 8.0) and np.isclose(frac[0], 1.0)


def test_all_nodata_gives_nan_and_zero_frac():
    a = np.full((2, 2), ND, dtype="float32")
    c = cells(box(0, 0, 20, 20))
    px = zonal.pixel_arrays(a, meta(a.shape), c)
    v, frac, n = zonal.cell_stats(px, c, ND, 100.0, "weighted", ["mean", "max", ("quantile", 0.9)])
    assert np.isnan(v["mean"][0]) and np.isnan(v["max"][0]) and np.isnan(v["q90"][0])
    assert frac[0] == 0 and n[0] == 0


def test_mask_excluded_from_denominator():
    a = np.array([[0.2, 0.4], [0.6, 0.8]], dtype="float32")
    mask = np.array([[True, False], [False, False]])  # building on pixel (0, 0)
    c = cells(box(0, 0, 20, 20))
    px = zonal.pixel_arrays(a, meta(a.shape), c, extra_mask=mask)
    v, frac, n = zonal.cell_stats(px, c, ND, 100.0, "weighted", ["mean"])
    assert np.isclose(v["mean"][0], 0.6) and np.isclose(frac[0], 1.0) and n[0] == 3


def test_weighted_quantile():
    v = np.array([1.0, 2.0, 3.0, 4.0])
    assert zonal.wquantile(v, np.ones(4), 0.5) == 2.0
    assert zonal.wquantile(v, np.array([0, 0, 0, 1.0]), 0.1) == 4.0
