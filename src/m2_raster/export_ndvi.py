"""M2-1: NDVI from Sentinel-2 SR Harmonized (GEE), 10 m, EPSG:28992.

Summer (Jun-Aug) median of 2022-2026, clouds masked with SCL (3, 8, 9, 10, 11).
RUN_MODE=sample -> Golden Tile only. Raw GEE tiles stay untouched in bronze.
"""
import os
import sys
import time
from pathlib import Path

import ee
import rasterio

from config import BRONZE, CRS, NODATA, RUN_MODE, SILVER, WORK, golden_tile
from gee_utils import download_mosaic
from raster_utils import check_raster, write_cog, write_sidecar

RES = 10
START, END = "2022-01-01", "2027-01-01"  # filtered to Jun-Aug below


def mask_scl(img):
    scl = img.select("SCL")
    bad = scl.eq(3).Or(scl.eq(8)).Or(scl.eq(9)).Or(scl.eq(10)).Or(scl.eq(11))
    return img.updateMask(bad.Not())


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

    ndvi = (raw.map(mask_scl)
            .map(lambda i: i.normalizedDifference(["B8", "B4"]).rename("ndvi"))
            .median()
            .toFloat()
            .unmask(NODATA))

    mosaic, transform = download_mosaic(
        ndvi, bbox, RES, BRONZE / "ndvi_sample_tiles", "ndvi", NODATA)

    tmp = WORK / "ndvi_tmp.tif"
    with rasterio.open(
        tmp, "w", driver="GTiff", height=mosaic.shape[0], width=mosaic.shape[1], count=1,
        dtype="float32", crs=CRS, transform=transform, nodata=NODATA,
    ) as dst:
        dst.write(mosaic, 1)

    out = SILVER / "ndvi" / "ndvi.tif"
    write_cog(tmp, out)
    tmp.unlink()
    stats = check_raster(out, vmin=-1, vmax=1)

    write_sidecar(
        out,
        source_resolution_m=10,
        output_resolution_m=10,
        resampling_method="nearest (GEE default when reprojecting to EPSG:28992)",
        acquisition_period="2022-06-01/2026-08-31 (summers Jun-Aug)",
        processing_steps=[
            "COPERNICUS/S2_SR_HARMONIZED, months 6-8 of 2022-2026",
            f"{n_scenes} scenes over the area",
            "cloud mask: SCL classes 3, 8, 9, 10, 11 removed",
            "NDVI = (B8 - B4) / (B8 + B4)",
            "per-pixel median over all valid observations",
            "exported by GEE to EPSG:28992 at 10 m in parallel windows, mosaicked locally, nodata -9999, converted to COG",
        ],
        effective_resolution_note="Native 10 m; no resolution change.",
    )
    print("\nOK ->", out)
    for k, v in stats.items():
        print(f"  {k}: {v}")
    print(f"\nTOTAL time: {time.time() - t_start:.0f} s (limit: 300 s)")


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).parent))
    main()
