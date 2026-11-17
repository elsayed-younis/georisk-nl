"""M2-3: water_mask from Sentinel-2 SCL (class 6 = water), 10 m, EPSG:28992.

Values: 0 = land, 1 = water, 255 = nodata (uint8; exception approved by M0).
Rule: a pixel is water if SCL = 6 in at least 50% of its valid observations
(Jun-Aug 2022-2026). Valid = SCL not in 0, 1, 3, 8, 9, 10, 11.
RUN_MODE=sample -> Golden Tile only. Raw GEE tiles stay untouched in bronze.
"""
import os
import sys
import time
from pathlib import Path

import ee
import numpy as np
import rasterio

from config import BRONZE, CRS, RUN_MODE, SILVER, WORK, golden_tile
from gee_utils import download_mosaic
from raster_utils import check_raster, write_cog, write_sidecar

RES = 10
NODATA_MASK = 255
WATER_FREQ_MIN = 0.5
START, END = "2022-01-01", "2027-01-01"  # filtered to Jun-Aug below


def water_flag(img):
    scl = img.select("SCL")
    invalid = (scl.eq(0).Or(scl.eq(1)).Or(scl.eq(3)).Or(scl.eq(8))
               .Or(scl.eq(9)).Or(scl.eq(10)).Or(scl.eq(11)))
    return scl.eq(6).rename("water").updateMask(invalid.Not())


def main():
    if RUN_MODE != "sample":
        raise NotImplementedError("prod mode needs M0 approval and the VM - not built yet")
    t_start = time.time()

    ee.Initialize(project=os.getenv("GEE_PROJECT_ID"))
    bbox = golden_tile()["bbox"]
    minx, miny, maxx, maxy = bbox
    region = ee.Geometry.Rectangle([minx, miny, maxx, maxy], proj=CRS, geodesic=False)
    raw = (ee.ImageCollection("COPERNICUS/S2_SR_HARMONIZED")
           .filterBounds(region)
           .filterDate(START, END)
           .filter(ee.Filter.calendarRange(6, 8, "month")))
    n_scenes = raw.size().getInfo()
    print("scenes (Jun-Aug 2022-2026):", n_scenes)

    freq = raw.map(water_flag).mean()  # fraction of valid observations that were water
    mask = freq.gte(WATER_FREQ_MIN).toUint8().unmask(NODATA_MASK).toUint8()

    mosaic, transform = download_mosaic(
        mask, bbox, RES, BRONZE / "water_mask_sample_tiles", "water", NODATA_MASK, dtype="uint8")

    tmp = WORK / "water_mask_tmp.tif"
    with rasterio.open(
        tmp, "w", driver="GTiff", height=mosaic.shape[0], width=mosaic.shape[1], count=1,
        dtype="uint8", crs=CRS, transform=transform, nodata=NODATA_MASK,
    ) as dst:
        dst.write(mosaic, 1)

    out = SILVER / "water_mask" / "water_mask.tif"
    write_cog(tmp, out, nodata=NODATA_MASK, overview_resampling="nearest")
    tmp.unlink()
    stats = check_raster(out, dtype="uint8", nodata=NODATA_MASK, allowed={0, 1, 255})

    with rasterio.open(out) as ds:
        a = ds.read(1)
    n_valid = int((a != NODATA_MASK).sum())
    water_pct = round(100.0 * float((a == 1).sum()) / max(n_valid, 1), 2)

    write_sidecar(
        out,
        source_resolution_m=10,
        output_resolution_m=10,
        resampling_method="nearest (GEE default when reprojecting to EPSG:28992)",
        acquisition_period="2022-06-01/2026-08-31 (summers Jun-Aug)",
        processing_steps=[
            "COPERNICUS/S2_SR_HARMONIZED, months 6-8 of 2022-2026",
            f"{n_scenes} scenes over the area",
            "valid observation: SCL not in 0, 1, 3, 8, 9, 10, 11",
            "water observation: SCL = 6",
            "water if SCL = 6 in at least 50% of valid observations, else land; no valid observation -> 255",
            "exported by GEE to EPSG:28992 at 10 m in parallel windows, uint8, nodata 255, converted to COG",
        ],
        effective_resolution_note="Native 10 m; categorical (0 land, 1 water, 255 nodata), no resolution change.",
        nodata=NODATA_MASK,
    )
    print("\nOK ->", out)
    for k, v in stats.items():
        print(f"  {k}: {v}")
    print(f"  water pixels: {water_pct}% of valid pixels")
    print(f"\nTOTAL time: {time.time() - t_start:.0f} s (limit: 300 s)")


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).parent))
    main()
