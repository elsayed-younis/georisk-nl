"""Tests for src/m2_raster/hydro_tiles.py (stitch + resume logic) on tiny synthetic tiles."""
import json
import sys
from pathlib import Path

import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin
from rio_cogeo.cogeo import cog_validate

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "m2_raster"))
import hydro_tiles as ht  # noqa: E402
from config import CRS, NODATA  # noqa: E402


def _write_tile(root, h3_id, left, value, valid_cols, done=True):
    """Tile bbox: 20 x 10 px at 5 m, top-left at (left, 400050). Valid only in valid_cols (slice)."""
    d = Path(root) / h3_id
    d.mkdir(parents=True)
    arr = np.full((10, 20), NODATA, dtype="float32")
    arr[:, valid_cols] = value
    for name in ht.PRODUCTS:
        with rasterio.open(d / f"{name}.tif", "w", driver="GTiff", width=20, height=10, count=1,
                           dtype="float32", crs=CRS, transform=from_origin(left, 400050, 5, 5),
                           nodata=NODATA) as dst:
            dst.write(arr, 1)
    if done:
        (d / "_done.json").write_text(json.dumps({"h3_id": h3_id}), encoding="utf-8")


def test_stitch_merges_without_overlap_and_is_valid_cog(tmp_path):
    root = tmp_path / "tiles"
    # A: x 100000-100100, valid cols 0..14 (x < 100075); B: x 100050-100150, valid cols 5..19 (x >= 100075)
    _write_tile(root, "A", 100000, 1.0, slice(0, 15))
    _write_tile(root, "B", 100050, 2.0, slice(5, 20))
    mosaic = tmp_path / "mosaic"
    ht.stitch(["A", "B"], root, mosaic)

    for name in ht.PRODUCTS:
        fp = mosaic / f"{name}.tif"
        ok, errors, _ = cog_validate(str(fp))
        assert ok, errors
        with rasterio.open(fp) as s:
            assert s.width == 30 and s.height == 10
            assert s.dtypes[0] == "float32" and s.nodata == NODATA
            assert s.crs.to_string() == CRS
            a = s.read(1)
        assert (a[:, :15] == 1.0).all()
        assert (a[:, 15:] == 2.0).all()
        assert not (a == NODATA).any()
    assert not (mosaic / "flow_acc_raw.tif").exists()


def test_stitch_keeps_nodata_where_no_tile_is_valid(tmp_path):
    root = tmp_path / "tiles"
    _write_tile(root, "A", 100000, 1.0, slice(0, 5))
    _write_tile(root, "B", 100050, 2.0, slice(15, 20))
    ht.stitch(["A", "B"], root, tmp_path / "mosaic")
    with rasterio.open(tmp_path / "mosaic" / "flow_acc.tif") as s:
        a = s.read(1)
    assert (a[:, :5] == 1.0).all()
    assert (a[:, 5:25] == NODATA).all()  # gap must stay NoData, not 0
    assert (a[:, 25:] == 2.0).all()


def test_stitch_refuses_when_a_tile_is_not_done(tmp_path):
    root = tmp_path / "tiles"
    _write_tile(root, "A", 100000, 1.0, slice(0, 20))
    _write_tile(root, "B", 100100, 2.0, slice(0, 20), done=False)
    with pytest.raises(SystemExit):
        ht.stitch(["A", "B"], root, tmp_path / "mosaic")


def test_is_done_uses_done_marker(tmp_path):
    _write_tile(tmp_path, "A", 100000, 1.0, slice(0, 20), done=True)
    _write_tile(tmp_path, "B", 100100, 1.0, slice(0, 20), done=False)
    assert ht.is_done(tmp_path, "A")
    assert not ht.is_done(tmp_path, "B")
