"""Tests for M2 raster code. Every raster is generated inside the tests (tiny, in tmp_path).
No GEE, no Azure, no network, no files from data/.

Run from C:\\Users\\compumarts\\georisk-nl:
    .venv\\Scripts\\python.exe -m pytest tests\\test_m2_rasters.py -q
"""
import json
import sys
from pathlib import Path

import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src" / "m2_raster"))
sys.path.insert(0, str(ROOT / "src"))

from config import NODATA  # noqa: E402
from raster_utils import check_raster, write_cog, write_sidecar  # noqa: E402

ORIGIN_X, ORIGIN_Y = 130000.0, 450000.0  # multiple of 30 m


def make_tif(path, arr, res, nodata=NODATA, dtype="float32"):
    arr = np.asarray(arr, dtype=dtype)
    h, w = arr.shape
    with rasterio.open(
        path, "w", driver="GTiff", dtype=dtype, count=1, width=w, height=h,
        crs="EPSG:28992", transform=from_origin(ORIGIN_X, ORIGIN_Y, res, res),
        nodata=nodata,
    ) as dst:
        dst.write(arr, 1)
    return Path(path)


# ---------------------------------------------------------------- raster_utils
def _small_raster(tmp_path, name="x"):
    rng = np.random.default_rng(0)
    arr = rng.random((64, 64)).astype("float32")
    arr[0:4, 0:4] = NODATA
    raw = make_tif(tmp_path / f"{name}_raw.tif", arr, 10)
    cog = tmp_path / f"{name}.tif"
    write_cog(raw, cog)
    return cog


def test_write_cog_and_check_raster_pass(tmp_path):
    cog = _small_raster(tmp_path)
    stats = check_raster(cog, vmin=0.0, vmax=1.0)
    assert stats["cog_valid"] is True
    with rasterio.open(cog) as ds:
        assert ds.dtypes[0] == "float32"
        assert ds.nodata == NODATA
        assert ds.crs.to_string() == "EPSG:28992"
        assert ds.res == (10.0, 10.0)


def test_check_raster_rejects_out_of_range(tmp_path):
    cog = _small_raster(tmp_path, "range")
    with pytest.raises(AssertionError):
        check_raster(cog, vmin=0.0, vmax=0.5)  # data goes up to ~1.0


def test_sidecar_has_exactly_the_contract_fields(tmp_path):
    cog = _small_raster(tmp_path, "side")
    side = write_sidecar(
        cog, source_resolution_m=10, output_resolution_m=10,
        resampling_method="none", acquisition_period="test",
        processing_steps=["a", "b"], effective_resolution_note="note",
    )
    meta = json.loads(Path(side).read_text(encoding="utf-8"))
    expected = {
        "source_resolution_m", "output_resolution_m", "resampling_method",
        "pixel_grid_origin", "nodata", "crs", "acquisition_period",
        "processing_steps", "effective_resolution_note", "checksum_sha256",
    }
    assert set(meta) == expected  # SCHEMA.md 2.2, no extra fields
    assert meta["nodata"] == NODATA
    assert meta["pixel_grid_origin"] == [ORIGIN_X, ORIGIN_Y]


# ---------------------------------------------------------------- canopy
def test_canopy_fraction_aggregation_rules(tmp_path, monkeypatch):
    import export_canopy as ec

    ndsm = np.zeros((8, 8), dtype="float32")
    ndsm[0:2, 0:2] = 5.0                                 # all tree -> 1.0
    ndsm[0:2, 2:4] = [[5, 0], [5, 0]]                    # half     -> 0.5
    ndsm[0:2, 4:6] = 2.0                                 # exactly 2 m is NOT canopy -> 0.0
    ndsm[0:2, 6:8] = [[NODATA, NODATA], [NODATA, 5]]     # 1 of 4 valid -> NoData
    ndsm[2:4, 0:2] = [[NODATA, NODATA], [5, 0]]          # 2 of 4 valid, 1 tree -> 0.5
    # block (1,1) stays all zero -> genuine 0.0 (zero is not missing)

    ndsm_tif = make_tif(tmp_path / "ndsm.tif", ndsm, 5)
    monkeypatch.setattr(ec, "NDSM_TIF", ndsm_tif)
    monkeypatch.setattr(ec, "NDSM_JSON", tmp_path / "ndsm.json")  # absent on purpose
    monkeypatch.setattr(ec, "OUT_DIR", tmp_path / "out")
    monkeypatch.setattr(ec, "RAW", tmp_path / "canopy_raw.tif")
    monkeypatch.setattr(ec, "OUT", tmp_path / "out" / "canopy_fraction.tif")

    ec.main()

    with rasterio.open(tmp_path / "out" / "canopy_fraction.tif") as ds:
        out = ds.read(1)
        assert ds.res == (10.0, 10.0)
        assert ds.dtypes[0] == "float32"
    assert out.shape == (4, 4)
    assert out[0, 0] == pytest.approx(1.0)
    assert out[0, 1] == pytest.approx(0.5)
    assert out[0, 2] == pytest.approx(0.0)
    assert out[0, 3] == NODATA
    assert out[1, 0] == pytest.approx(0.5)
    assert out[1, 1] == pytest.approx(0.0)
    assert (tmp_path / "out" / "canopy_fraction.json").exists()


# ---------------------------------------------------------------- bluespot filters
def test_bluespot_area_filter_removes_only_large_components():
    import hydro_bluespot as hb

    valid = np.ones((100, 100), dtype=bool)
    depth = np.zeros((100, 100), dtype="float64")
    depth[0:2, 0:2] = 0.5        # 4 px  = 0.01 ha  (kept)
    depth[10:40, 10:30] = 0.3    # 600 px = 1.5 ha  (removed with 1 ha threshold)

    out = hb.apply_filters(depth, valid, max_area_ha=1.0, max_depth_m=None)
    assert (out[0:2, 0:2] == 0.5).all()
    assert (out[10:40, 10:30] == 0).all()
    assert (depth[10:40, 10:30] == 0.3).all()  # input not modified


def test_bluespot_depth_cap_and_no_filter():
    import hydro_bluespot as hb

    valid = np.ones((100, 100), dtype=bool)
    depth = np.zeros((100, 100), dtype="float64")
    depth[50, 50] = 3.0
    depth[60, 60] = 0.5

    capped = hb.apply_filters(depth, valid, max_area_ha=None, max_depth_m=1.0)
    assert capped[50, 50] == 0 and capped[60, 60] == 0.5

    same = hb.apply_filters(depth, valid, max_area_ha=None, max_depth_m=None)
    assert np.array_equal(same, depth)


# ---------------------------------------------------------------- product list
def test_published_products_match_schema_list():
    import publish_m2 as pm

    expected = {
        "ndvi", "lst_c", "water_mask", "rain_annual_mm", "rain_max_daily_mm",
        "air_no2", "air_pm25", "ndsm", "flow_acc", "bluespot_depth",
        "canopy_fraction", "imperviousness",
    }
    assert set(pm.PRODUCTS) == expected
    for banned in ("ndvi_n_obs", "days_heavy_rain", "air_pm10", "noise", "canopy_height_m"):
        assert banned not in pm.PRODUCTS
