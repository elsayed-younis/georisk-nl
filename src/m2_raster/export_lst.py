"""M2-2: Land Surface Temperature (deg C) from Landsat 8/9 Collection 2 Level 2 (GEE).

Delivered on a 30 m grid (TIRS measures at 100 m), EPSG:28992.
Summer (Jun-Aug) median of 2022-2026. LST = ST_B10 * 0.00341802 + 149.0 - 273.15.
Cloud mask from QA_PIXEL: bit 3 (cloud) and bit 4 (cloud shadow), plus bit 0 (fill).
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

RES = 30
START, END = "2022-01-01", "2027-01-01"  # filtered to Jun-Aug below


def mask_clouds(img):
    qa = img.select("QA_PIXEL")
    bad = (qa.bitwiseAnd(1 << 0).neq(0)      # fill (no data)
           .Or(qa.bitwiseAnd(1 << 3).neq(0))  # cloud
           .Or(qa.bitwiseAnd(1 << 4).neq(0))) # cloud shadow
    return img.updateMask(bad.Not())


def to_celsius(img):
    return img.select("ST_B10").multiply(0.00341802).add(149.0).subtract(273.15).rename("lst_c")


def main():
    if RUN_MODE != "sample":
        raise NotImplementedError("prod mode needs M0 approval and the VM - not built yet")
    t_start = time.time()

    ee.Initialize(project=os.getenv("GEE_PROJECT_ID"))
    bbox = golden_tile()["bbox"]
    minx, miny, maxx, maxy = bbox
    region = ee.Geometry.Rectangle([minx, miny, maxx, maxy], proj=CRS, geodesic=False)
    raw = (ee.ImageCollection("LANDSAT/LC08/C02/T1_L2")
           .merge(ee.ImageCollection("LANDSAT/LC09/C02/T1_L2"))
           .filterBounds(region)
           .filterDate(START, END)
           .filter(ee.Filter.calendarRange(6, 8, "month")))
    n_scenes = raw.size().getInfo()
    print("scenes (Landsat 8+9, Jun-Aug 2022-2026):", n_scenes)

    lst = (raw.map(mask_clouds)
           .map(to_celsius)
           .median()
           .toFloat()
           .unmask(NODATA))

    mosaic, transform = download_mosaic(
        lst, bbox, RES, BRONZE / "lst_sample_tiles", "lst", NODATA)

    tmp = WORK / "lst_tmp.tif"
    with rasterio.open(
        tmp, "w", driver="GTiff", height=mosaic.shape[0], width=mosaic.shape[1], count=1,
        dtype="float32", crs=CRS, transform=transform, nodata=NODATA,
    ) as dst:
        dst.write(mosaic, 1)

    out = SILVER / "lst_c" / "lst_c.tif"
    write_cog(tmp, out)
    tmp.unlink()
    stats = check_raster(out, vmin=-10, vmax=60)

    write_sidecar(
        out,
        source_resolution_m=100,
        output_resolution_m=30,
        resampling_method="nearest (GEE default); the 30 m ST product is already resampled from 100 m TIRS by USGS",
        acquisition_period="2022-06-01/2026-08-31 (summers Jun-Aug)",
        processing_steps=[
            "LANDSAT/LC08/C02/T1_L2 + LANDSAT/LC09/C02/T1_L2, months 6-8 of 2022-2026",
            f"{n_scenes} scenes over the area",
            "cloud mask from QA_PIXEL: bit 3 (cloud), bit 4 (cloud shadow), bit 0 (fill)",
            "LST_C = ST_B10 * 0.00341802 + 149.0 - 273.15",
            "per-pixel median over all valid observations",
            "exported by GEE to EPSG:28992 at 30 m, nodata -9999, converted to COG",
        ],
        effective_resolution_note=(
            "TIRS thermal sensor native resolution is 100 m; delivered on a 30 m grid. "
            "Real spatial detail is about 100 m, not 30 m."
        ),
    )
    print("\nOK ->", out)
    for k, v in stats.items():
        print(f"  {k}: {v}")
    print(f"\nTOTAL time: {time.time() - t_start:.0f} s (limit: 300 s)")


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).parent))
    main()
