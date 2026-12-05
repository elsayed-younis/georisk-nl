"""M2 prod: rain_annual_mm (and optionally rain_max_daily_mm) from ERA5-Land daily (GEE).

Exports over coarse_bbox(prod_bbox(), 9000) in EPSG:28992, keeps raw GEE tiles in bronze,
masks pixels that do not touch randstad_land (all_touched=True) to NoData (-9999), and
writes COG + sidecar + qa_report.json under data/m2/work/prod_products/<name>/.

Usage:
  .venv\\Scripts\\python.exe src\\m2_raster\\export_rain_prod.py
  .venv\\Scripts\\python.exe src\\m2_raster\\export_rain_prod.py --only rain_annual_mm rain_max_daily_mm
"""
import argparse
import json
import os
import sys
import time
from pathlib import Path

import ee
import rasterio

sys.path.insert(0, str(Path(__file__).resolve().parent))
from aoi_mask import load_aoi  # noqa: E402
from config import BRONZE, CRS, NODATA, WORK, prod_bbox  # noqa: E402
from export_rain import DATASET, RES, WET_DAY_MM, Y0, Y1, coarse_bbox  # noqa: E402
from gee_utils import download_mosaic  # noqa: E402
from prod_common import mask_tif_to_cog, write_prod_qa  # noqa: E402
from raster_utils import check_raster, write_sidecar  # noqa: E402

NOTE = (
    "ERA5-Land native grid is about 9 km (0.1 deg); delivered on a 9000 m grid. "
    "Pixel is much larger than an H3 res 9 cell, use all_touched=True in zonal statistics. "
    "Not CHIRPS: CHIRPS does not cover the Netherlands (it ends at 50 N)."
)


def finalize_rain_product(name, mosaic, transform, n_years, vmax, steps, out_dir, aoi):
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    tmp = out_dir / f"{name}_unmasked_tmp.tif"
    out = out_dir / f"{name}.tif"
    with rasterio.open(
        tmp, "w", driver="GTiff", height=mosaic.shape[0], width=mosaic.shape[1], count=1,
        dtype="float32", crs=CRS, transform=transform, nodata=NODATA,
    ) as dst:
        dst.write(mosaic, 1)

    cov_stats = mask_tif_to_cog(tmp, out, aoi=aoi, coarse=True, overview_resampling="average")
    tmp.unlink()
    check_raster(out, vmin=0, vmax=vmax)

    write_sidecar(
        out,
        source_resolution_m=9000,
        output_resolution_m=9000,
        resampling_method="nearest (GEE default when reprojecting ERA5-Land 0.1 deg to EPSG:28992)",
        acquisition_period=f"{Y0}-01-01/{Y1}-12-31 ({n_years} complete calendar years)",
        processing_steps=steps + [
            "masked to NoData (-9999) where pixel does not touch randstad_land (all_touched=True)",
            "converted to COG (deflate)",
        ],
        effective_resolution_note=NOTE,
    )
    notes = []
    if cov_stats.get("aoi_pixels_without_value", 0) > 0:
        notes.append(
            f"{cov_stats['aoi_pixels_without_value']} of {cov_stats['aoi_pixels']} AOI-touching 9 km cells "
            "are NoData in ERA5-Land's native land-sea mask (North Sea coast, IJsselmeer/Markermeer, delta); "
            "kept as NoData (not imputed)"
        )
    qa = write_prod_qa(name, out, cov_stats, "randstad_land (all_touched=True)", vmin=0, vmax=vmax, notes=notes)
    return out, qa


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out-root", default=str(WORK / "prod_products"))
    ap.add_argument("--only", nargs="*", choices=["rain_annual_mm", "rain_max_daily_mm"],
                    default=["rain_annual_mm"])
    a = ap.parse_args()

    t0 = time.time()
    ee.Initialize(project=os.getenv("GEE_PROJECT_ID"))
    bbox = coarse_bbox(prod_bbox(), RES)
    aoi = load_aoi()
    print("prod 9000 m bbox:", bbox)

    col = (ee.ImageCollection(DATASET)
           .filterDate(f"{Y0}-01-01", f"{Y1 + 1}-01-01")
           .select("total_precipitation_sum")
           .map(lambda i: i.multiply(1000).rename("precipitation")))
    n_days = col.size().getInfo()
    n_years = Y1 - Y0 + 1
    print(f"ERA5-Land daily images {Y0}-{Y1}: {n_days}")

    specs = {
        "rain_annual_mm": (
            col.sum().divide(n_years).rename("rain_annual_mm"),
            3000,
            [
                f"{DATASET}, band total_precipitation_sum (m of water) x 1000 = mm/day",
                f"{n_days} daily images, complete years {Y0}-{Y1}",
                f"sum over all days divided by {n_years} years = mean annual precipitation (mm/year)",
                "exported by GEE to EPSG:28992 on a 9000 m grid, nodata -9999",
            ],
        ),
        "rain_max_daily_mm": (
            col.map(lambda i: i.updateMask(i.gte(WET_DAY_MM))).reduce(ee.Reducer.percentile([95])).rename("rain_max_daily_mm"),
            300,
            [
                f"{DATASET}, band total_precipitation_sum (m of water) x 1000 = mm/day",
                f"{n_days} daily images, complete years {Y0}-{Y1}",
                f"wet days only (>= {WET_DAY_MM} mm), 95th percentile per pixel (mm)",
                "exported by GEE to EPSG:28992 on a 9000 m grid, nodata -9999",
            ],
        ),
    }

    for name in a.only:
        image, vmax, steps = specs[name]
        print(f"\n== {name}")
        mosaic, transform = download_mosaic(
            image.toFloat().unmask(NODATA), bbox, RES, BRONZE / f"{name}_prod_tiles", name, NODATA, workers=1
        )
        out, qa = finalize_rain_product(name, mosaic, transform, n_years, vmax, steps, Path(a.out_root) / name, aoi)
        print(f"OK -> {out}")
        print(json.dumps({"checks": qa["checks"], "coverage": qa["coverage"]}, indent=2))
    print(f"\nTOTAL time: {time.time() - t0:.1f} s")


if __name__ == "__main__":
    main()
