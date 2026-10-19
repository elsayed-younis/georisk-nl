"""Shared helpers for the M2 raster pipeline.

Kept free of side effects (no config import, no folder creation) so tests can import it safely.
"""
import numpy as np
import rasterio

NODATA = -9999.0
TARGET_EPSG = 28992


def check_raster(path, expected_shape, expected_bounds, nodata=NODATA):
    """Validate a raster against the team contract.

    Returns a list of problem names (empty list = all good):
    "CRS", "nodata", "dtype", "shape", "bounds".
    """
    problems = []
    with rasterio.open(path) as c:
        if c.crs is None or c.crs.to_epsg() != TARGET_EPSG:
            problems.append("CRS")
        if c.nodata != nodata:
            problems.append("nodata")
        if c.dtypes[0] != "float32":
            problems.append("dtype")
        if (c.height, c.width) != tuple(expected_shape):
            problems.append("shape")
        if tuple(c.bounds) != tuple(expected_bounds):
            problems.append("bounds")
    return problems


def aggregate_max_2x2(a, factor=25.0, nodata=NODATA):
    """Aggregate a 2x2 block to one cell using the MAX, then multiply by `factor`.

    Used for flow accumulation: 5 m -> 10 m grid, and pixel counts -> m2
    (one 5 m pixel = 25 m2). MAX is used because MEAN would weaken the main
    drainage channels.

    Assumes valid values are >= 0 (true for flow accumulation).
    A block with no valid pixel stays `nodata`.
    """
    h, w = a.shape
    valid = a != nodata
    blocks = np.where(valid, a, -1).reshape(h // 2, 2, w // 2, 2)
    mx = blocks.max(axis=(1, 3))
    return np.where(mx >= 0, mx * factor, nodata).astype("float32")
