"""hydro_core on small synthetic data (no GEE / PDOK / Azure; the DTM is generated here)."""
import json
import sys
from pathlib import Path

import h3
import numpy as np
import pytest
import rasterio
import shapely
from pyproj import Transformer
from rasterio.transform import from_origin
from shapely.ops import unary_union

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "m2_raster"))

import hydro_core as hc  # noqa: E402

CENTER = h3.latlng_to_cell(52.09, 5.12, 9)   # res 9 cell around Utrecht (~35 px wide at 5 m)


def _rd_poly(cell):
    to_rd = Transformer.from_crs("EPSG:4326", "EPSG:28992", always_xy=True).transform
    return hc.hex_polygon_rd(cell, to_rd)


def test_core_masks_partition_without_overlap_or_gap():
    cells = sorted(h3.grid_disk(CENTER, 1))
    polys = [_rd_poly(c) for c in cells]
    union = unary_union(polys)
    bbox = hc._snap_out(union.bounds)
    masks = [hc.core_mask(p, bbox) for p in polys]
    count = np.sum(masks, axis=0)
    assert count.max() == 1, "a pixel belongs to two tiles"
    h, w = count.shape
    xs = bbox[0] + (np.arange(w) + 0.5) * 5
    ys = bbox[3] - (np.arange(h) + 0.5) * 5
    xx, yy = np.meshgrid(xs, ys)
    inside_union = shapely.contains_xy(union, xx, yy)
    assert abs(int(((count == 1) != inside_union).sum())) <= 2, "gap between neighbouring tiles"


def _make_mosaic(path, poly, margin=300):
    b = hc._snap_out((poly.bounds[0] - margin, poly.bounds[1] - margin, poly.bounds[2] + margin, poly.bounds[3] + margin))
    h, w = round((b[3] - b[1]) / 5), round((b[2] - b[0]) / 5)
    z = (10.0 + 0.005 * np.arange(w, dtype="float64")[None, :]) * np.ones((h, 1))
    r0, c0 = h // 2, w // 2
    z[r0:r0 + 6, c0:c0 + 6] -= 0.5                      # a 6 x 6 px bowl (0.09 ha)
    z = z.astype("float32")
    z[:, :3] = -9999.0                                  # NoData strip
    prof = dict(driver="GTiff", dtype="float32", nodata=-9999.0, count=1, crs="EPSG:28992",
                width=w, height=h, transform=from_origin(b[0], b[3], 5, 5))
    with rasterio.open(path, "w", **prof) as dst:
        dst.write(z, 1)
    return b, (r0, c0)


def test_process_tile_on_small_synthetic_dtm(tmp_path):
    poly = _rd_poly(CENTER)
    mosaic = tmp_path / "dtm.tif"
    b, (r0, c0) = _make_mosaic(mosaic, poly)
    info = hc.process_tile(CENTER, mosaic, tmp_path / "out", tmp_path / "work", buffer_m=300)

    out = tmp_path / "out" / CENTER
    assert (out / "_done.json").exists()
    with rasterio.open(out / "flow_acc.tif") as f, rasterio.open(out / "bluespot_depth.tif") as d:
        flow, depth = f.read(1), d.read(1)
        assert f.nodata == -9999.0 and f.dtypes[0] == "float32" and f.crs.to_epsg() == 28992
        assert tuple(f.bounds) == tuple(info["core_bbox"])
    inside = hc.core_mask(poly, tuple(info["core_bbox"]))
    assert (flow[~inside] == -9999.0).all() and (depth[~inside] == -9999.0).all()
    assert info["hex_pixels"] == int(inside.sum())
    bowl = depth[inside & (depth > 0)]
    assert bowl.size > 0 and 0.4 < bowl.max() < 0.55     # expected about 0.47-0.5 m
    assert (depth[inside] >= 0).all() and (flow[inside] >= 0).all()

    again = hc.process_tile(CENTER, mosaic, tmp_path / "out", tmp_path / "work", buffer_m=300)
    assert again == json.loads((out / "_done.json").read_text())   # resume: nothing recomputed


def test_window_outside_mosaic_is_refused(tmp_path):
    poly = _rd_poly(CENTER)
    mosaic = tmp_path / "dtm.tif"
    _make_mosaic(mosaic, poly)
    with pytest.raises(ValueError):
        hc.extract_window(mosaic, (0, 0, 300, 300), tmp_path / "x.tif")
