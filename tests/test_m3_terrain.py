"""Terrain columns: dem_min statistic, downstream_h3_id rules (neighbour, strictly lower, ties, NULLs, edge) and the
QA that guards them (neighbour in table, no cycles)."""
import sys
from pathlib import Path

import h3
import numpy as np
import pandas as pd
from affine import Affine
from rasterio.coords import BoundingBox
from shapely.geometry import box

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src" / "m3_fusion"))
import build_master as bm  # noqa: E402
import zonal  # noqa: E402

ND = -9999.0
C = "89196908867ffff"          # Golden Tile cell


def table(z):
    """Table of cells -> dem_min_m (dem_mean_m = dem_min_m + 1), sorted like finalize() sorts it."""
    ids = sorted(z)
    t = pd.DataFrame({"h3_id": ids, "dem_min_m": np.array([z[i] for i in ids], dtype="float32")})
    t["dem_mean_m"] = t["dem_min_m"] + 1
    t["downstream_h3_id"], t["missing_reason_downstream_h3_id"] = bm.downstream(t)
    return t.set_index("h3_id")


def ring(c):
    return sorted(n for n in h3.grid_disk(c, 1) if n != c)


def test_zonal_min():
    import geopandas as gpd
    a = np.array([[4, -2], [ND, 7]], dtype="float32")
    m = {"nodata": ND, "bounds": BoundingBox(0, 0, 10, 10), "res": 5.0,
         "transform": Affine(5, 0, 0, 0, -5, 10), "shape": a.shape, "crs": "EPSG:28992"}
    c = gpd.GeoDataFrame({"h3_id": ["c0"]}, geometry=[box(0, 0, 10, 10)], crs=28992)
    v, frac, n = zonal.cell_stats(zonal.pixel_arrays(a, m, c), c, ND, 25.0, "weighted", ["min", "mean"])
    assert v["min"][0] == -2 and np.isclose(v["mean"][0], 3.0) and n[0] == 3   # NoData is not a minimum


def test_lowest_neighbour_strictly_lower():
    nb = ring(C)
    t = table({C: 0.0, **{n: 1.0 + i for i, n in enumerate(nb)}} | {nb[3]: -2.0, nb[4]: -1.0})
    assert t.loc[C, "downstream_h3_id"] == nb[3]
    assert t.loc[nb[3], "missing_reason_downstream_h3_id"] == "local_sink"   # lowest of all -> sink


def test_sink_when_no_neighbour_is_lower_and_equal_is_not_lower():
    nb = ring(C)
    t = table({C: 0.0, **{n: 0.0 for n in nb}})                  # flat: equal is not lower
    assert pd.isna(t.loc[C, "downstream_h3_id"]) and t.loc[C, "missing_reason_downstream_h3_id"] == "local_sink"


def test_tie_goes_to_smallest_id():
    nb = ring(C)
    t = table({C: 5.0, **{n: 9.0 for n in nb}} | {nb[5]: 1.0, nb[2]: 1.0})
    assert t.loc[C, "downstream_h3_id"] == min(nb[2], nb[5])


def test_null_own_dem_and_null_or_missing_neighbours():
    nb = ring(C)
    t = table({C: np.nan, nb[0]: 3.0})
    assert pd.isna(t.loc[C, "downstream_h3_id"]) and t.loc[C, "missing_reason_downstream_h3_id"] == "dem_not_available"
    # nb[0]'s lowest neighbour would be C, but C has no DEM; nb[0]'s other neighbours are not in the table
    assert t.loc[nb[0], "missing_reason_downstream_h3_id"] == "local_sink"
    t2 = table({C: 3.0, nb[0]: np.nan, nb[1]: 2.0})
    assert t2.loc[C, "downstream_h3_id"] == nb[1]


def test_real_disk_neighbour_in_table_and_no_cycles():
    rng = np.random.default_rng(1)
    ids = sorted(h3.grid_disk(C, 10))
    z = {i: float(v) for i, v in zip(ids, rng.normal(0, 1, len(ids)).round(1))}     # many ties
    for i in ids[::17]:
        z[i] = np.nan
    t = table(z).reset_index()
    ok, stats = bm.terrain_checks(t)
    assert all(ok.values()), ok
    assert t["downstream_h3_id"].notna().sum() > 100 and stats["downstream_sink_pct"] > 0
    assert stats["dem_null_pct"] > 0 and stats["downstream_longest_path_cells"] >= 2


def test_qa_catches_cycle_and_non_neighbour():
    nb = ring(C)
    t = pd.DataFrame({"h3_id": [C, nb[0]], "dem_min_m": [1.0, 1.0], "dem_mean_m": [1.0, 1.0],
                      "downstream_h3_id": pd.array([nb[0], C], dtype="string"),
                      "missing_reason_downstream_h3_id": pd.array([None, None], dtype="string")})
    ok, _ = bm.terrain_checks(t)
    assert not ok["downstream_cycle_free"] and not ok["downstream_strictly_lower"]
    far = h3.grid_ring(C, 3)[0]
    t = pd.DataFrame({"h3_id": [C, far], "dem_min_m": [2.0, 1.0], "dem_mean_m": [2.0, 1.0],
                      "downstream_h3_id": pd.array([far, None], dtype="string"),
                      "missing_reason_downstream_h3_id": pd.array([None, "local_sink"], dtype="string")})
    ok, _ = bm.terrain_checks(t)
    assert not ok["downstream_is_neighbour_in_table"] and ok["downstream_cycle_free"]
