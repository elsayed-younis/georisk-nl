"""Visual + numeric check of the 5 m flow accumulation (diagnostic).

Input : data/m2/work/flow_acc_5m.tif
Output: data/m2/work/flow_acc_check.png

Run from the repo root:
    .venv\\Scripts\\python.exe src\\m2_raster\\check_flow_acc.py
"""
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import rasterio

from config import DATA_DIR
from raster_utils import NODATA

WORK = DATA_DIR / "work"
with rasterio.open(WORK / "flow_acc_5m.tif") as src:
    a = src.read(1)

valid = a != NODATA
shown = np.where(valid, np.log10(np.clip(a, 1, None)), np.nan)

for t in (10, 100, 1000, 10000, 100000):
    print(f"pixels with acc >= {t}:", int((a[valid] >= t).sum()))

fig, ax = plt.subplots(1, 2, figsize=(16, 7))
im = ax[0].imshow(shown, cmap="viridis", vmin=0, vmax=5)
ax[0].set_title("log10(flow accumulation)")
plt.colorbar(im, ax=ax[0], shrink=0.7)
ax[1].imshow(shown[1200:2000, 1200:2200], cmap="viridis", vmin=0, vmax=5)
ax[1].set_title("zoom: city center")
for x in ax:
    x.axis("off")
plt.tight_layout()
plt.savefig(WORK / "flow_acc_check.png", dpi=110)
print("figure:", WORK / "flow_acc_check.png")
