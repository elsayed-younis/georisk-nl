"""AOI masking for M2 prod (design rev 2.4, decision 3 of M0's 22 Nov reply).

- fine rasters (5, 10, 30 m): NoData outside randstad_land + 500 m
- coarse rasters (air 1 km, rain 9 km): NoData where the pixel does not touch
  randstad_land (all_touched=True, no margin)

Works one window at a time (transform + shape), so the windowed mosaic writer
can call it without ever building a 1,058 M pixel array.

Sample mode does not use this module: the 12 published Golden Tile products
are not re-run. Nothing here uploads anything.

Run `python src/m2_raster/aoi_mask.py` for a check against the real AOI
(reads data/m2/work/aoi/randstad_land.parquet, downloaded by aoi_fetch.py).
"""
import sys
import time
from pathlib import Path

import numpy as np
from rasterio.features import rasterize
from rasterio.transform import Affine, from_origin
from shapely.geometry import box

sys.path.insert(0, str(Path(__file__).resolve().parent))
import config  # noqa: E402

AOI_PARQUET = config.WORK / "aoi" / "randstad_land.parquet"


def load_aoi(path=None):
    """Union of the 4 province polygons (EPSG:28992)."""
    import geopandas as gpd

    gdf = gpd.read_parquet(Path(path) if path else AOI_PARQUET)
    if gdf.crs is None or gdf.crs.to_epsg() != 28992:
        raise ValueError(f"AOI must be EPSG:28992, got {gdf.crs}")
    return gdf.geometry.union_all()


def fine_geometry(aoi, margin_m=None):
    """AOI + margin (default 500 m) for the 5, 10 and 30 m rasters."""
    m = config.PROD_AOI_MARGIN_M if margin_m is None else margin_m
    return aoi.buffer(m)


def inside_mask(geom, transform: Affine, shape, all_touched=False):
    """Boolean array (True = keep) for one raster window.

    transform: affine of the window (north-up, so a > 0 and e < 0).
    shape: (rows, cols). geom is clipped to the window first, so a small
    window never rasterizes the whole country.
    """
    rows, cols = shape
    left, top = transform.c, transform.f
    right = left + cols * transform.a
    bottom = top + rows * transform.e
    window_box = box(left, bottom, right, top)
    if not geom.intersects(window_box):
        return np.zeros(shape, dtype=bool)
    clipped = geom.intersection(window_box)
    if clipped.is_empty:
        return np.zeros(shape, dtype=bool)
    out = rasterize(
        [(clipped, 1)],
        out_shape=shape,
        transform=transform,
        fill=0,
        all_touched=all_touched,
        dtype="uint8",
    )
    return out.astype(bool)


def apply_mask(arr, inside, nodata):
    """Return a copy of arr with NoData written where inside is False.

    Existing NoData stays NoData. Zero is never used for missing data.
    """
    out = np.array(arr, copy=True)
    out[~inside] = nodata
    return out


if __name__ == "__main__":
    t0 = time.time()
    aoi = load_aoi()
    fine = fine_geometry(aoi)
    print(f"AOI area km2          : {aoi.area / 1e6:.1f}")
    print(f"AOI + 500 m area km2  : {fine.area / 1e6:.1f}")
    print(f"load + buffer         : {time.time() - t0:.1f} s")

    # fine mask over the prod bbox at 30 m, in row strips (like the real writer)
    minx, miny, maxx, maxy = config.prod_bbox()
    res, strip = 30, 500
    cols = int((maxx - minx) / res)
    rows = int((maxy - miny) / res)
    inside_px = 0
    t1 = time.time()
    for r0 in range(0, rows, strip):
        n = min(strip, rows - r0)
        tr = from_origin(minx, maxy - r0 * res, res, res)
        inside_px += int(inside_mask(fine, tr, (n, cols)).sum())
    mask_km2 = inside_px * res * res / 1e6
    ratio = mask_km2 / (fine.area / 1e6)
    print(f"fine mask 30 m        : {mask_km2:.1f} km2 in {time.time() - t1:.1f} s "
          f"(ratio to polygon area {ratio:.4f}, expect about 1.00)")
    print(f"land share of bbox    : {inside_px / (rows * cols):.3f} (design: about one third)")

    # coarse mask on a 1 km grid over the AOI bounds, all_touched=True
    bx0, by0, bx1, by1 = aoi.bounds
    gx0, gy1 = np.floor(bx0 / 1000) * 1000, np.ceil(by1 / 1000) * 1000
    c_cols = int(np.ceil((bx1 - gx0) / 1000))
    c_rows = int(np.ceil((gy1 - by0) / 1000))
    tr = from_origin(gx0, gy1, 1000, 1000)
    touched = int(inside_mask(aoi, tr, (c_rows, c_cols), all_touched=True).sum())
    centre = int(inside_mask(aoi, tr, (c_rows, c_cols), all_touched=False).sum())
    print(f"coarse 1 km pixels    : all_touched={touched}, centre-only={centre} "
          f"(all_touched must be >= centre-only)")
