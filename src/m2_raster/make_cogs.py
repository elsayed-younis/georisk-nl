"""Unify the 5 M2 layers and write them as validated Cloud Optimized GeoTIFFs in silver.

For every layer:
  1. read the raw raster, turn NaN/inf/old-nodata into -9999, force float32
  2. write a cleaned GeoTIFF in data/m2/work/
  3. convert to COG (deflate, average overviews) in data/m2/silver/
  4. validate: COG structure + CRS, nodata, dtype, shape, bounds

No clipping or winsorizing is applied: outliers are documented, the analytic
decision belongs to M4.

Run from the repo root:
    .venv\\Scripts\\python.exe src\\m2_raster\\make_cogs.py
"""
import math
import sys

import geopandas as gpd
import numpy as np
import rasterio
from rio_cogeo.cogeo import cog_translate, cog_validate
from rio_cogeo.profiles import cog_profiles

from config import AOI_PATH, DATA_DIR, OUT_DIR
from raster_utils import NODATA, check_raster

RES = 10
BRONZE = DATA_DIR / "bronze"
WORK = DATA_DIR / "work"
WORK.mkdir(parents=True, exist_ok=True)

LAYERS = {
    "ndvi": BRONZE / "ndvi_raw.tif",
    "lst": BRONZE / "lst_raw.tif",
    "soil_moisture": BRONZE / "soil_moisture_raw.tif",
    "night_lights": BRONZE / "night_lights_raw.tif",
    "flow_accumulation": WORK / "flow_accumulation_10m.tif",
}

# Team grid: AOI bbox snapped outward to the 10 m grid
minx, miny, maxx, maxy = gpd.read_file(AOI_PATH).total_bounds
EXPECTED_BOUNDS = (
    math.floor(minx / RES) * RES,
    math.floor(miny / RES) * RES,
    math.ceil(maxx / RES) * RES,
    math.ceil(maxy / RES) * RES,
)
EXPECTED_SHAPE = (
    int((EXPECTED_BOUNDS[3] - EXPECTED_BOUNDS[1]) // RES),
    int((EXPECTED_BOUNDS[2] - EXPECTED_BOUNDS[0]) // RES),
)
print("Expected bounds:", EXPECTED_BOUNDS, "| shape (rows, cols):", EXPECTED_SHAPE)

failed = []
for name, path in LAYERS.items():
    with rasterio.open(path) as src:
        a = src.read(1).astype("float32")
        old_nodata = src.nodata
        profile = src.profile.copy()

    bad = ~np.isfinite(a)
    if old_nodata is not None and np.isfinite(old_nodata):
        bad |= a == old_nodata
    assert not (a[~bad] == NODATA).any(), f"{name}: a real value equals the nodata value"
    a[bad] = NODATA

    clean = WORK / f"{name}_clean.tif"
    profile.update(driver="GTiff", dtype="float32", nodata=NODATA, count=1, compress="deflate")
    with rasterio.open(clean, "w", **profile) as dst:
        dst.write(a, 1)

    out = OUT_DIR / f"{name}.tif"
    cog_translate(
        str(clean), str(out), cog_profiles.get("deflate"),
        nodata=NODATA, overview_resampling="average",
        web_optimized=False, in_memory=False, quiet=True,
    )

    is_cog, errors, warnings = cog_validate(str(out))
    problems = check_raster(out, EXPECTED_SHAPE, EXPECTED_BOUNDS)
    with rasterio.open(out) as c:
        v = c.read(1, masked=True)
        nodata_pct = float(np.ma.getmaskarray(v).mean() * 100)
        vmin, vmax = float(v.min()), float(v.max())

    status = "OK" if (is_cog and not problems) else "FAILED"
    print(f"\n== {name}.tif | {status} | valid COG: {is_cog} | {out.stat().st_size / 1e6:.2f} MB")
    print(f"   problems: {problems or 'none'} | nodata%: {nodata_pct:.2f} | min/max: {vmin:.3f} / {vmax:.3f}")
    if errors or warnings:
        print("   cog errors:", errors, "| warnings:", warnings)
    if status == "FAILED":
        failed.append(name)

if failed:
    print("\nFAILED layers:", failed)
    sys.exit(1)
print("\nAll layers OK.")
