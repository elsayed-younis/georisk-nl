import sys
from pathlib import Path

import numpy as np
import pytest
import rasterio
from rasterio.transform import from_origin

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "m2_raster"))
import export_ndvi_prod as p  # noqa: E402

BBOX = [100000, 400000, 108000, 407000]  # 800 x 700 px -> 4 windows


def make_downloader(calls, max_px=10_000, fail=False):
    def download(image, bbox, res, name, out):
        w = int((bbox[2] - bbox[0]) / res)
        h = int((bbox[3] - bbox[1]) / res)
        calls.append((h, w))
        if fail:
            raise RuntimeError("network down")
        if max(h, w) > max_px:
            raise p.MemoryLimit("too big")
        # value depends on position, so a misplaced window is detected
        cols = (bbox[0] - BBOX[0]) / res + np.arange(w)
        rows = (BBOX[3] - bbox[3]) / res + np.arange(h)
        arr = (rows[:, None] * 1000 + cols[None, :]).astype("float32")
        with rasterio.open(out, "w", driver="GTiff", width=w, height=h, count=1, dtype="float32",
                           crs="EPSG:28992", transform=from_origin(bbox[0], bbox[3], res, res)) as dst:
            dst.write(arr, 1)
    return download


@pytest.mark.parametrize("max_px", [10_000, 400])  # without and with splitting
def test_download_assemble_and_resume(tmp_path, max_px):
    calls = []
    tiles, width, height = p.download_all(make_downloader(calls, max_px), None, BBOX, tmp_path / "t", 2)
    p.assemble(tiles, BBOX, width, height, tmp_path / "m.tif")
    with rasterio.open(tmp_path / "m.tif") as s:
        got = s.read(1)
    expected = np.arange(height)[:, None] * 1000 + np.arange(width)[None, :]
    np.testing.assert_array_equal(got, expected.astype("float32"))

    again = []
    p.download_all(make_downloader(again, max_px), None, BBOX, tmp_path / "t", 2)
    assert again == []  # nothing downloaded twice


def test_failed_window_stops_the_run(tmp_path):
    with pytest.raises(SystemExit):
        p.download_all(make_downloader([], fail=True), None, BBOX, tmp_path / "t", 2)
