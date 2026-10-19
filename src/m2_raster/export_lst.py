"""Export summer land surface temperature (Landsat 8/9 Collection 2 Level 2) as a raw GeoTIFF.

Jun-Aug 2022-2026, MEAN composite of ST_B10 in degrees Celsius, masked via QA_PIXEL.
Native thermal resolution is 100 m (30 m in the product). The mean is computed on the
native 30 m grid (cheap, avoids GEE memory errors) and resampled bilinear to the 10 m team
grid at export, which adds no real detail.

Run from the repo root:
    .venv\\Scripts\\python.exe src\\m2_raster\\export_lst.py [--force] [--out PATH]
"""
import ee

from config import TARGET_CRS
from gee_common import download_layer, init_ee, parse_args, should_skip, summer_filter, team_grid


def prep_lst(img):
    qa = img.select("QA_PIXEL")
    # bits: 1 dilated cloud, 2 cirrus, 3 cloud, 4 cloud shadow, 5 snow
    bad = (qa.bitwiseAnd(1 << 1).neq(0)
           .Or(qa.bitwiseAnd(1 << 2).neq(0))
           .Or(qa.bitwiseAnd(1 << 3).neq(0))
           .Or(qa.bitwiseAnd(1 << 4).neq(0))
           .Or(qa.bitwiseAnd(1 << 5).neq(0)))
    # C2 L2 surface temperature: DN * 0.00341802 + 149.0 = Kelvin
    lst = img.select("ST_B10").multiply(0.00341802).add(149.0).subtract(273.15).rename("LST_C")
    ok = bad.Not().And(lst.gt(-30)).And(lst.lt(70))
    return lst.updateMask(ok)


def lst_composite(region):
    l8 = ee.ImageCollection("LANDSAT/LC08/C02/T1_L2")
    l9 = ee.ImageCollection("LANDSAT/LC09/C02/T1_L2")
    col = l8.merge(l9).filter(summer_filter()).filterBounds(region).map(prep_lst)
    comp = col.mean().reproject(crs=TARGET_CRS, scale=30).resample("bilinear").clip(region)
    return comp, col


def main():
    args = parse_args("lst_raw.tif")
    if should_skip(args):
        return
    init_ee()
    grid = team_grid()
    image, col = lst_composite(grid["region"])
    print("Scenes:", col.size().getInfo())
    download_layer(image, args.out, grid)


if __name__ == "__main__":
    main()
