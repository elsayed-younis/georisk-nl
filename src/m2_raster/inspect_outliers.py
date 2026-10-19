"""Print percentiles of every M2 layer to spot outliers (diagnostic).

Nothing is clipped: outliers are documented and the analytic decision belongs to M4.

Run from the repo root:
    .venv\\Scripts\\python.exe src\\m2_raster\\inspect_outliers.py
"""
import numpy as np
import rasterio

from config import DATA_DIR

BRONZE = DATA_DIR / "bronze"
WORK = DATA_DIR / "work"

LAYERS = {
    "ndvi": BRONZE / "ndvi_raw.tif",
    "lst": BRONZE / "lst_raw.tif",
    "soil_moisture": BRONZE / "soil_moisture_raw.tif",
    "night_lights": BRONZE / "night_lights_raw.tif",
    "flow_accumulation": WORK / "flow_accumulation_10m.tif",
}

PCTS = [0, 0.1, 1, 5, 25, 50, 75, 95, 99, 99.9, 100]
for name, path in LAYERS.items():
    with rasterio.open(path) as src:
        a = src.read(1).astype("float64")
        nod = src.nodata
    bad = ~np.isfinite(a)
    if nod is not None and np.isfinite(nod):
        bad |= a == nod
    v = a[~bad]
    print(f"\n== {name} | file nodata: {nod} | invalid px: {int(bad.sum())} | NaN/inf: {int((~np.isfinite(a)).sum())}")
    q = np.percentile(v, PCTS)
    print("  ".join(f"p{x}={y:.3f}" for x, y in zip(PCTS, q)))
