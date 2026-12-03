"""Windowed raster reads (prod design step 2): a cell gets exactly the same statistics from a window read
as from the whole raster, for every inclusion mode, at window edges, raster edges and outside the raster."""
import sys
from pathlib import Path

import geopandas as gpd
import numpy as np
import pytest
import rasterio
import rasterio.features
from affine import Affine
from shapely import affinity
from shapely.geometry import Point, box

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "m3_fusion"))
import zonal  # noqa: E402

ND = -9999.0
STATS = ["mean", "max", ("quantile", 0.9)]


def write_tif(path, arr, res, left, top):
    with rasterio.open(path, "w", driver="GTiff", width=arr.shape[1], height=arr.shape[0], count=1,
                       dtype="float32", crs="EPSG:28992", nodata=ND,
                       transform=Affine(res, 0, left, 0, -res, top)) as ds:
        ds.write(arr.astype("float32"), 1)


def hexes(centres, r):
    """Hexagon-like cells (rotated, so edges never line up with the pixel grid)."""
    geoms = [affinity.rotate(Point(x, y).buffer(r, quad_segs=2), 17, origin=(x, y)) for x, y in centres]
    return gpd.GeoDataFrame({"h3_id": [f"c{i:03d}" for i in range(len(geoms))]}, geometry=geoms, crs=28992)


def stats(arr, meta, cells, mode, mask=None):
    px = zonal.pixel_arrays(arr, meta, cells, extra_mask=mask)
    return zonal.cell_stats(px, cells, meta["nodata"], meta["res"] ** 2, mode, STATS)


def building_mask(bld, meta):   # same rule as build_master.building_mask
    return rasterio.features.rasterize(((g, 1) for g in bld.geometry), out_shape=meta["shape"],
                                       transform=meta["transform"], fill=0, all_touched=False,
                                       dtype="uint8").astype(bool)


def assert_same(a, b, idx):
    (va, fa, na), (vb, fb, nb) = a, b
    for k in va:
        np.testing.assert_allclose(va[k][idx], vb[k], rtol=1e-9, equal_nan=True, err_msg=k)
    np.testing.assert_allclose(fa[idx], fb, rtol=1e-9)
    np.testing.assert_array_equal(na[idx], nb)


@pytest.fixture
def fine(tmp_path):
    rng = np.random.default_rng(9)
    arr = rng.normal(20, 5, (60, 80))
    arr[rng.random(arr.shape) < 0.1] = ND
    arr[10:15, 30:40] = ND
    f = tmp_path / "fine.tif"
    write_tif(f, arr, 10.0, 125003.0, 456007.0)      # origin off any round number
    return f


@pytest.mark.parametrize("mode", ["weighted", "center", "touched"])
def test_window_equals_whole_raster(fine, mode):
    left, top = 125003.0, 456007.0
    xs, ys = np.meshgrid(np.arange(left - 40, left + 840, 70), np.arange(top - 640, top + 40, 70))
    cells = hexes(list(zip(xs.ravel(), ys.ravel())), 38)  # includes cells partly and wholly outside the raster
    whole_arr, whole_meta = zonal.read(fine)
    whole = stats(whole_arr, whole_meta, cells, mode)
    # three "tiles": left part, a middle strip, and a group that sticks out of the raster
    for sel in (cells.geometry.centroid.x < left + 300,
                (cells.geometry.centroid.x >= left + 300) & (cells.geometry.centroid.x < left + 560),
                cells.geometry.centroid.y > top - 100):
        sub = cells[sel].reset_index(drop=True)
        arr, meta = zonal.read(fine, bounds=tuple(sub.total_bounds))
        assert arr.size < whole_arr.size
        assert_same(whole, stats(arr, meta, sub, mode), np.flatnonzero(sel.to_numpy()))


def test_window_with_building_mask(fine):
    left, top = 125003.0, 456007.0
    cells = hexes([(left + 100 + 60 * i, top - 200 - 25 * (i % 3)) for i in range(8)], 38)
    bld = gpd.GeoDataFrame(geometry=[box(left + 90 + 60 * i, top - 215, left + 115 + 60 * i, top - 190)
                                     for i in range(8)], crs=28992)
    whole_arr, whole_meta = zonal.read(fine)
    whole = stats(whole_arr, whole_meta, cells, "weighted", building_mask(bld, whole_meta))
    sub = cells.iloc[2:6].reset_index(drop=True)
    arr, meta = zonal.read(fine, bounds=tuple(sub.total_bounds))
    assert_same(whole, stats(arr, meta, sub, "weighted", building_mask(bld, meta)), np.arange(2, 6))


def test_coarse_raster_small_cells(tmp_path):
    arr = np.arange(12, dtype="float64").reshape(3, 4) + 1
    f = tmp_path / "coarse.tif"
    write_tif(f, arr, 1000.0, 120000.0, 460000.0)
    cells = hexes([(121000 + 3, 459000 - 2), (121990, 458010), (123500, 457500)], 180)
    whole_arr, whole_meta = zonal.read(f)
    whole = stats(whole_arr, whole_meta, cells, "touched")
    for i in range(len(cells)):
        sub = cells.iloc[[i]].reset_index(drop=True)
        arr_w, meta = zonal.read(f, bounds=tuple(sub.total_bounds))
        assert_same(whole, stats(arr_w, meta, sub, "touched"), np.array([i]))


def test_window_is_snapped_and_clipped():
    t = Affine(10, 0, 1003, 0, -10, 2007)
    w = zonal.pixel_window(t, 80, 60, (1050, 1500, 1120, 1600))
    assert (w.col_off, w.row_off) == (3, 39) and (w.width, w.height) == (10, 13)
    w = zonal.pixel_window(t, 80, 60, (900, 1950, 1010, 2100))             # sticks out top-left
    assert (w.col_off, w.row_off) == (0, 0)
    w = zonal.pixel_window(t, 80, 60, (5000, 5000, 5100, 5100))             # fully outside
    assert w.width == 1 and w.height == 1 and w.col_off == 79 and w.row_off == 0
    with pytest.raises(ValueError):
        zonal.pixel_window(Affine(10, 0, 0, 0, 10, 0), 5, 5, (0, 0, 1, 1))  # south-up
