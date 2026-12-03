"""Raster -> H3 cell statistics with explicit pixel-inclusion rules (SCHEMA 3.1, ADR-009).

Three inclusion modes:
  weighted  every pixel the cell touches, weighted by the covered share of the pixel (exactextract);
            used for fine rasters (5 m / 10 m) where the cell holds hundreds of pixels
  center    a pixel counts only if its centre lies inside the cell (unweighted); lst_c (SCHEMA: pixel-centre)
  touched   every pixel the cell touches (all_touched=True), weighted by covered share; coarse rasters
            (1000 m, 9000 m) where a res 9 cell (~0.1 km2) is smaller than one pixel

valid_pixel_frac = valid covered area / (cell area inside the study - masked area), so NoData and
"outside raster" both lower it. NoData is never turned into 0 (ADR-008).
"""
import math

import exactextract
import numpy as np
import rasterio
import shapely
from exactextract.raster import NumPyRasterSource
from pyproj import CRS
from rasterio.coords import BoundingBox
from rasterio.windows import Window


MASKED = -1e30   # sentinel for pixels removed by an extra mask (e.g. buildings); never a data value


def pixel_window(transform, width, height, bounds, margin_px=1):
    """Window of whole pixels covering `bounds` (minx, miny, maxx, maxy) plus `margin_px`, clipped to the raster.

    Snapped to the raster's own pixel grid (floor / ceil), so a pixel keeps its value and position and every pixel
    touched by a geometry inside `bounds` is in the window; `margin_px` is a safety margin against float rounding
    on pixel edges.
    A window outside the raster is clamped to one edge pixel, which no geometry inside `bounds` touches.
    """
    t = transform
    if t.b != 0 or t.d != 0 or t.e >= 0 or abs(t.a) != abs(t.e):
        raise ValueError("north-up rasters with square pixels only")
    res = t.a
    minx, miny, maxx, maxy = bounds
    col0 = math.floor((minx - t.c) / res) - margin_px
    col1 = math.ceil((maxx - t.c) / res) + margin_px
    row0 = math.floor((t.f - maxy) / res) - margin_px
    row1 = math.ceil((t.f - miny) / res) + margin_px
    col0, row0 = min(max(col0, 0), width - 1), min(max(row0, 0), height - 1)
    col1, row1 = max(min(col1, width), col0 + 1), max(min(row1, height), row0 + 1)
    return Window(col0, row0, col1 - col0, row1 - row0)


def read(path, bounds=None, margin_px=1):
    """Band 1 + meta. With `bounds`, only the pixel window covering them (prod: one res 5 tile at a time,
    since the 5 m Randstad mosaics are ~1,058 M px and cannot be loaded whole). Meta describes what was read."""
    with rasterio.open(path) as ds:
        if bounds is None:
            arr, transform, bbox = ds.read(1), ds.transform, ds.bounds
        else:
            w = pixel_window(ds.transform, ds.width, ds.height, bounds, margin_px)
            arr, transform = ds.read(1, window=w), ds.window_transform(w)
            bbox = BoundingBox(*rasterio.windows.bounds(w, ds.transform))
        meta = {"nodata": ds.nodata, "bounds": bbox, "res": ds.res[0], "transform": transform,
                "shape": arr.shape, "crs": ds.crs}
    return arr, meta


def pixel_arrays(arr, meta, cells_gdf, extra_mask=None):
    """Per cell: values, coverage, centres, and whether a pixel is masked (e.g. building)."""
    b = meta["bounds"]
    a = arr.astype("float64")
    if extra_mask is not None:
        a = np.where(extra_mask, MASKED, a)   # masked pixels get a sentinel (distinct from NoData)
    src = NumPyRasterSource(a, b.left, b.bottom, b.right, b.top, nodata=None,
                            srs_wkt=CRS.from_user_input(meta["crs"]).to_wkt())
    df = exactextract.exact_extract(src, cells_gdf[["h3_id", "geometry"]],
                                    ["values", "coverage", "center_x", "center_y"],
                                    output="pandas", include_cols=["h3_id"])
    return df.set_index("h3_id")


def wquantile(v, w, q):
    o = np.argsort(v)
    v, w = v[o], w[o]
    cw = np.cumsum(w)
    return float(v[np.searchsorted(cw, q * cw[-1])])


def cell_stats(px, cells_gdf, nodata, pix_area, mode, stats):
    """stats: list of ('mean' | 'min' | 'max' | ('quantile', q)). Returns dict column -> array, plus frac/n."""
    n = len(cells_gdf)
    out = {s if isinstance(s, str) else f"q{int(s[1] * 100)}": np.full(n, np.nan) for s in stats}
    frac = np.zeros(n)
    ncon = np.zeros(n, dtype="int32")
    geoms = cells_gdf.set_index("h3_id").geometry
    for i, hid in enumerate(cells_gdf["h3_id"]):
        if hid not in px.index:
            continue
        r = px.loc[hid]
        v, c = np.asarray(r["values"], float), np.asarray(r["coverage"], float)
        masked = v == MASKED
        if mode == "center":
            inside = shapely.contains_xy(geoms[hid], np.asarray(r["center_x"]), np.asarray(r["center_y"]))
            v, c, masked = v[inside], np.ones(inside.sum()), masked[inside]
        valid = ~masked & (v != nodata) & ~np.isnan(v)
        expected = geoms[hid].area / pix_area   # pixels (or pixel centres) the cell should hold
        denom = expected - c[masked].sum()
        frac[i] = min(c[valid].sum() / denom, 1.0) if denom > 0 else 0.0
        ncon[i] = int(valid.sum())
        if not valid.any():
            continue
        vv, cc = v[valid], c[valid]
        for s in stats:
            if s == "mean":
                out["mean"][i] = np.average(vv, weights=cc)
            elif s == "min":
                out["min"][i] = vv.min()
            elif s == "max":
                out["max"][i] = vv.max()
            else:
                out[f"q{int(s[1] * 100)}"][i] = wquantile(vv, cc, s[1])
    return out, frac, ncon
