"""Export night lights (VIIRS DNB monthly, stray-light corrected) as a raw GeoTIFF.

Collection NOAA/VIIRS/DNB/MONTHLY_V1/VCMSLCFG, band avg_rad (nW/cm2/sr).
All months from 2022-01 to 2026-08 (56 images). The end date is pinned so the result stays
reproducible when newer months are published. Summer-only is not used: at 52N VIIRS loses
most summer data to twilight.

Native resolution is about 500 m, much coarser than an H3 Res 9 cell (edge about 174 m).
Resampled bilinear to the 10 m team grid only to match it, so no real detail is added.
Negative radiance values (sensor noise) are clamped to 0.

Run from the repo root:
    .venv\\Scripts\\python.exe src\\m2_raster\\export_night_lights.py [--force] [--out PATH]
"""
import ee

from gee_common import download_layer, init_ee, parse_args, should_skip, team_grid

START, END = "2022-01-01", "2026-09-01"   # end is exclusive: last month used is 2026-08


def nl_composite(region):
    col = (ee.ImageCollection("NOAA/VIIRS/DNB/MONTHLY_V1/VCMSLCFG")
           .filterDate(START, END)
           .select("avg_rad")
           .map(lambda i: i.resample("bilinear")))
    comp = col.mean().max(0).rename("NL_RAD").clip(region)
    return comp, col


def main():
    args = parse_args("night_lights_raw.tif")
    if should_skip(args):
        return
    init_ee()
    grid = team_grid()
    image, col = nl_composite(grid["region"])
    n = col.size().getInfo()
    print("Monthly images:", n)
    if n == 0:
        raise SystemExit("No VIIRS monthly images in the period")
    download_layer(image, args.out, grid)


if __name__ == "__main__":
    main()
