"""M2-4: rain_annual_mm and rain_max_daily_mm from ERA5-Land daily (GEE), EPSG:28992.

CHIRPS cannot be used: it covers 50S-50N only and the Netherlands is at ~52N
(the script prints a coverage check). ERA5-Land is the alternative listed in the
engineering spec. Native grid ~9 km (0.1 deg), delivered on a 9000 m grid.
- rain_annual_mm     : mean annual precipitation (mm/year), complete years 2022-2025
- rain_max_daily_mm  : 95th percentile of wet-day (>= 1 mm) daily precipitation (mm), same years
RUN_MODE=sample -> Golden Tile only. Raw GEE tiles stay untouched in bronze.
"""
import math
import os
import sys
import time
from pathlib import Path

import ee
import rasterio

from config import BRONZE, CRS, NODATA, RUN_MODE, SILVER, WORK, golden_tile
from gee_utils import download_mosaic
from raster_utils import check_raster, write_cog, write_sidecar

RES = 9000
Y0, Y1 = 2022, 2025  # complete calendar years (2026 is not finished yet)
WET_DAY_MM = 1.0
DATASET = "ECMWF/ERA5_LAND/DAILY_AGGR"  # band total_precipitation_sum is in metres of water


def coarse_bbox(bbox, res):
    """Extend bbox (same top-left corner) so that it is an exact multiple of res."""
    minx, miny, maxx, maxy = bbox
    w = math.ceil((maxx - minx) / res)
    h = math.ceil((maxy - miny) / res)
    return (minx, maxy - h * res, minx + w * res, maxy)


def export_one(image, name, bbox, n_years, vmax, steps, note):
    mosaic, transform = download_mosaic(
        image.toFloat().unmask(NODATA), bbox, RES, BRONZE / f"{name}_sample_tiles", name,
        NODATA, workers=1)
    tmp = WORK / f"{name}_tmp.tif"
    with rasterio.open(
        tmp, "w", driver="GTiff", height=mosaic.shape[0], width=mosaic.shape[1], count=1,
        dtype="float32", crs=CRS, transform=transform, nodata=NODATA,
    ) as dst:
        dst.write(mosaic, 1)
    out = SILVER / name / f"{name}.tif"
    write_cog(tmp, out)
    tmp.unlink()
    stats = check_raster(out, vmin=0, vmax=vmax)
    write_sidecar(
        out,
        source_resolution_m=9000,
        output_resolution_m=9000,
        resampling_method="nearest (GEE default when reprojecting ERA5-Land 0.1 deg to EPSG:28992)",
        acquisition_period=f"{Y0}-01-01/{Y1}-12-31 ({n_years} complete calendar years)",
        processing_steps=steps,
        effective_resolution_note=note,
    )
    with rasterio.open(out) as ds:
        values = ds.read(1).round(1).tolist()
    print(f"\nOK -> {out}")
    for k, v in stats.items():
        print(f"  {k}: {v}")
    print("  values (mm):")
    for row in values:
        print("   ", row)


def main():
    if RUN_MODE != "sample":
        raise NotImplementedError("prod mode needs M0 approval and the VM - not built yet")
    t_start = time.time()

    ee.Initialize(project=os.getenv("GEE_PROJECT_ID"))

    # coverage check: CHIRPS at Utrecht (expected: None = no data)
    pt = ee.Geometry.Point([5.1214, 52.0907])
    chirps = (ee.ImageCollection("UCSB-CHG/CHIRPS/DAILY")
              .filterDate("2024-07-01", "2024-07-08").first())
    print("CHIRPS value at Utrecht (None = outside coverage):",
          chirps.reduceRegion(ee.Reducer.first(), pt, 5000).getInfo())

    bbox = coarse_bbox(golden_tile()["bbox"], RES)
    print("coarse bbox (9000 m grid):", bbox)

    col = (ee.ImageCollection(DATASET)
           .filterDate(f"{Y0}-01-01", f"{Y1 + 1}-01-01")
           .select("total_precipitation_sum")
           .map(lambda i: i.multiply(1000).rename("precipitation")))  # m -> mm
    n_days = col.size().getInfo()
    n_years = Y1 - Y0 + 1
    print(f"ERA5-Land daily images {Y0}-{Y1}:", n_days)

    note = (
        "ERA5-Land native grid is about 9 km (0.1 deg); delivered on a 9000 m grid. "
        "Pixel is much larger than an H3 res 9 cell, use all_touched=True in zonal statistics. "
        "Not CHIRPS: CHIRPS does not cover the Netherlands (it ends at 50 N)."
    )
    annual = col.sum().divide(n_years).rename("rain_annual_mm")
    export_one(
        annual, "rain_annual_mm", bbox, n_years, vmax=3000,
        steps=[
            f"{DATASET}, band total_precipitation_sum (m of water) x 1000 = mm/day",
            f"{n_days} daily images, complete years {Y0}-{Y1}",
            f"sum over all days divided by {n_years} years = mean annual precipitation (mm/year)",
            "exported by GEE to EPSG:28992 on a 9000 m grid, nodata -9999, converted to COG",
        ],
        note=note,
    )

    wet = col.map(lambda i: i.updateMask(i.gte(WET_DAY_MM)))
    p95 = wet.reduce(ee.Reducer.percentile([95])).rename("rain_max_daily_mm")
    export_one(
        p95, "rain_max_daily_mm", bbox, n_years, vmax=300,
        steps=[
            f"{DATASET}, band total_precipitation_sum (m of water) x 1000 = mm/day",
            f"{n_days} daily images, complete years {Y0}-{Y1}",
            f"wet days only (>= {WET_DAY_MM} mm), 95th percentile per pixel (mm)",
            "exported by GEE to EPSG:28992 on a 9000 m grid, nodata -9999, converted to COG",
        ],
        note=note,
    )
    print(f"\nTOTAL time: {time.time() - t_start:.0f} s (limit: 300 s)")


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).parent))
    main()
