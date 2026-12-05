"""M2 prod: water_mask from Sentinel-2 SCL (class 6 = water), 10 m, EPSG:28992.

Values: 0 = land, 1 = water, 255 = nodata (uint8; exception approved by M0 in SCHEMA v1.1).
Windowed GEE download (reusing export_ndvi_prod helpers), masked to 255 outside
randstad_land + 500 m, written as uint8 COG + sidecar + qa_report.json.

Usage:
  # test on the Golden Tile bbox
  .venv\\Scripts\\python.exe src\\m2_raster\\export_water_mask_prod.py --bbox 125580 443190 150120 466020 --out-dir data/m2/work/water_mask_prod_test
  # full prod bbox
  .venv\\Scripts\\python.exe src\\m2_raster\\export_water_mask_prod.py --confirm-prod
"""
import argparse
import os
import sys
import time
from pathlib import Path

import ee
import rasterio
from rasterio.transform import from_origin
from rasterio.windows import Window

sys.path.insert(0, str(Path(__file__).resolve().parent))
from config import BRONZE, CRS, WORK, prod_bbox  # noqa: E402
from export_ndvi_prod import BLOCK, download_all  # noqa: E402
from export_water_mask import NODATA_MASK, RES, START, END, WATER_FREQ_MIN, water_flag  # noqa: E402
from gee_utils import _download_tile  # noqa: E402
from prod_common import mask_tif_to_cog, write_prod_qa  # noqa: E402
from raster_utils import check_raster, write_cog, write_sidecar  # noqa: E402

TILE_PX = 620


def assemble_u8(tiles, bbox, width, height, out_tif):
    profile = dict(driver="GTiff", width=width, height=height, count=1, dtype="uint8", crs=CRS,
                   transform=from_origin(bbox[0], bbox[3], RES, RES), nodata=NODATA_MASK, tiled=True,
                   blockxsize=BLOCK, blockysize=BLOCK, compress="deflate", BIGTIFF="IF_SAFER")
    covered = 0
    with rasterio.open(out_tif, "w", **profile) as dst:
        for (r, c, h, w), path in sorted(tiles):
            with rasterio.open(path) as s:
                arr = s.read(1).astype("uint8")
            if arr.shape != (h, w):
                raise SystemExit(f"{path.name}: got {arr.shape}, expected {(h, w)} - delete it and re-run")
            dst.write(arr, 1, window=Window(c, r, w, h))
            covered += h * w
    if covered != width * height:
        raise SystemExit(f"windows cover {covered} px, expected {width * height}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--bbox", nargs=4, type=int, metavar=("MINX", "MINY", "MAXX", "MAXY"))
    ap.add_argument("--out-dir", default=str(WORK / "prod_products" / "water_mask"))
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
    raw = (ee.ImageCollection("COPERNICUS/S2_SR_HARMONIZED")
           .filterBounds(region)
           .filterDate(START, END)
           .filter(ee.Filter.calendarRange(6, 8, "month")))
    n_scenes = raw.size().getInfo()
    print("bbox:", bbox, "| scenes (Jun-Aug 2022-2026):", n_scenes)
    freq = raw.map(water_flag).mean()
    image = freq.gte(WATER_FREQ_MIN).toUint8().unmask(NODATA_MASK).toUint8()

    tiles_dir = BRONZE / "water_mask_prod_tiles" / "_".join(map(str, bbox))
    tiles, width, height = download_all(
        _download_tile, image, bbox, tiles_dir, a.workers, res=RES, tile_px=TILE_PX, prefix="water"
    )

    out_dir = Path(a.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    tmp, out = out_dir / "water_mask_mosaic_tmp.tif", out_dir / "water_mask.tif"
    print("assembling mosaic ...", flush=True)
    assemble_u8(tiles, bbox, width, height, tmp)

    steps = [
        "COPERNICUS/S2_SR_HARMONIZED, months 6-8 of 2022-2026",
        f"{n_scenes} scenes over the area",
        "valid observation: SCL not in 0, 1, 3, 8, 9, 10, 11",
        "water observation: SCL = 6",
        "water if SCL = 6 in at least 50% of valid observations, else land; no valid observation -> 255",
        "exported by GEE to EPSG:28992 at 10 m in windows, mosaicked on disk, uint8, nodata 255",
    ]
    if do_mask:
        print("masking to randstad_land + 500 m & writing COG ...", flush=True)
        cov_stats = mask_tif_to_cog(tmp, out, nodata=NODATA_MASK, overview_resampling="nearest")
        steps.append("masked to NoData (255) outside randstad_land + 500 m, converted to COG")
    else:
        print("writing COG ...", flush=True)
        write_cog(tmp, out, nodata=NODATA_MASK, overview_resampling="nearest")
        cov_stats = None
    tmp.unlink()

    write_sidecar(
        out,
        source_resolution_m=10,
        output_resolution_m=10,
        resampling_method="nearest (GEE default when reprojecting to EPSG:28992)",
        acquisition_period="2022-06-01/2026-08-31 (summers Jun-Aug)",
        processing_steps=steps,
        effective_resolution_note="Native 10 m; categorical (0 land, 1 water, 255 nodata), no resolution change.",
        nodata=NODATA_MASK,
    )
    if cov_stats is not None:
        qa = write_prod_qa("water_mask", out, cov_stats, "randstad_land + 500 m", vmin=0.0, vmax=1.0)
        print("OK ->", out, "| QA checks:", qa["checks"])
    else:
        stats = check_raster(out, dtype="uint8", nodata=NODATA_MASK, allowed={0, 1, 255})
        print("\nOK ->", out, stats)
    print(f"TOTAL time: {time.time() - t_start:.0f} s")


if __name__ == "__main__":
    main()
