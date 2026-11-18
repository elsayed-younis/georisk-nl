"""M2-9 (P1): imperviousness (10 m, %) from Copernicus HRL Imperviousness Density 2018.

Source: EEA ImageServer (public service listed in the EEA catalogue record).
We request the Golden Tile bbox directly in EPSG:28992 at 10 m, so the SERVER
reprojects (nearest neighbour). Raw U8 response is kept in bronze untouched.
Valid values are 0..100 (%). Anything > 100 (e.g. 255) is treated as NoData.

Run from C:\\Users\\compumarts\\georisk-nl:
    .venv\\Scripts\\python.exe src\\m2_raster\\export_imperviousness.py
"""
import time
import urllib.parse
import urllib.request
import warnings

import numpy as np
import rasterio
from rasterio.transform import from_origin

from config import BRONZE, NODATA, SILVER, WORK, golden_tile
from raster_utils import check_raster, write_cog, write_sidecar

URL = ("https://image.discomap.eea.europa.eu/arcgis/rest/services/"
       "GioLandPublic/HRL_ImperviousnessDensity_2018/ImageServer/exportImage")
RES = 10

RAW_DIR = BRONZE / "imperviousness_sample"
RAW = RAW_DIR / "imd_2018_export.tif"
TMP = WORK / "imperviousness_raw_f32.tif"
OUT_DIR = SILVER / "imperviousness"
OUT = OUT_DIR / "imperviousness.tif"


def main():
    t0 = time.time()
    warnings.filterwarnings("ignore")
    minx, miny, maxx, maxy = golden_tile()["bbox"]
    w = int(round((maxx - minx) / RES))
    h = int(round((maxy - miny) / RES))
    print(f"bbox 28992: {(minx, miny, maxx, maxy)}  size: {w} x {h}")

    params = {
        "bbox": f"{minx},{miny},{maxx},{maxy}",
        "bboxSR": 28992,
        "imageSR": 28992,
        "size": f"{w},{h}",
        "format": "tiff",
        "pixelType": "U8",
        "interpolation": "RSP_NearestNeighbor",
        "f": "image",
    }
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    if RAW.exists():
        print("reusing existing raw export:", RAW)
        data = RAW.read_bytes()
    else:
        req = urllib.request.Request(URL + "?" + urllib.parse.urlencode(params))
        with urllib.request.urlopen(req, timeout=300) as r:
            data = r.read()
        if data[:4] not in (b"II*\x00", b"MM\x00*"):
            raise SystemExit("server did not return a TIFF:\n" + data[:800].decode("utf-8", "replace"))
        RAW.write_bytes(data)
        print(f"downloaded {len(data) / 1e6:.1f} MB -> {RAW}")

    with rasterio.open(RAW) as src:
        raw = src.read(1)
        print("raw dtype/shape:", raw.dtype, raw.shape, "bands:", src.count)
    if raw.shape != (h, w):
        raise SystemExit(f"unexpected shape {raw.shape}, expected {(h, w)}")

    vals, counts = np.unique(raw, return_counts=True)
    print("\nraw value histogram (value: pixels), top 12 by count:")
    for i in np.argsort(counts)[::-1][:12]:
        print(f"   {int(vals[i]):>3}: {int(counts[i]):,}")
    print("distinct values > 100:", [int(v) for v in vals if v > 100])

    valid = raw <= 100
    arr = np.where(valid, raw.astype("float32"), NODATA).astype("float32")

    profile = dict(driver="GTiff", dtype="float32", count=1, nodata=NODATA,
                   width=w, height=h, crs="EPSG:28992",
                   transform=from_origin(minx, maxy, RES, RES), compress="deflate")
    with rasterio.open(TMP, "w", **profile) as dst:
        dst.write(arr, 1)

    write_cog(TMP, OUT)
    stats = check_raster(OUT, vmin=0.0, vmax=100.0)

    write_sidecar(
        OUT,
        source_resolution_m=10,
        output_resolution_m=10,
        resampling_method="nearest neighbour (server-side reprojection to EPSG:28992)",
        acquisition_period="2018 reference year (Copernicus HRL IMD 2018)",
        processing_steps=[
            "source: Copernicus HRL Imperviousness Density 2018 via EEA ImageServer exportImage",
            "requested bbox/size in EPSG:28992 at 10 m; reprojection done by the server (nearest neighbour)",
            "raw U8 response stored in bronze unchanged",
            "values 0..100 kept as float32 percent; values > 100 (out-of-coverage codes) set to NoData",
        ],
        effective_resolution_note=(
            "Native product grid is the EEA 10 m grid; the service is published in "
            "Web Mercator, so this 28992 raster is a server-side resample and pixels "
            "do not map 1:1 to the original grid."),
    )

    v = arr[valid]
    print(f"\nvalid pixels: {100 * valid.mean():.1f}%")
    print(f"min/mean/max: {v.min():.1f} / {v.mean():.1f} / {v.max():.1f}")
    print(f"pixels == 0: {100 * (v == 0).mean():.1f}%   pixels == 100: {100 * (v == 100).mean():.1f}%")
    print("check_raster:", stats)
    print("saved:", OUT)
    print(f"time: {time.time() - t0:.1f} s")


if __name__ == "__main__":
    main()
