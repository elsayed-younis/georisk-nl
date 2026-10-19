"""Mosaic the AHN DTM tiles (5 m) into one GeoTIFF with nodata = -9999.

The source tiles carry nodata 3.4028e38 (float32 max); merge() turns it into -9999.

Input : data/m2/bronze/ahn_dtm_5m/*.tif   (from download_ahn.py)
Output: data/m2/work/dtm_mosaic_5m.tif, data/m2/work/dtm_check.png

Run from the repo root:
    .venv\\Scripts\\python.exe src\\m2_raster\\build_dtm_mosaic.py
"""
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import rasterio
from rasterio.merge import merge
from rasterio.transform import array_bounds

from config import DATA_DIR
from raster_utils import NODATA

WORK = DATA_DIR / "work"
WORK.mkdir(parents=True, exist_ok=True)

tiles = sorted((DATA_DIR / "bronze" / "ahn_dtm_5m").glob("*.tif"))
if not tiles:
    raise SystemExit("No AHN tiles found: run download_ahn.py first")
print("tiles:", len(tiles))

srcs = [rasterio.open(f) for f in tiles]
try:
    arr, transform = merge(srcs, nodata=NODATA, dtype="float32")
    crs = srcs[0].crs
finally:
    for s in srcs:
        s.close()

dtm = arr[0]
mask = dtm == NODATA
print("shape:", dtm.shape)
print("bounds (W,S,E,N):", array_bounds(dtm.shape[0], dtm.shape[1], transform))
print("masked%:", round(float(mask.mean() * 100), 2))
print("leftover 3.4e38 values:", int((dtm > 1e30).sum()))
print("min/max:", float(dtm[~mask].min()), float(dtm[~mask].max()))

out = WORK / "dtm_mosaic_5m.tif"
with rasterio.open(
    out, "w", driver="GTiff", height=dtm.shape[0], width=dtm.shape[1],
    count=1, dtype="float32", crs=crs, transform=transform,
    nodata=NODATA, compress="deflate",
) as dst:
    dst.write(dtm, 1)
print("saved:", out)

shown = np.where(mask, np.nan, dtm)
fig, ax = plt.subplots(1, 2, figsize=(16, 7))
im = ax[0].imshow(shown, cmap="terrain", vmin=-3, vmax=12)
ax[0].set_title("DTM 5m (m)")
plt.colorbar(im, ax=ax[0], shrink=0.7)
ax[1].imshow(mask, cmap="gray_r")
ax[1].set_title("Nodata mask (black = gap)")
for a in ax:
    a.axis("off")
plt.tight_layout()
plt.savefig(WORK / "dtm_check.png", dpi=110)
print("figure:", WORK / "dtm_check.png")
