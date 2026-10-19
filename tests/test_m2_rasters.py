import sys
from pathlib import Path

import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin
from rio_cogeo.cogeo import cog_translate, cog_validate
from rio_cogeo.profiles import cog_profiles

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "m2_raster"))
from raster_utils import NODATA, aggregate_max_2x2, check_raster  # noqa: E402

ORIGIN = (126430.0, 461610.0)
RES = 10.0
SHAPE = (64, 64)


def write_tif(path, arr, nodata=NODATA, crs="EPSG:28992", res=RES):
    transform = from_origin(ORIGIN[0], ORIGIN[1], res, res)
    with rasterio.open(
        path, "w", driver="GTiff", height=arr.shape[0], width=arr.shape[1],
        count=1, dtype="float32", crs=crs, transform=transform, nodata=nodata,
    ) as dst:
        dst.write(arr.astype("float32"), 1)
    return path


@pytest.fixture
def expected_bounds():
    return (ORIGIN[0], ORIGIN[1] - SHAPE[0] * RES, ORIGIN[0] + SHAPE[1] * RES, ORIGIN[1])


def test_valid_raster_passes(tmp_path, expected_bounds):
    p = write_tif(tmp_path / "ok.tif", np.random.rand(*SHAPE))
    assert check_raster(p, SHAPE, expected_bounds) == []


def test_wrong_crs_detected(tmp_path, expected_bounds):
    p = write_tif(tmp_path / "bad_crs.tif", np.random.rand(*SHAPE), crs="EPSG:4326")
    assert "CRS" in check_raster(p, SHAPE, expected_bounds)


def test_wrong_nodata_detected(tmp_path, expected_bounds):
    p = write_tif(tmp_path / "bad_nod.tif", np.random.rand(*SHAPE), nodata=-1.0)
    assert "nodata" in check_raster(p, SHAPE, expected_bounds)


def test_wrong_bounds_detected(tmp_path, expected_bounds):
    p = write_tif(tmp_path / "bad_res.tif", np.random.rand(*SHAPE), res=5.0)
    assert "bounds" in check_raster(p, SHAPE, expected_bounds)


def test_cog_is_valid(tmp_path):
    src = write_tif(tmp_path / "src.tif", np.random.rand(*SHAPE))
    out = tmp_path / "out.tif"
    cog_translate(str(src), str(out), cog_profiles.get("deflate"),
                  nodata=NODATA, quiet=True, in_memory=False)
    ok, errs, _ = cog_validate(str(out))
    assert ok, errs


def test_aggregate_takes_max_and_converts_units():
    a = np.full((4, 4), NODATA, dtype="float32")
    a[0, 0], a[0, 1], a[1, 0], a[1, 1] = 1, 4, 2, 3
    out = aggregate_max_2x2(a)
    assert out.shape == (2, 2)
    assert out[0, 0] == 4 * 25.0


def test_aggregate_all_nodata_stays_nodata():
    a = np.full((4, 4), NODATA, dtype="float32")
    out = aggregate_max_2x2(a)
    assert (out == NODATA).all()


def test_aggregate_partial_nodata_uses_valid_pixels():
    a = np.full((2, 2), NODATA, dtype="float32")
    a[1, 1] = 7
    assert aggregate_max_2x2(a)[0, 0] == 7 * 25.0
