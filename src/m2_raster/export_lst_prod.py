"""M2 prod: Land Surface Temperature (deg C) from Landsat 8/9 C2 L2 via GEE (30 m).

Windowed download (same pattern as export_ndvi_prod.py) over prod_bbox(), cloud mask from
QA_PIXEL (bits 0, 3, 4), LST = ST_B10 * 0.00341802 + 149.0 - 273.15, out-of-range
[-10, 70] deg C -> NoData (not clipped, recorded in lst_qa_notes.json), masked outside
randstad_land + 500 m, written as COG + sidecar + qa_report.json.

Usage:
  # test on the Golden Tile bbox
  .venv\\Scripts\\python.exe src\\m2_raster\\export_lst_prod.py --bbox 125580 443190 150120 466020 --out-dir data/m2/work/lst_prod_test
  # full prod bbox
  .venv\\Scripts\\python.exe src\\m2_raster\\export_lst_prod.py --confirm-prod
"""
import argparse
import json
import os
import sys
import time
from pathlib import Path

import ee
import numpy as np
import rasterio
from rasterio.windows import Window

sys.path.insert(0, str(Path(__file__).resolve().parent))
from config import BRONZE, CRS, LST_VALID_RANGE_C, NODATA, WORK, prod_bbox  # noqa: E402
from export_lst import END, RES, START, mask_clouds, to_celsius  # noqa: E402
from export_ndvi_prod import assemble, download_all  # noqa: E402
from gee_utils import _download_tile  # noqa: E402
from prod_common import mask_tif_to_cog, write_prod_qa  # noqa: E402
from raster_utils import check_raster, write_cog, write_sidecar  # noqa: E402

TILE_PX = 620
STRIP_ROWS = 1024
LST_MIN, LST_MAX = LST_VALID_RANGE_C


def filter_valid_range_in_place(tif_path, vmin=LST_MIN, vmax=LST_MAX):
    """Set pixels outside [vmin, vmax] to NODATA in strips and return QA notes dict."""
    n_valid = n_bad = 0
    out_min, out_max, max_loc = None, None, None
    with rasterio.open(tif_path, "r+") as ds:
        for r0 in range(0, ds.height, STRIP_ROWS):
            h = min(STRIP_ROWS, ds.height - r0)
            win = Window(0, r0, ds.width, h)
            arr = ds.read(1, window=win).astype("float32")
            valid = np.isfinite(arr) & (arr != NODATA)
            n_valid += int(valid.sum())
            bad = valid & ((arr < vmin) | (arr > vmax))
            if bad.any():
                vals = arr[bad]
                n_bad += int(bad.sum())
                lo, hi = float(vals.min()), float(vals.max())
                out_min = lo if out_min is None else min(out_min, lo)
                if out_max is None or hi > out_max:
                    out_max = hi
                    rr, cc = np.unravel_index(np.argmax(np.where(bad, arr, -np.inf)), arr.shape)
                    x, y = ds.xy(r0 + rr, cc)
                    max_loc = [float(x), float(y)]
                arr = np.where(bad, np.float32(NODATA), arr).astype("float32")
                ds.write(arr, 1, window=win)
    notes = {
        "plausible_range_c": [vmin, vmax],
        "valid_pixels_before": n_valid,
        "pixels_out_of_range_set_to_nodata": n_bad,
    }
    if n_bad:
        notes.update(out_of_range_min=out_min, out_of_range_max=out_max, max_value_location_rd=max_loc)
    return notes


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--bbox", nargs=4, type=int, metavar=("MINX", "MINY", "MAXX", "MAXY"))
    ap.add_argument("--out-dir", default=str(WORK / "prod_products" / "lst_c"))
    ap.add_argument("--confirm-prod", action="store_true", help="required for the default prod bbox")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--mask-aoi", action=argparse.BooleanOptionalAction, default=None,
                    help="mask outside randstad_land + 500 m (default: True for prod bbox, False for --bbox)")
    a = ap.parse_args()
    if a.bbox is None and not a.confirm_prod:
        raise SystemExit("the default is the full prod bbox: add --confirm-prod")
    bbox = [int(v) for v in (a.bbox or prod_bbox())]
    if any(v % RES for v in bbox) or bbox[0] >= bbox[2] or bbox[1] >= bbox[3]:
        raise SystemExit(f"bad bbox {bbox}: need multiples of {RES} m")
    do_mask = (a.bbox is None) if a.mask_aoi is None else a.mask_aoi

    t_start = time.time()
    ee.Initialize(project=os.getenv("GEE_PROJECT_ID"))
    region = ee.Geometry.Rectangle(bbox, proj=CRS, geodesic=False)
    raw = (ee.ImageCollection("LANDSAT/LC08/C02/T1_L2")
           .merge(ee.ImageCollection("LANDSAT/LC09/C02/T1_L2"))
           .filterBounds(region)
           .filterDate(START, END)
           .filter(ee.Filter.calendarRange(6, 8, "month")))
    n_scenes = raw.size().getInfo()
    print("bbox:", bbox, "| scenes (Landsat 8+9, Jun-Aug 2022-2026):", n_scenes)
    image = (raw.map(mask_clouds)
             .map(to_celsius)
             .median()
             .toFloat()
             .unmask(NODATA))

    tiles_dir = BRONZE / "lst_prod_tiles" / "_".join(map(str, bbox))
    tiles, width, height = download_all(
        _download_tile, image, bbox, tiles_dir, a.workers, res=RES, tile_px=TILE_PX, prefix="lst"
    )

    out_dir = Path(a.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    tmp, out = out_dir / "lst_mosaic_tmp.tif", out_dir / "lst_c.tif"
    print("assembling mosaic ...", flush=True)
    assemble(tiles, bbox, width, height, tmp, res=RES)
    qa_notes = filter_valid_range_in_place(tmp)
    (out_dir / "lst_qa_notes.json").write_text(json.dumps(qa_notes, indent=2), encoding="utf-8")
    print("pixels outside range set to NoData:", qa_notes["pixels_out_of_range_set_to_nodata"])

    steps = [
        "LANDSAT/LC08/C02/T1_L2 + LANDSAT/LC09/C02/T1_L2, months 6-8 of 2022-2026",
        f"{n_scenes} scenes over the area",
        "cloud mask from QA_PIXEL: bit 3 (cloud), bit 4 (cloud shadow), bit 0 (fill)",
        "LST_C = ST_B10 * 0.00341802 + 149.0 - 273.15",
        "per-pixel median over all valid observations",
        "exported by GEE to EPSG:28992 at 30 m in windows, mosaicked on disk, nodata -9999",
        f"{qa_notes['pixels_out_of_range_set_to_nodata']} pixels outside [{LST_MIN}, {LST_MAX}] C set to NoData (not clipped)",
    ]
    if do_mask:
        print("masking to randstad_land + 500 m & writing COG ...", flush=True)
        cov_stats = mask_tif_to_cog(tmp, out)
        steps.append("masked to NoData (-9999) outside randstad_land + 500 m, converted to COG")
    else:
        print("writing COG ...", flush=True)
        write_cog(tmp, out)
        cov_stats = None
    tmp.unlink()

    write_sidecar(
        out,
        source_resolution_m=100,
        output_resolution_m=30,
        resampling_method="nearest (GEE default); the 30 m ST product is already resampled from 100 m TIRS by USGS",
        acquisition_period="2022-06-01/2026-08-31 (summers Jun-Aug)",
        processing_steps=steps,
        effective_resolution_note=(
            "TIRS thermal sensor native resolution is 100 m; delivered on a 30 m grid. "
            "Real spatial detail is about 100 m, not 30 m."
        ),
    )
    if cov_stats is not None:
        qa = write_prod_qa("lst_c", out, cov_stats, "randstad_land + 500 m",
                           vmin=LST_MIN, vmax=LST_MAX, extra={"lst_qa_notes": qa_notes})
        print("OK ->", out, "| QA checks:", qa["checks"])
    else:
        stats = check_raster(out, vmin=LST_MIN, vmax=LST_MAX)
        print("\nOK ->", out, stats)
    print(f"TOTAL time: {time.time() - t_start:.0f} s")


if __name__ == "__main__":
    main()
