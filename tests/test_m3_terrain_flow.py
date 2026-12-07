"""terrain.py: the run_terrain_flow wrapper gives the master_table terrain columns (build_master rules),
tiled == monolithic, and its QA catches broken downstream links."""
import h3
import numpy as np
import pandas as pd
import pytest
from rasterio import features
from rasterio.transform import from_origin

from src.m3_fusion.m3_utils import cells_gdf
from src.m3_fusion.terrain import (
    NODATA,
    build_terrain_columns,
    qa_terrain,
    terrain_stats,
    terrain_stats_tiled,
)

CENTER = h3.latlng_to_cell(52.0907, 5.1214, 9)


def _raster_for(cells, res=5.0, pad=50.0):
    minx, miny, maxx, maxy = cells_gdf(cells).total_bounds
    minx, miny, maxx, maxy = minx - pad, miny - pad, maxx + pad, maxy + pad
    w, h = int((maxx - minx) / res) + 1, int((maxy - miny) / res) + 1
    return from_origin(minx, maxy, res, res), h, w


def test_constant_raster_gives_constant_stats():
    cells = sorted(h3.grid_disk(CENTER, 1))
    tr, h, w = _raster_for(cells)
    df = terrain_stats(np.full((h, w), 3.5, dtype="float32"), tr, cells)
    assert list(df["h3_id"]) == cells
    assert np.allclose(df["dem_mean_m"], 3.5) and np.allclose(df["dem_min_m"], 3.5)
    assert np.allclose(df["valid_pixel_frac_dem"], 1, atol=1e-3)
    assert df["n_contrib_dem"].between(3500, 5000).all()      # res-9 cell ~0.105 km2 -> ~4200 pixels of 25 m2
    assert df["missing_reason_dem"].isna().all()


def test_nodata_and_outside_raster():
    cells = sorted(h3.grid_disk(CENTER, 1))
    tr, h, w = _raster_for(cells)
    dem = np.full((h, w), 1.0, dtype="float32")
    g = cells_gdf([CENTER])
    m = features.rasterize([(g.geometry.iloc[0].buffer(10), 1)], out_shape=dem.shape, transform=tr,
                           fill=0, all_touched=True).astype(bool)
    dem[m] = NODATA
    far = h3.latlng_to_cell(52.5, 4.9, 9)                       # Amsterdam, not covered
    df = terrain_stats(dem, tr, cells + [far]).set_index("h3_id")
    assert np.isnan(df.loc[CENTER, "dem_mean_m"])
    assert df.loc[CENTER, "missing_reason_dem"] == "no_valid_pixels"
    assert df.loc[CENTER, "valid_pixel_frac_dem"] == 0
    assert df.loc[far, "missing_reason_dem"] == "no_valid_pixels" and df.loc[far, "n_contrib_dem"] == 0


def test_mean_and_min_follow_gradient():
    cells = sorted(h3.grid_disk(CENTER, 2))
    tr, h, w = _raster_for(cells)
    dem = np.tile(np.arange(w, dtype="float32") * 0.01, (h, 1))   # rises to the east
    df = terrain_stats(dem, tr, cells)
    xs = cells_gdf(list(df["h3_id"])).geometry.centroid.x
    assert np.corrcoef(xs, df["dem_mean_m"])[0, 1] > 0.99
    assert (df["dem_min_m"] <= df["dem_mean_m"]).all()


def test_tiled_equals_monolithic():
    cells = set()
    for lat, lng in [(52.09, 5.12), (52.12, 5.02), (52.03, 5.20)]:
        cells |= set(h3.grid_disk(h3.latlng_to_cell(lat, lng, 9), 2))
    cells = sorted(cells)
    assert len({h3.cell_to_parent(c, 5) for c in cells}) >= 2
    tr, h, w = _raster_for(cells, res=10.0)
    rng = np.random.default_rng(0)
    dem = rng.normal(2, 3, size=(h, w)).astype("float32")
    dem[rng.random((h, w)) < 0.1] = NODATA
    pd.testing.assert_frame_equal(terrain_stats(dem, tr, cells), terrain_stats_tiled(dem, tr, cells),
                                  check_exact=False, rtol=1e-6)


def test_build_and_qa_pass_on_bowl():
    cells = sorted(h3.grid_disk(CENTER, 3))
    tr, h, w = _raster_for(cells)
    yy, xx = np.indices((h, w))
    dem = (((yy - h / 2) ** 2 + (xx - w / 2) ** 2) ** 0.5 * 0.02).astype("float32")
    df = build_terrain_columns(dem, tr, cells)
    rep = qa_terrain(df)
    assert rep["status"] == "PASS" and rep["downstream_cycle_free"]
    assert df.set_index("h3_id").loc[CENTER, "missing_reason_downstream_h3_id"] == "local_sink"
    nxt = dict(zip(df["h3_id"], df["downstream_h3_id"]))
    for c in cells:                                             # every path in a bowl ends at the centre
        steps = 0
        while pd.notna(nxt[c]):
            c, steps = nxt[c], steps + 1
        assert steps <= 6


def test_qa_rejects_non_neighbour():
    cells = sorted(h3.grid_disk(CENTER, 2))
    tr, h, w = _raster_for(cells)
    df = build_terrain_columns(np.full((h, w), 1.0, dtype="float32"), tr, cells)
    far = next(c for c in cells if h3.grid_distance(c, cells[-1]) == 2)
    i = df.index[df["h3_id"] == cells[-1]]
    df.loc[i, "downstream_h3_id"] = far
    df.loc[i, "missing_reason_downstream_h3_id"] = pd.NA
    with pytest.raises(AssertionError):
        qa_terrain(df)


def test_rejects_wrong_resolution():
    with pytest.raises(ValueError):
        terrain_stats(np.zeros((2, 2)), from_origin(0, 0, 5, 5), [h3.cell_to_parent(CENTER, 8)])


def test_publish_gate_covers_every_burned_input(tmp_path, monkeypatch):
    """--publish stops before reading anything if an input that is burned into the DTM is not a published run:
    the waterbodies count like the waterways."""
    from src.m3_fusion import run_terrain_flow as rtf

    monkeypatch.setenv("RUN_MODE", "sample")
    base = ["--dtm", "dtm.tif", "--out", str(tmp_path), "--publish", "--dtm-run-id", "dtm-run",
            "--waterways", "w.parquet", "--waterways-run-id", "ways-run", "--waterbodies", "b.parquet"]
    with pytest.raises(SystemExit, match="not published silver runs"):
        rtf.main(base)                                              # waterbodies given without a run id
    with pytest.raises(SystemExit, match="local:abc"):
        rtf.main(base + ["--waterbodies-run-id", "local:abc"])
    assert not list(tmp_path.iterdir())                             # nothing was written
