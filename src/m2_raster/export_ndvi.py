"""Export summer NDVI (Sentinel-2 SR Harmonized) as a raw GeoTIFF on the team grid.

Jun-Aug 2022-2026, median composite, cloud/shadow/cirrus/snow masked via SCL,
scenes with CLOUDY_PIXEL_PERCENTAGE >= 60 dropped. 10 m, EPSG:28992.

Run from the repo root:
    .venv\\Scripts\\python.exe src\\m2_raster\\export_ndvi.py [--force] [--out PATH]
"""
import ee

from gee_common import download_layer, init_ee, parse_args, should_skip, summer_filter, team_grid


def mask_s2(img):
    scl = img.select("SCL")
    # drop: 3 cloud shadow, 8/9 cloud, 10 cirrus, 11 snow/ice
    good = scl.neq(3).And(scl.neq(8)).And(scl.neq(9)).And(scl.neq(10)).And(scl.neq(11))
    return img.updateMask(good)


def add_ndvi(img):
    return img.addBands(img.normalizedDifference(["B8", "B4"]).rename("NDVI"))


def ndvi_composite(region):
    col = (ee.ImageCollection("COPERNICUS/S2_SR_HARMONIZED")
           .filter(summer_filter())
           .filterBounds(region)
           .filter(ee.Filter.lt("CLOUDY_PIXEL_PERCENTAGE", 60))
           .map(mask_s2)
           .map(add_ndvi))
    return col.select("NDVI").median().clip(region), col


def main():
    args = parse_args("ndvi_raw.tif")
    if should_skip(args):
        return
    init_ee()
    grid = team_grid()
    image, col = ndvi_composite(grid["region"])
    print("Scenes:", col.size().getInfo())
    download_layer(image, args.out, grid)


if __name__ == "__main__":
    main()
