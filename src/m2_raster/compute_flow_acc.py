"""D8 flow accumulation on the 5 m AHN DTM mosaic, using pysheds (RichDEM has no Windows wheel).

Steps:
  1. fill small nodata gaps (buildings etc.) with the nearest valid value;
     big gaps (canals, lakes) stay nodata, interpolating wide water would invent land
  2. pysheds: fill pits, fill depressions, resolve flats, D8 flow direction, accumulation
  3. write accumulation (in 5 m pixels) with nodata where the DTM is still empty

Input : data/m2/work/dtm_mosaic_5m.tif   (from build_dtm_mosaic.py)
Output: data/m2/work/dtm_filled_5m.tif, data/m2/work/flow_acc_5m.tif

Run from the repo root:
    .venv\\Scripts\\python.exe src\\m2_raster\\compute_flow_acc.py
"""
import numpy as np
import rasterio
from pysheds.grid import Grid
from scipy import ndimage as ndi

from config import DATA_DIR
from raster_utils import NODATA

WORK = DATA_DIR / "work"
SRC = WORK / "dtm_mosaic_5m.tif"
FILLED = WORK / "dtm_filled_5m.tif"
OUT = WORK / "flow_acc_5m.tif"

MAX_DIST_PX = 20     # only fill gaps within 20 px (100 m) of a valid pixel
MAX_GAP_PX = 4000    # ... and only gap components of at most 4000 px (= 10 ha at 5 m)


def write_tif(path, arr, transform, crs):
    with rasterio.open(
        path, "w", driver="GTiff", height=arr.shape[0], width=arr.shape[1],
        count=1, dtype="float32", crs=crs, transform=transform,
        nodata=NODATA, compress="deflate",
    ) as dst:
        dst.write(arr.astype("float32"), 1)


with rasterio.open(SRC) as src:
    dtm = src.read(1)
    transform = src.transform
    crs = src.crs

nod = dtm == NODATA
print("nodata before fill:", round(float(nod.mean() * 100), 2), "%")

# 1) fill small gaps
dist, (iy, ix) = ndi.distance_transform_edt(nod, return_indices=True)
fill = nod & (dist <= MAX_DIST_PX)

labels, n = ndi.label(nod)
sizes = ndi.sum(nod, labels, index=np.arange(1, n + 1))
small_ids = np.where(sizes <= MAX_GAP_PX)[0] + 1
fill &= np.isin(labels, small_ids)

filled = dtm.copy()
filled[fill] = dtm[iy[fill], ix[fill]]    # nearest valid value
still = filled == NODATA
print("filled:", round(float(fill.mean() * 100), 2), "% | remaining nodata:", round(float(still.mean() * 100), 2), "%")

write_tif(FILLED, filled, transform, crs)

# 2) pysheds
grid = Grid.from_raster(str(FILLED))
dem = grid.read_raster(str(FILLED))
print("nodata in pysheds:", dem.nodata)

pit_filled = grid.fill_pits(dem)
flooded = grid.fill_depressions(pit_filled)
inflated = grid.resolve_flats(flooded)
fdir = grid.flowdir(inflated, routing="d8")
acc = grid.accumulation(fdir, routing="d8")

acc = np.asarray(acc, dtype="float32")
acc[still] = NODATA
print("acc min/max:", float(acc[~still].min()), float(acc[~still].max()))
print("acc median:", float(np.median(acc[~still])))

# 3) write
write_tif(OUT, acc, transform, crs)
print("saved:", OUT)
