import geopandas as gpd
import numpy as np
import pytest
from rasterio.transform import from_origin
from shapely.geometry import LineString

from src.m3_fusion.hydro import (
    NODATA,
    HydroParams,
    build_flow_paths,
    burn_waterways,
    fill_holes,
    qa_flow_paths,
)

RES = 5.0
X0, Y0 = 136000.0, 456000.0  # near Utrecht, RD


def _tr():
    return from_origin(X0, Y0, RES, RES)


def _valley(h=240, w=240):
    """V-valley draining north (row 0): slope down to the centre column, then north."""
    yy, xx = np.indices((h, w))
    return (0.02 * yy + 0.05 * np.abs(xx - w // 2) + 1.0).astype("float32")


def test_valley_gives_main_channel_to_the_north():
    dem = _valley()
    out = build_flow_paths(dem, _tr(), params=HydroParams(threshold_km2=0.02, simplify_tolerance_m=0))
    fp, outlets = out["flow_paths"], out["outlets"]
    rep = qa_flow_paths(fp, outlets)
    assert rep["status"] == "PASS"
    main = fp.loc[fp["flow_acc_m2"].idxmax()]
    x_end, y_end = main.geometry.coords[-1]
    # main outlet sits on the valley axis at the northern edge
    assert abs(x_end - (X0 + (120 + 0.5) * RES)) <= RES * 1.5
    assert y_end > Y0 - 3 * RES
    # digitised in flow direction: start is lower in y (further south) than the end
    assert main.geometry.coords[0][1] < y_end
    assert main["z_start_m"] >= main["z_end_m"]


def test_threshold_controls_density():
    dem = _valley()
    a = build_flow_paths(dem, _tr(), params=HydroParams(threshold_km2=0.01))["flow_paths"]
    b = build_flow_paths(dem, _tr(), params=HydroParams(threshold_km2=0.1))["flow_paths"]
    assert a["length_m"].sum() > b["length_m"].sum() > 0


def test_strahler_and_connectivity_on_branching_terrain():
    h = w = 300
    yy, xx = np.indices((h, w))
    # several parallel valleys joining a trunk valley along the north edge
    dem = 0.01 * yy + 0.4 * np.abs(np.sin(xx / 25.0)) + 0.002 * np.abs(xx - w // 2)
    out = build_flow_paths(dem.astype("float32"), _tr(), params=HydroParams(threshold_km2=0.01))
    fp, outlets = out["flow_paths"], out["outlets"]
    rep = qa_flow_paths(fp, outlets)
    assert fp["strahler_order"].max() >= 2
    assert rep["connected_head_to_tail"]
    # every segment reaches an outlet
    assert fp["outlet_id"].isin(outlets["outlet_id"]).all()


def test_burning_forces_flow_along_waterway():
    h = w = 200
    rng = np.random.default_rng(1)
    dem = (1.0 + rng.normal(0, 0.02, (h, w))).astype("float32")  # almost flat polder
    # ditch from south-west to beyond the north-east corner (it drains out of the area, like a
    # real ditch joins the regional network; a ditch closed on both ends would be filled again)
    ditch = LineString([(X0 + 10, Y0 - (h - 2) * RES), (X0 + (w + 5) * RES, Y0 + 5 * RES)])
    ww = gpd.GeoDataFrame(geometry=[ditch], crs="EPSG:28992")
    _, n = burn_waterways(dem, _tr(), ww, depth_m=2.0)
    # the whole diagonal is burned: one cell per row at least (rows 0..h-2). An exact 45 degree line runs
    # through pixel corners, where how many extra cells all_touched adds depends on the GDAL version.
    assert n >= h - 2
    out = build_flow_paths(dem, _tr(), waterways=ww, params=HydroParams(threshold_km2=0.05))
    fp = out["flow_paths"]
    main = fp.loc[fp["flow_acc_m2"].idxmax()]
    assert ditch.buffer(2 * RES).contains(main.geometry)  # the trunk runs inside the ditch
    # open raster edges also act as outlets on a 1 km test square, so only part drains here
    assert main["flow_acc_m2"] > 0.1 * (h * w * RES * RES)
    assert out["stats"]["burning_applied"]


def test_fill_holes_removes_nodata_inside():
    dem = _valley(60, 60)
    dem[20:30, 20:30] = NODATA  # a building footprint
    f = fill_holes(dem)
    assert (f != NODATA).all()
    assert abs(float(f[25, 25]) - float(_valley(60, 60)[25, 25])) < 1.0


def test_qa_detects_uphill_segment():
    dem = _valley()
    fp = build_flow_paths(dem, _tr(), params=HydroParams(threshold_km2=0.02))
    bad = fp["flow_paths"].copy()
    bad.loc[bad.index[0], "z_end_m"] = bad.loc[bad.index[0], "z_start_m"] + 1
    with pytest.raises(AssertionError):
        qa_flow_paths(bad, fp["outlets"])


def test_drain_unresolved_flats_points_to_draining_cells_without_cycles():
    from src.m3_fusion.hydro import _OFFSETS, drain_unresolved_flats

    h = w = 30
    z = np.full((h, w), 1.0)
    fdir = np.full((h, w), -2, dtype="int64")  # a big unresolved flat ...
    fdir[:, 0] = 16  # ... next to a column that drains west (out of the raster)
    out, n = drain_unresolved_flats(fdir, z)
    # every interior cell gets a direction; edge cells without one are outlets
    assert n == (h - 2) * (w - 2) and (out[1:-1, 1:-1] > 0).all()
    # following directions from interior cells always reaches the raster edge
    for r0 in range(1, h - 1, 7):
        r, c, steps = r0, w - 2, 0
        while 0 < r < h - 1 and 0 < c < w - 1:
            dr, dc = _OFFSETS[int(out[r, c])]
            r, c, steps = r + dr, c + dc, steps + 1
            assert steps <= w + 1


def test_polder_outlets_lie_on_the_raster_edge():
    h = w = 160
    rng = np.random.default_rng(3)
    dem = (rng.normal(0, 0.01, (h, w)) - 2.0).astype("float32")  # flat polder below sea level
    dem[60:100, 60:100] -= 0.5  # a closed basin in the middle -> filled into a big flat
    out = build_flow_paths(dem, _tr(), params=HydroParams(threshold_km2=0.02))
    o = out["outlets"]
    x0, y1 = X0, Y0
    x1, y0 = X0 + w * RES, Y0 - h * RES
    on_edge = (
        (np.abs(o.geometry.x - x0) < RES) | (np.abs(o.geometry.x - x1) < RES)
        | (np.abs(o.geometry.y - y0) < RES) | (np.abs(o.geometry.y - y1) < RES)
    )
    assert on_edge.all(), "a stream stops inside the area"


def test_flat_cells_pointing_at_each_other_are_rerouted():
    """Regression: pysheds can give 2-cell loops on exact flats; streams must not end there."""
    h = w = 120
    dem = np.full((h, w), -2.0, dtype="float32")  # a perfectly flat polder
    dem[:, :3] = -2.5  # drains to a canal along the west edge
    out = build_flow_paths(dem, _tr(), params=HydroParams(threshold_km2=0.02))
    o = out["outlets"]
    assert len(o) > 0
    assert (o.geometry.x < X0 + 4 * RES).all(), "a stream ends inside the flat"
    rep = qa_flow_paths(out["flow_paths"], o, raster_bounds=out["raster_bounds"])
    assert rep["outlets_inside_area"] == 0


def test_publish_gate_refuses_before_any_work(monkeypatch):
    from src.m3_fusion import run_terrain_flow as rtf

    base = ["--dtm", "does_not_exist.tif", "--out", "unused", "--publish"]
    monkeypatch.setenv("RUN_MODE", "prod")
    with pytest.raises(SystemExit, match="confirm-prod"):
        rtf.main(base + ["--dtm-run-id", "20261205T000000000Z-abcd"])
    monkeypatch.setenv("RUN_MODE", "sample")
    with pytest.raises(SystemExit, match="not published"):
        rtf.main(base + ["--dtm-run-id", "local:7f22e60e53f3"])
