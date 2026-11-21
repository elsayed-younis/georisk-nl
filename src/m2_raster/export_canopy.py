"""M2-8: canopy_fraction (10 m) from nDSM 5 m.

canopy_fraction = mean of (nDSM > 2 m) over each 2x2 block of 5 m pixels.
Buildings are NOT removed (M3 removes them with the M1 mask, per SCHEMA.md).
A 10 m pixel is NoData if fewer than 2 of its 4 source pixels are valid.

Run from C:\\Users\\compumarts\\georisk-nl:
    .venv\\Scripts\\python.exe src\\m2_raster\\export_canopy.py
"""
import json
import time

import numpy as np
import rasterio
from rasterio.transform import Affine

from config import NODATA, SILVER, WORK
from raster_utils import check_raster, write_cog, write_sidecar

HEIGHT_THRESHOLD_M = 2.0
MIN_VALID_OF_4 = 2

NDSM_TIF = SILVER / "ndsm" / "ndsm.tif"
NDSM_JSON = SILVER / "ndsm" / "ndsm.json"
OUT_DIR = SILVER / "canopy_fraction"
RAW = WORK / "canopy_fraction_raw.tif"
OUT = OUT_DIR / "canopy_fraction.tif"


def main():
    t0 = time.time()
    if not NDSM_TIF.exists():
        raise SystemExit(f"missing {NDSM_TIF}")

    with rasterio.open(NDSM_TIF) as src:
        arr = src.read(1)
        tr = src.transform
        crs = src.crs
        nod = src.nodata
    h, w = arr.shape
    if h % 2 or w % 2:
        raise SystemExit(f"nDSM shape {arr.shape} is not even, cannot aggregate 2x2")
    if abs(tr.a - 5.0) > 1e-6:
        raise SystemExit(f"expected 5 m pixels, got {tr.a}")
    print(f"nDSM: {w} x {h}, nodata={nod}")

    valid = np.isfinite(arr) if nod is None else (arr != nod) & np.isfinite(arr)
    tree = (arr > HEIGHT_THRESHOLD_M) & valid

    def block_sum(a):
        return a.reshape(h // 2, 2, w // 2, 2).sum(axis=(1, 3))

    n_valid = block_sum(valid.astype("int32"))
    n_tree = block_sum(tree.astype("int32"))
    frac = np.where(n_valid >= MIN_VALID_OF_4,
                    n_tree / np.maximum(n_valid, 1), NODATA).astype("float32")

    tr10 = Affine(10.0, 0, tr.c, 0, -10.0, tr.f)
    profile = dict(driver="GTiff", dtype="float32", count=1, nodata=NODATA,
                   width=w // 2, height=h // 2, crs=crs, transform=tr10,
                   compress="deflate")
    with rasterio.open(RAW, "w", **profile) as dst:
        dst.write(frac, 1)

    write_cog(RAW, OUT)
    stats = check_raster(OUT, vmin=0.0, vmax=1.0)

    period = "AHN (see ndsm.json)"
    if NDSM_JSON.exists():
        period = json.loads(NDSM_JSON.read_text(encoding="utf-8")).get(
            "acquisition_period", period)

    write_sidecar(
        OUT,
        source_resolution_m=5,
        output_resolution_m=10,
        resampling_method="2x2 block mean of binary (nDSM > 2 m)",
        acquisition_period=period,
        processing_steps=[
            "input: silver/rasters/ndsm (5 m, negatives already set to 0)",
            f"binary canopy = nDSM > {HEIGHT_THRESHOLD_M} m on valid pixels",
            "2x2 block mean -> 10 m fraction in [0, 1]",
            f"NoData where fewer than {MIN_VALID_OF_4} of 4 source pixels are valid",
            "buildings NOT removed (M3 applies the M1 building mask)",
        ],
        effective_resolution_note=(
            "Computed from 5 m nDSM; 10 m is the 2x2 aggregation. "
            "Includes buildings taller than 2 m."),
    )

    v = frac[frac != NODATA]
    print(f"\nsize: {w // 2} x {h // 2}")
    print(f"valid pixels: {100 * v.size / frac.size:.1f}%")
    print(f"min/mean/max: {v.min():.3f} / {v.mean():.3f} / {v.max():.3f}")
    print(f"pixels with fraction == 0: {100 * (v == 0).mean():.1f}%")
    print(f"pixels with fraction == 1: {100 * (v == 1).mean():.1f}%")
    print("check_raster:", stats)
    print(f"saved: {OUT}")
    print(f"time: {time.time() - t0:.1f} s")


if __name__ == "__main__":
    main()
