"""M2-9: imperviousness (Copernicus CLMS Imperviousness Density 2024, 10 m).

Source: local CLMS download (job 17911), 2 zips in bronze (never modified).
Steps: unzip tifs to work/ -> reproject 3035 -> 28992 (nearest) onto the Golden
Tile grid (10 m, snapped bbox) -> codes > 100 become NoData (-9999) ->
float32 COG. Stops WITHOUT writing if tile coverage is incomplete.
"""
import sys
import zipfile
from pathlib import Path

import numpy as np
import rasterio
from rasterio.transform import from_origin
from rasterio.warp import Resampling, reproject
from rio_cogeo.cogeo import cog_translate, cog_validate
from rio_cogeo.profiles import cog_profiles

sys.path.insert(0, str(Path(__file__).resolve().parent))
import config  # noqa: E402

RES = 10.0
SRC_NODATA = 255          # uint8 "outside area" code in CLMS rasters
MAX_UNCOVERED_PCT = 0.1   # stop if more than this % of the tile has no source data
ZIP_DIR = config.BRONZE / "imperviousness_sample" / "17911" / "Results"
EXTRACT = config.WORK / "imd2024_extract"
TMP = config.WORK / "imd2024_tmp.tif"
OUT_DIR = config.SILVER / "imperviousness"
OUT = OUT_DIR / "imperviousness.tif"


def main():
    zips = sorted(ZIP_DIR.glob("*.zip"))
    if not zips:
        sys.exit(f"STOP: no zips in {ZIP_DIR}")
    EXTRACT.mkdir(parents=True, exist_ok=True)
    tifs = []
    for z in zips:
        with zipfile.ZipFile(z) as zf:
            members = [m for m in zf.namelist() if m.lower().endswith(".tif")]
            if not members:
                sys.exit(f"STOP: no .tif inside {z.name}")
            for m in members:
                zf.extract(m, EXTRACT)
                tifs.append(EXTRACT / m)

    minx, miny, maxx, maxy = config.golden_tile()["bbox"]
    width = int(round((maxx - minx) / RES))
    height = int(round((maxy - miny) / RES))
    dst_transform = from_origin(minx, maxy, RES, RES)
    print("bbox 28992:", (minx, miny, maxx, maxy), "size:", width, "x", height)

    dst = np.full((height, width), SRC_NODATA, dtype="uint8")
    for t in tifs:
        with rasterio.open(t) as src:
            print(f"{t.name}: crs={src.crs} bounds(3035)={tuple(round(b) for b in src.bounds)} "
                  f"dtype={src.dtypes[0]} nodata={src.nodata}")
            reproject(
                source=rasterio.band(src, 1),
                destination=dst,
                dst_transform=dst_transform,
                dst_crs=config.CRS,
                resampling=Resampling.nearest,
                src_nodata=SRC_NODATA,
                dst_nodata=SRC_NODATA,
                init_dest_nodata=False,
            )

    total = dst.size
    uncovered = int((dst == SRC_NODATA).sum())
    covered_pct = 100.0 * (total - uncovered) / total
    print(f"\ntile coverage by source tiles: {covered_pct:.3f}%")

    vals, cnts = np.unique(dst, return_counts=True)
    order = np.argsort(-cnts)[:12]
    print("raw value histogram (value: pixels), top 12:")
    for i in order:
        print(f"  {int(vals[i]):>4}: {int(cnts[i]):,}")
    over = {int(v): int(c) for v, c in zip(vals, cnts) if 100 < v < SRC_NODATA}
    print("codes between 101 and 254:", over if over else "none")

    if 100.0 - covered_pct > MAX_UNCOVERED_PCT:
        sys.exit("STOP: coverage incomplete - nothing written. "
                 "Re-request the CLMS download with a wider area.")

    out = dst.astype("float32")
    out[dst > 100] = config.NODATA
    valid = out != config.NODATA
    print(f"valid pixels: {100.0 * valid.mean():.2f}%")
    print(f"min/mean/max: {out[valid].min():.1f} / {out[valid].mean():.2f} / {out[valid].max():.1f}")
    print(f"pixels == 0: {100.0 * (out == 0).mean():.1f}%   pixels == 100: {100.0 * (out == 100).mean():.1f}%")

    profile = dict(driver="GTiff", dtype="float32", count=1, width=width, height=height,
                   crs=config.CRS, transform=dst_transform, nodata=config.NODATA)
    with rasterio.open(TMP, "w", **profile) as ds:
        ds.write(out, 1)

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    if OUT.exists():
        OUT.unlink()
    cog_translate(str(TMP), str(OUT), cog_profiles.get("deflate"),
                  nodata=config.NODATA, in_memory=False, quiet=True)
    ok, errs, warns = cog_validate(str(OUT))
    print("cog_valid:", ok, errs or "", warns or "")
    with rasterio.open(OUT) as r:
        print("out:", r.crs, r.dtypes[0], r.nodata, r.res, r.bounds)
    print("saved:", OUT)


if __name__ == "__main__":
    main()
