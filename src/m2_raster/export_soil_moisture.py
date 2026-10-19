"""Export the soil moisture PROXY (Sentinel-1 GRD, VV, IW) as a raw GeoTIFF.

This is radar backscatter in dB, NOT a moisture percentage. Urban surfaces, vegetation
structure and water also change backscatter, and a few extreme values exist (metal roofs,
bridges): M4 should clip or winsorize before using it.

Jun-Aug 2022-2026, ascending + descending passes (no incidence-angle correction).
The mean is taken in linear power and converted back to dB (averaging dB is biased).

Run from the repo root:
    .venv\\Scripts\\python.exe src\\m2_raster\\export_soil_moisture.py [--force] [--out PATH]
"""
import ee

from gee_common import download_layer, init_ee, parse_args, should_skip, summer_filter, team_grid


def prep_s1(img):
    vv = img.select("VV")                      # GEE S1_GRD is already in dB
    ok = vv.gt(-30)                            # drop border / no-signal pixels
    lin = ee.Image(10).pow(vv.divide(10))      # dB -> linear power
    return lin.updateMask(ok).rename("VV_lin")


def s1_composite(region):
    col = (ee.ImageCollection("COPERNICUS/S1_GRD")
           .filter(summer_filter())
           .filterBounds(region)
           .filter(ee.Filter.eq("instrumentMode", "IW"))
           .filter(ee.Filter.listContains("transmitterReceiverPolarisation", "VV"))
           .map(prep_s1))
    db = col.mean().log10().multiply(10).rename("VV_dB")   # mean in linear, back to dB
    return db.clip(region), col


def main():
    args = parse_args("soil_moisture_raw.tif")
    if should_skip(args):
        return
    init_ee()
    grid = team_grid()
    image, col = s1_composite(grid["region"])
    print("Scenes:", col.size().getInfo())
    download_layer(image, args.out, grid)


if __name__ == "__main__":
    main()
