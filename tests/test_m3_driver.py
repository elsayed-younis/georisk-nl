"""Tile driver (prod design step 3): run_tiles() on synthetic inputs over 169 real res 9 cells spread across 3 res 5
tiles must give the same master table and building map as compute() on all cells at once (tiled == monolithic),
and a second run must read every tile back from the cache with the same result."""
import sys
from pathlib import Path

import geopandas as gpd
import h3
import networkx as nx
import numpy as np
import pandas as pd
import pytest
import rasterio
from affine import Affine
from shapely.geometry import Point, box

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "m3_fusion"))
import build_master as bm  # noqa: E402
from m3_utils import cells_gdf  # noqa: E402

ND = -9999.0
CENTRE = "89196908867ffff"     # Golden Tile cell; its k=7 disk (169 cells) spans 3 res 5 tiles


def write_tif(path, arr, res, left, top):
    with rasterio.open(path, "w", driver="GTiff", width=arr.shape[1], height=arr.shape[0], count=1,
                       dtype="float32", crs="EPSG:28992", nodata=ND,
                       transform=Affine(res, 0, left, 0, -res, top)) as ds:
        ds.write(arr.astype("float32"), 1)


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    rng = np.random.default_rng(42)
    tmp = tmp_path_factory.mktemp("m3drv")
    ids = sorted(h3.grid_disk(CENTRE, 7))
    cells = cells_gdf(ids)
    cells["area_m2"] = cells.geometry.area
    cells["coverage_fraction"] = np.float32(1.0)
    minx, miny, maxx, maxy = cells.total_bounds
    x0, y0 = np.floor(minx / 100) * 100 - 500, np.floor(miny / 100) * 100 - 500
    x1, y1 = np.ceil(maxx / 100) * 100 + 500, np.ceil(maxy / 100) * 100 + 500

    # CBS-like 100 m squares, ~8 % suppressed, some empty land
    sq = [box(x, y, x + 100, y + 100) for x in np.arange(x0, x1, 100) for y in np.arange(y0, y1, 100)]
    keep = rng.random(len(sq)) < 0.7
    sq = [g for g, k in zip(sq, keep) if k]
    supp = rng.random(len(sq)) < 0.08
    # every square touching one cell (and its surroundings) suppressed -> that cell's pop_total is NaN
    hole = cells_gdf([h3.grid_disk(CENTRE, 3)[0]]).geometry.iloc[0].buffer(150)
    supp |= np.array([g.intersects(hole) for g in sq])
    pop = gpd.GeoDataFrame({"grid_id": [f"g{i}" for i in range(len(sq))],
                            "aantal_inwoners": np.where(supp, -99997, rng.integers(5, 200, len(sq))),
                            "pop_status": np.where(supp, "suppressed", "published")}, geometry=sq, crs=28992)
    acc = pd.DataFrame({"grid_id": pop["grid_id"], "within_15min": rng.random(len(pop)) < 0.6})

    # buildings: small boxes, some crossing cell and tile edges, some heights missing
    n = 1500
    bx, by = rng.uniform(x0, x1, n), rng.uniform(y0, y1, n)
    w, h = rng.uniform(6, 40, n), rng.uniform(6, 40, n)
    bld = gpd.GeoDataFrame({"identificatie": [f"NL.IMBAG.Pand.{i:06d}" for i in range(n)],
                            "footprint_m2": w * h, "height_m": np.where(rng.random(n) < 0.05, np.nan,
                                                                        rng.uniform(3, 40, n))},
                           geometry=[box(a, b, a + c, b + d) for a, b, c, d in zip(bx, by, w, h)], crs=28992)

    # green: overlapping blobs, some large enough to span several cells and tiles
    gx, gy = rng.uniform(x0, x1, 60), rng.uniform(y0, y1, 60)
    green = gpd.GeoDataFrame(geometry=[Point(a, b).buffer(r) for a, b, r in
                                       zip(gx, gy, rng.uniform(30, 600, 60))], crs=28992)

    # drive network: 200 m grid with a few missing edges; 2 hospitals + other services
    G = nx.MultiDiGraph(crs="EPSG:28992")
    xs, ys = np.arange(x0, x1, 200), np.arange(y0, y1, 200)
    for i, x in enumerate(xs):
        for j, y in enumerate(ys):
            G.add_node((i, j), x=float(x), y=float(y))
    for i in range(len(xs)):
        for j in range(len(ys)):
            for di, dj in ((1, 0), (0, 1)):
                if i + di < len(xs) and j + dj < len(ys) and rng.random() > 0.05:
                    for a, b in (((i, j), (i + di, j + dj)), ((i + di, j + dj), (i, j))):
                        G.add_edge(a, b, length_m=str(200.0 * rng.uniform(1.0, 1.3)))
    G = nx.convert_node_labels_to_integers(G)
    svc = gpd.GeoDataFrame({"service_type": ["hospital", "hospital", "school", "gp"]},
                           geometry=[Point(x0 + 700, y0 + 900), Point(x1 - 1300, y1 - 600),
                                     Point(x0 + 2000, y0 + 2000), Point(x1 - 900, y0 + 1500)], crs=28992)

    # rasters: fine 10 m (origin off the 100 m grid), coarse 1000 m and 9000 m
    paths = {}
    fx0, fy1 = x0 + 3, y1 + 7
    fw, fh = int((x1 - x0) / 10), int((y1 - y0) / 10)
    for r, (scale, off) in {"ndvi": (0.3, 0.3), "lst_c": (6, 28), "bluespot_depth": (0.2, 0.1),
                            "flow_acc": (500, 900), "ndsm": (5, 6), "canopy_fraction": (0.3, 0.4),
                            "imperviousness": (30, 50)}.items():
        a = rng.normal(off, scale, (fh, fw))
        a[rng.random(a.shape) < 0.05] = ND
        a[: fh // 9, : fw // 7] = ND                             # a NoData block
        paths[r] = tmp / f"{r}.tif"
        write_tif(paths[r], a, 10.0, fx0, fy1)
    # DTM 5 m: a tilted plane + bumps + noise (real downstream paths and sinks), NoData patch (water)
    dw, dh = int((x1 - x0) / 5), int((y1 - y0) / 5)
    yy, xx = np.mgrid[0:dh, 0:dw]
    dtm = 0.002 * xx - 0.001 * yy + 2 * np.sin(xx / 150) * np.cos(yy / 170) + rng.normal(0, 0.3, (dh, dw)) - 3
    dtm[dh // 2: dh // 2 + 120, dw // 3: dw // 3 + 160] = ND
    paths["dtm"] = tmp / "dtm.tif"
    write_tif(paths["dtm"], dtm, 5.0, x0 + 2, y1 + 1)
    for r, res in {"air_no2": 1000.0, "air_pm25": 1000.0, "rain_annual_mm": 9000.0}.items():
        cw, ch = int(np.ceil((x1 - x0) / res)) + 1, int(np.ceil((y1 - y0) / res)) + 1
        paths[r] = tmp / f"{r}.tif"
        write_tif(paths[r], rng.uniform(5, 900, (ch, cw)), res, x0 - 250, y1 + 250)

    inp = dict(missing_inputs=[], rasters_present=sorted(paths), cells=cells, pop=pop, bld=bld, green=green,
               svc=svc, acc=acc, G=G)
    return inp, paths, tmp


@pytest.fixture
def driver_world(world, monkeypatch):
    inp, paths, tmp = world
    monkeypatch.setattr(bm, "raster_path", lambda r: paths[r])
    return dict(inp), tmp


def monolithic(inp, run_ids):
    cells = inp["cells"]
    universe = set(cells["h3_id"])
    one = {**inp, "rasters": {r: bm.zonal.read(bm.raster_path(r)) for r in inp["rasters_present"]}}
    one["pop_total_all"] = bm.population(cells, inp["pop"], inp["acc"])[0]["pop_total"]
    df, bmap = bm.compute(cells, one, universe)
    return bm.finalize(df, run_ids), bmap.sort_values("identificatie").reset_index(drop=True)


def test_cells_span_several_tiles(driver_world):
    inp, _ = driver_world
    assert len({h3.cell_to_parent(c, 5) for c in inp["cells"]["h3_id"]}) == 3


def test_tiled_equals_monolithic_and_cache(driver_world):
    inp, tmp = driver_world
    run_ids = {"buildings": "test-run"}
    mono, mono_bmap = monolithic(inp, run_ids)
    universe = set(inp["cells"]["h3_id"])
    lines = []
    tiled, bmap = bm.run_tiles(inp, inp["cells"], universe, run_ids, work=tmp / "tiles", log=lines.append)
    pd.testing.assert_frame_equal(tiled, mono, check_exact=False, rtol=1e-6)
    pd.testing.assert_frame_equal(bmap, mono_bmap)
    assert all("computed" in s for s in lines) and len(lines) == 3

    # the fixture must exercise the hard cases, otherwise equality proves little
    assert mono["pop_total"].isna().any() and (mono["pop_suppressed_squares"] > 0).any()
    assert mono["green_m2_per_capita"].notna().sum() > 20
    assert mono["svc_hospital_m"].notna().all()
    assert mono["canopy_fraction"].notna().all() and (mono["valid_pixel_frac_ndvi_mean"] < 1).any()
    assert len(bmap) > 500
    # terrain: values, NULL DEM cells, sinks and real downstream links all present in the fixture
    assert mono["dem_mean_m"].isna().any() and mono["dem_mean_m"].notna().sum() > 100
    assert (mono["missing_reason_downstream_h3_id"] == "local_sink").any() and mono["downstream_h3_id"].notna().sum() > 50
    d = mono.dropna(subset=["dem_mean_m"])
    assert (d["dem_min_m"] <= d["dem_mean_m"] + 1e-6).all()
    assert mono["dem_min_m"].isna().equals(mono["dem_mean_m"].isna())
    assert (mono["missing_reason_dem"].notna() == mono["dem_mean_m"].isna()).all()
    assert all(bm.terrain_checks(mono)[0].values())

    lines.clear()
    again, bmap2 = bm.run_tiles(inp, inp["cells"], universe, run_ids, work=tmp / "tiles", log=lines.append)
    assert all("cached" in s for s in lines)
    pd.testing.assert_frame_equal(again, tiled)
    pd.testing.assert_frame_equal(bmap2, bmap)

    # a new input run id invalidates the cache
    lines.clear()
    bm.run_tiles(inp, inp["cells"], universe, {"buildings": "other-run"}, work=tmp / "tiles", log=lines.append)
    assert all("computed" in s for s in lines)


def test_tile_inputs_cover_rings_and_mask_window(driver_world):
    """Direct check of what a tile reads: green for every k=1 ring of its cells (rings reach into other tiles), and
    for the canopy mask every building in the raster window (pixel centres can lie outside the cells' bbox)."""
    inp, _ = driver_world
    inp = {**inp, "rasters_present": ["canopy_fraction", "ndvi"]}
    cells = inp["cells"]
    edge_green, edge_bld = 0, 0
    for t in sorted({h3.cell_to_parent(c, 5) for c in cells["h3_id"]}):
        cells_t = cells[[h3.cell_to_parent(c, 5) == t for c in cells["h3_id"]]].reset_index(drop=True)
        ti = bm.tile_inputs(inp, cells_t)
        rings = cells_gdf(sorted({r for c in cells_t["h3_id"] for r in h3.grid_disk(c, 1)})).geometry.union_all()
        need = set(inp["green"].index[inp["green"].intersects(rings)])
        assert need <= set(ti["green"].index)
        bbox = box(*cells_t.total_bounds)
        edge_green += len(need - set(inp["green"].index[inp["green"].intersects(bbox)]))
        win = box(*ti["rasters"]["canopy_fraction"][1]["bounds"])
        need_b = set(inp["bld"].index[inp["bld"].intersects(win)])
        assert need_b <= set(ti["bld_mask"].index)
        edge_bld += len(need_b - set(ti["bld"].index))
    # the cases the subsets exist for really occur in this fixture
    assert edge_green > 0 and edge_bld > 0


def test_prod_main_end_to_end(driver_world, tmp_path, monkeypatch):
    """build_master.main() in prod mode on the synthetic world: tile driver, prod QA, notes, release files."""
    import json
    inp, _ = driver_world
    run_ids = {"aoi": "aoi-run", "buildings": "bld-run"}
    sample, _ = monolithic(inp, run_ids)
    sample_dir = tmp_path / "data" / "m3" / "out" / "master_table"
    sample_dir.mkdir(parents=True)
    sample.to_parquet(sample_dir / "master_table.parquet", index=False)   # stands in for the published sample

    monkeypatch.setattr(bm, "RUN_MODE", "prod")
    mono, _ = monolithic(inp, run_ids)          # prod values: D1 edge rule for green_m2_per_capita
    monkeypatch.setattr(bm, "load_vectors", lambda: dict(inp))
    monkeypatch.setattr(bm, "source_run_ids", lambda: run_ids)
    monkeypatch.setattr(bm, "ROOT", tmp_path)
    monkeypatch.setattr(bm, "DATA", tmp_path / "data" / "m3" / "prod")
    monkeypatch.setattr(bm, "OUT", tmp_path / "data" / "m3" / "prod" / "out")
    monkeypatch.setattr(sys, "argv", ["build_master.py"])
    bm.main()

    out = tmp_path / "data" / "m3" / "prod" / "out"
    qa = json.loads((out / "master_table" / "qa_report.json").read_text())
    prod = json.loads((out / "master_table" / "product.json").read_text())
    c, st = qa["checks"], qa["stats"]
    assert qa["run_mode"] == "prod" and c["status"] == "PASS" and c["covers_universe"] and c["tiles_res5"] == 3
    assert c["population_conserved"] and c["population_tiles_outside_1pct"] == {}
    assert len(st["population_pct_diff_by_tile"]) == 3
    assert "tiled_equals_monolithic" not in c                     # prod does not recompute monolithically
    gc = st["golden_tile_cross_check"]
    assert gc["cells_compared"] == 169 and gc["ndvi_mean"]["abs_diff_max"] == 0
    assert gc["pop_total"]["nan_mismatch"] == 0
    assert set(st["cells_valid_pixel_frac_lt_0_5"]) >= {"ndvi_mean", "canopy_fraction"}
    assert prod["notes"][0].startswith("Randstad prod: 169 res 9 cells")
    # D1: prod fills the edge cells that sample leaves NaN; the flag is the same in both modes
    assert st["cells_ring_partly_outside_aoi"] == 6 * 7 == int(sample["ring_partly_outside_aoi"].sum())
    assert "ring_outside_study_area" not in st["missing_reasons"]["missing_reason_green_m2_per_capita"]
    assert mono["green_m2_per_capita"].notna().sum() > sample["green_m2_per_capita"].notna().sum()
    pd.testing.assert_frame_equal(pd.read_parquet(out / "master_table" / "master_table.parquet"), mono,
                                  check_exact=False, rtol=1e-6)
    bq = json.loads((out / "building_cell_map" / "qa_report.json").read_text())
    assert bq["run_mode"] == "prod" and bq["checks"]["h3_in_master_table"]
    assert len(list((tmp_path / "data" / "m3" / "prod" / "work" / "tiles").glob("*.json"))) == 3


def test_qa_helpers():
    ids = sorted(h3.grid_disk(CENTRE, 7))
    tiles = sorted({h3.cell_to_parent(c, 5) for c in ids})
    t = pd.DataFrame({"h3_id": ids, "pop_total": np.float32(10.0),
                      "valid_pixel_frac_ndvi_mean": np.r_[np.full(10, 0.2), np.ones(len(ids) - 10)]})
    t.loc[0, "pop_total"] = np.nan                                  # an all-suppressed cell counts 0
    got = t["pop_total"].groupby(t["h3_id"].map(lambda c: h3.cell_to_parent(c, 5))).sum()
    ref = {k: float(v) for k, v in got.items()}
    ref[tiles[0]] *= 1.05                                           # one tile 5 % off
    per = bm.population_by_tile(t, {**ref, "85ffffffffffffff": 0.0})
    assert abs(per[tiles[0]]) > 1 and all(per[k] == 0 for k in tiles[1:]) and per["85ffffffffffffff"] == 0.0
    assert bm.pct_diff(1.0, 0.0) == float("inf")
    assert bm.edge_cells(t) == {"ndvi_mean": 10}
    cov = bm.coverage_checks(t.iloc[1:], set(ids) | {h3.latlng_to_cell(52.37, 4.89, 9)})
    assert not cov["covers_universe"] and cov["cells_missing"] == 2 and cov["cells_extra"] == 0


def test_sample_main_end_to_end(driver_world, tmp_path, monkeypatch):
    """Sample main() after the step 4 rewrite: monolithic table + tiled == monolithic check, sample notes."""
    import json
    inp, _ = driver_world
    whole = {**inp, "rasters": {r: bm.zonal.read(bm.raster_path(r)) for r in inp["rasters_present"]}}
    monkeypatch.setattr(bm, "load_inputs", lambda: dict(whole))
    monkeypatch.setattr(bm, "source_run_ids", lambda: {"buildings": "bld-run"})
    monkeypatch.setattr(bm, "OUT", tmp_path / "out")
    monkeypatch.setattr(sys, "argv", ["build_master.py"])
    bm.main()
    qa = json.loads((tmp_path / "out" / "master_table" / "qa_report.json").read_text())
    prod = json.loads((tmp_path / "out" / "master_table" / "product.json").read_text())
    assert qa["run_mode"] == "sample" and qa["checks"]["tiled_equals_monolithic"] and qa["checks"]["tiles_res5"] == 3
    assert prod["notes"] == bm.master_notes("sample", 0, 0) and prod["notes"][0].startswith("Golden Tile sample")


def test_green_per_capita_edge_rule_d1():
    """D1 / D5: a ring leaving the study area is NaN (ring_outside_study_area) in sample and counts the outside
    neighbours as 0 population / 0 green in prod; ring_partly_outside_aoi flags it in both modes."""
    disk = h3.grid_disk(CENTRE, 2)
    universe = set(h3.grid_disk(CENTRE, 1))                  # edge cells: the 6 neighbours of CENTRE
    cells = cells_gdf(sorted(universe)).assign(h3_id=sorted(universe))
    pop = pd.Series(10.0, index=sorted(disk))                # outside cells have people: must be ignored in prod
    green = cells_gdf(sorted(disk))                          # every cell fully green, inside and outside
    edge = next(c for c in universe if c != CENTRE)

    s = bm.green_per_capita(cells, green, pop, universe).loc[[CENTRE, edge]]
    assert s.loc[CENTRE, "green_m2_per_capita"] > 0 and not s.loc[CENTRE, "ring_partly_outside_aoi"]
    assert np.isnan(s.loc[edge, "green_m2_per_capita"])
    assert s.loc[edge, "missing_reason_green_m2_per_capita"] == "ring_outside_study_area"
    assert s.loc[edge, "ring_partly_outside_aoi"]

    p = bm.green_per_capita(cells, green, pop, universe, outside_as_zero=True).loc[[CENTRE, edge]]
    assert p.loc[CENTRE, "green_m2_per_capita"] == s.loc[CENTRE, "green_m2_per_capita"]
    inside = [c for c in h3.grid_disk(edge, 1) if c in universe]
    expected = cells_gdf(inside).geometry.union_all().area / (10.0 * len(inside))
    assert len(inside) < 7 and p.loc[edge, "green_m2_per_capita"] == pytest.approx(expected, rel=1e-5)
    assert p.loc[edge, "missing_reason_green_m2_per_capita"] is None and p.loc[edge, "ring_partly_outside_aoi"]
