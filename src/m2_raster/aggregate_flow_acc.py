"""Aggregate flow accumulation from the 5 m grid to the 10 m team grid.

- crop the 5 m raster (which has a 1 km buffer) to the team grid
- aggregate each 2x2 block with MAX (MEAN would weaken the main drainage channels)
- convert pixel counts to m2 (one 5 m pixel = 25 m2)

The team grid is taken from the NDVI export (the grid every GEE layer shares).

Input : data/m2/work/flow_acc_5m.tif, data/m2/bronze/ndvi_raw.tif
Output: data/m2/work/flow_accumulation_10m.tif

Run from the repo root:
    .venv\\Scripts\\python.exe src\\m2_raster\\aggregate_flow_acc.py
"""
import sys

import numpy as np
import rasterio
from rasterio.windows import Window

from config import DATA_DIR
from raster_utils import NODATA, aggregate_max_2x2, check_raster

WORK = DATA_DIR / "work"
SRC = WORK / "flow_acc_5m.tif"
REF = DATA_DIR / "bronze" / "ndvi_raw.tif"
DST = WORK / "flow_accumulation_10m.tif"

SRC_RES = 5          # metres
PIXEL_AREA_M2 = 25.0

with rasterio.open(REF) as ref:
    ref_transform = ref.transform
    ref_shape = (ref.height, ref.width)
    ref_crs = ref.crs
    ref_bounds = tuple(ref.bounds)

with rasterio.open(SRC) as src:
    # position of the reference grid inside the 5 m grid
    col_off = int(round((ref_transform.c - src.transform.c) / SRC_RES))
    row_off = int(round((src.transform.f - ref_transform.f) / SRC_RES))
    h, w = ref_shape[0] * 2, ref_shape[1] * 2
    print("offsets (col,row):", col_off, row_off, "| window:", w, "x", h)
    assert col_off >= 0 and row_off >= 0
    assert col_off + w <= src.width and row_off + h <= src.height
    a = src.read(1, window=Window(col_off, row_off, w, h))

out = aggregate_max_2x2(a, factor=PIXEL_AREA_M2)

nod = out == NODATA
print("shape:", out.shape, "| nodata%:", round(float(nod.mean() * 100), 2))
print("min/max (m2):", float(out[~nod].min()), float(out[~nod].max()))
print("median (m2):", float(np.median(out[~nod])))

with rasterio.open(
    DST, "w", driver="GTiff", height=out.shape[0], width=out.shape[1],
    count=1, dtype="float32", crs=ref_crs, transform=ref_transform,
    nodata=NODATA, compress="deflate",
) as dst:
    dst.write(out, 1)

with rasterio.open(DST) as chk:
    print("same transform as reference:", chk.transform == ref_transform)
problems = check_raster(DST, ref_shape, ref_bounds)
print("problems:", problems or "none")
print("saved:", DST)
if problems:
    sys.exit(1)
