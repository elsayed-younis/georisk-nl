"""Terrain columns for run_terrain_flow, with exactly the rules of gold/master/master_table.

The source of truth is build_master.py (SCHEMA 3.1): dem_mean_m / dem_min_m are coverage-weighted
(zonal mode "weighted", exactextract, not all_touched), and downstream_h3_id comes with
missing_reason_downstream_h3_id (local_sink / dem_not_available). This module only wraps those
functions so the flow-path runner and the 3D preview can build the same columns from an in-memory DTM,
per res-5 tile or in one go. It does not define a second rule set.
"""

from __future__ import annotations

import sys
from collections.abc import Iterable
from pathlib import Path

import h3
import numpy as np
import pandas as pd
from rasterio.coords import BoundingBox
from rasterio.transform import Affine
from rasterio.windows import bounds as window_bounds

sys.path.insert(0, str(Path(__file__).resolve().parent))

import build_master as bm  # noqa: E402
import zonal  # noqa: E402
from m3_utils import RES as H3_RES  # noqa: E402
from m3_utils import TILE_RES, cells_gdf  # noqa: E402

NODATA = -9999.0
DEM_KEY = bm.DEM_KEY

AGGREGATION_METHODS = {
    **{c: bm.AGGREGATION[c] for c in bm.DEM_COLS},
    "downstream_h3_id": bm.AGGREGATION["downstream_h3_id"],
}


def _meta(dem: np.ndarray, transform: Affine, nodata: float) -> dict:
    h, w = dem.shape
    left, top = transform.c, transform.f
    return {"nodata": nodata, "bounds": BoundingBox(left, top + h * transform.e, left + w * transform.a, top),
            "res": abs(transform.a), "transform": transform, "shape": dem.shape, "crs": "EPSG:28992"}


def _check_cells(cells: Iterable[str]) -> list[str]:
    cells = sorted(set(cells))
    for c in cells:
        if h3.get_resolution(c) != H3_RES:
            raise ValueError(f"{c} is not an H3 res-{H3_RES} cell")
    return cells


def terrain_stats(dem: np.ndarray, transform: Affine, cells: Iterable[str], nodata: float = NODATA) -> pd.DataFrame:
    """dem_mean_m, dem_min_m, valid_pixel_frac_dem, n_contrib_dem, missing_reason_dem (build_master.dem_columns)."""
    cells = _check_cells(cells)
    g = cells_gdf(cells)
    out = bm.dem_columns(g, {bm.DEM_RASTER: (np.asarray(dem), _meta(dem, transform, nodata))})
    out = out.reset_index()
    out["missing_reason_dem"] = out["missing_reason_dem"].astype("string")
    return out


def terrain_stats_tiled(dem: np.ndarray, transform: Affine, cells: Iterable[str], tile_res: int = TILE_RES,
                        nodata: float = NODATA) -> pd.DataFrame:
    """Same as terrain_stats, but each res-5 tile reads only its own pixel window (as the prod driver does)."""
    cells = _check_cells(cells)
    by_tile: dict[str, list[str]] = {}
    for c in cells:
        by_tile.setdefault(h3.cell_to_parent(c, tile_res), []).append(c)
    h, w = dem.shape
    parts = []
    for _, tile_cells in sorted(by_tile.items()):
        win = zonal.pixel_window(transform, w, h, tuple(cells_gdf(tile_cells).total_bounds))
        r0, c0 = int(win.row_off), int(win.col_off)
        sub = dem[r0:r0 + int(win.height), c0:c0 + int(win.width)]
        left, bottom, right, top = window_bounds(win, transform)
        sub_tr = Affine(transform.a, 0, left, 0, transform.e, top)
        parts.append(terrain_stats(sub, sub_tr, tile_cells, nodata=nodata))
    return pd.concat(parts, ignore_index=True).sort_values("h3_id").reset_index(drop=True)


def downstream_h3(df: pd.DataFrame) -> tuple[pd.Series, pd.Series]:
    """(downstream_h3_id, missing_reason_downstream_h3_id), build_master.downstream."""
    return bm.downstream(df)


def build_terrain_columns(dem: np.ndarray, transform: Affine, cells: Iterable[str],
                          nodata: float = NODATA) -> pd.DataFrame:
    """All master_table terrain columns for the given cells."""
    df = terrain_stats(dem, transform, cells, nodata=nodata)
    df["downstream_h3_id"], df["missing_reason_downstream_h3_id"] = downstream_h3(df)
    return df


def qa_terrain(df: pd.DataFrame, plausible_range=(-10.0, 120.0)) -> dict:
    """build_master.terrain_checks plus coverage / range rules. Raises AssertionError on a violation."""
    assert df["h3_id"].is_unique, "h3_id not unique"
    has_val = df["dem_min_m"].notna()
    assert df.loc[has_val, "missing_reason_dem"].isna().all(), "missing_reason_dem set on a valued row"
    assert df.loc[~has_val, "missing_reason_dem"].notna().all(), "NULL dem without missing_reason_dem"
    assert df["valid_pixel_frac_dem"].between(0, 1).all(), "valid_pixel_frac_dem outside 0..1"
    assert (df.loc[has_val, "dem_min_m"] <= df.loc[has_val, "dem_mean_m"] + 1e-4).all(), "min > mean"
    has_ds = df["downstream_h3_id"].notna()
    assert (has_ds ^ df["missing_reason_downstream_h3_id"].notna()).all(), "downstream and its reason disagree"
    lo, hi = plausible_range
    vals = df.loc[has_val, "dem_mean_m"]
    assert vals.empty or (vals.min() >= lo and vals.max() <= hi), f"dem outside {plausible_range}"
    checks, stats = bm.terrain_checks(df)
    assert all(checks.values()), checks
    return {"status": "PASS", "rows": len(df), **checks, **stats,
            "valid_pixel_frac_dem_mean": round(float(df["valid_pixel_frac_dem"].mean()), 4)}
