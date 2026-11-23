"""M2-2: Land Surface Temperature (deg C) from Landsat 8/9 Collection 2 Level 2 (GEE).

Delivered on a 30 m grid (TIRS measures at 100 m), EPSG:28992.
Summer (Jun-Aug) median of 2022-2026. LST = ST_B10 * 0.00341802 + 149.0 - 273.15.
Cloud mask from QA_PIXEL: bit 3 (cloud) and bit 4 (cloud shadow), plus bit 0 (fill).
Pixels outside the SCHEMA plausible range (config.LST_VALID_RANGE_C: sample [-10, 60], prod [-10, 70]) C are set to NoData and counted
(data/m2/work/lst_qa_notes.json + sidecar). They are NOT clipped.
RUN_MODE=sample -> Golden Tile only. Raw GEE tiles stay untouched in bronze.
"""
import json
import os
import sys
import time
from pathlib import Path

import ee
import numpy as np
import rasterio

from config import (BRONZE, CRS, LST_VALID_RANGE_C, NODATA, RUN_MODE, SILVER, WORK,
                    golden_tile)
from gee_utils import download_mosaic
from raster_utils import check_raster, write_cog, write_sidecar

RES = 30
START, END = "2022-01-01", "2027-01-01"  # filtered to Jun-Aug below
LST_MIN, LST_MAX = LST_VALID_RANGE_C           # SCHEMA.md section 2.1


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

    # ---- plausible-range check: out-of-range -> NoData (never clipped) ----
    valid = mosaic != NODATA
    bad = valid & ((mosaic < LST_MIN) | (mosaic > LST_MAX))
    n_bad = int(bad.sum())
    notes = {
        "plausible_range_c": [LST_MIN, LST_MAX],
        "valid_pixels_before": int(valid.sum()),
        "pixels_out_of_range_set_to_nodata": n_bad,
    }
    if n_bad:
        vals = mosaic[bad]
        r, c = np.unravel_index(np.argmax(np.where(bad, mosaic, -np.inf)), mosaic.shape)
        x, y = transform * (c + 0.5, r + 0.5)
        notes.update(
            out_of_range_min=float(vals.min()),
            out_of_range_max=float(vals.max()),
            max_value_location_rd=[float(x), float(y)],
        )
        mosaic = np.where(bad, np.float32(NODATA), mosaic).astype("float32")
    (WORK / "lst_qa_notes.json").write_text(json.dumps(notes, indent=2), encoding="utf-8")
    print(f"pixels outside [{LST_MIN}, {LST_MAX}] set to NoData: {n_bad}")

    tmp = WORK / "lst_tmp.tif"
    with rasterio.open(
        tmp, "w", driver="GTiff", height=mosaic.shape[0], width=mosaic.shape[1], count=1,
        dtype="float32", crs=CRS, transform=transform, nodata=NODATA,
    ) as dst:
        dst.write(mosaic, 1)

    out = SILVER / "lst_c" / "lst_c.tif"
    write_cog(tmp, out)
    tmp.unlink()
    stats = check_raster(out, vmin=LST_MIN, vmax=LST_MAX)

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
            f"{n_bad} pixels outside the SCHEMA range [{LST_MIN}, {LST_MAX}] C set to NoData (not clipped)",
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
