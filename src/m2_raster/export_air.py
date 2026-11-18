"""M2-5: air_no2 and air_pm25 from RIVM GCN (annual mean maps, 1 km), EPSG:28992.

Source: RIVM WCS https://data.rivm.nl/geo/gcn/wcs, coverages gcn__conc_NO2_2025 and
gcn__conc_PM25_2025 (concentration maps for 2025). Native 1 km grid is kept as is
(no resampling), so the pixel origin is the RIVM grid, not the 30 m snapped origin.
RUN_MODE=sample -> Golden Tile only. The raw WCS response stays untouched in bronze.
"""
import math
import re
import sys
import time
from pathlib import Path

import numpy as np
import rasterio
import requests

from config import BRONZE, CRS, NODATA, RUN_MODE, SILVER, WORK, golden_tile
from raster_utils import check_raster, write_cog, write_sidecar

WCS = "https://data.rivm.nl/geo/gcn/wcs"
YEAR = 2025
STEP = 1000
PRODUCTS = {
    # name: (coverage id, plausible max in ug/m3)
    "air_no2": (f"gcn__conc_NO2_{YEAR}", 100),
    "air_pm25": (f"gcn__conc_PM25_{YEAR}", 50),
}


def describe(cid):
    r = requests.get(WCS, params={"service": "WCS", "version": "2.0.1",
                                  "request": "DescribeCoverage", "coverageId": cid}, timeout=90)
    r.raise_for_status()
    txt = r.text
    labels = re.search(r'axisLabels="([^"]+)"', txt)
    srs = re.search(r'srsName="([^"]+)"', txt)
    env = re.search(r"<gml:lowerCorner>(.*?)</gml:lowerCorner>\s*<gml:upperCorner>(.*?)</gml:upperCorner>", txt, re.S)
    info = {
        "labels": labels.group(1).split() if labels else None,
        "srs": srs.group(1) if srs else None,
        "lower": env.group(1) if env else None,
        "upper": env.group(2) if env else None,
    }
    print(f"  describe {cid}: {info}")
    return info


def aligned_box(bbox):
    minx, miny, maxx, maxy = bbox
    return (math.floor(minx / STEP) * STEP, math.floor(miny / STEP) * STEP,
            math.ceil(maxx / STEP) * STEP, math.ceil(maxy / STEP) * STEP)


def main():
    if RUN_MODE != "sample":
        raise NotImplementedError("prod mode needs M0 approval and the VM - not built yet")
    t_start = time.time()
    x0, y0, x1, y1 = aligned_box(golden_tile()["bbox"])
    inset = STEP * 0.1  # keep the request inside the cell edges so no extra cell is returned
    bronze_dir = BRONZE / "air_sample"
    bronze_dir.mkdir(parents=True, exist_ok=True)

    for name, (cid, vmax) in PRODUCTS.items():
        print(f"\n== {name} ({cid})")
        info = describe(cid)
        if not info["srs"] or not info["srs"].endswith("28992"):
            raise RuntimeError(f"native CRS is not EPSG:28992: {info['srs']} - needs reprojection, tell me")
        lx, ly = info["labels"][0], info["labels"][1]
        r = requests.get(WCS, params={
            "service": "WCS", "version": "2.0.1", "request": "GetCoverage", "coverageId": cid,
            "format": "image/tiff",
            "subset": [f"{lx}({x0 + inset},{x1 - inset})", f"{ly}({y0 + inset},{y1 - inset})"],
        }, timeout=180)
        if r.status_code != 200 or b"<?xml" in r.content[:100]:
            raise RuntimeError(f"WCS GetCoverage failed, HTTP {r.status_code}: {r.text[:600]}")
        raw = bronze_dir / f"{cid}_raw.tif"
        raw.write_bytes(r.content)

        with rasterio.open(raw) as src:
            arr = src.read(1).astype("float32")
            src_nodata = src.nodata
            transform = src.transform
            src_crs = src.crs
            print(f"  raw: shape {arr.shape}, res {src.res}, nodata {src_nodata}, crs {src_crs.to_string()}, dtype {src.dtypes[0]}")
        assert src_crs is not None and src_crs.to_epsg() == 28992, f"raw CRS is {src_crs}"
        bad = ~np.isfinite(arr)
        if src_nodata is not None and np.isfinite(src_nodata):
            bad |= arr == src_nodata
        arr[bad] = NODATA

        tmp = WORK / f"{name}_tmp.tif"
        with rasterio.open(
            tmp, "w", driver="GTiff", height=arr.shape[0], width=arr.shape[1], count=1,
            dtype="float32", crs=CRS, transform=transform, nodata=NODATA,
        ) as dst:
            dst.write(arr, 1)
        out = SILVER / name / f"{name}.tif"
        write_cog(tmp, out)
        tmp.unlink()
        stats = check_raster(out, vmin=0, vmax=vmax)

        write_sidecar(
            out,
            source_resolution_m=1000,
            output_resolution_m=1000,
            resampling_method="none (native RIVM 1 km grid, no resampling)",
            acquisition_period=f"{YEAR} (annual mean concentration map)",
            processing_steps=[
                f"RIVM GCN WCS coverage {cid} (concentration map for {YEAR}), EPSG:28992",
                "GetCoverage as GeoTIFF over the area (cells that intersect it), native 1 km grid",
                f"source nodata {src_nodata} converted to -9999, converted to COG",
            ],
            effective_resolution_note=(
                "Native 1 km grid; a 1 km value does not become 10 m after fusion. "
                "Large-scale background concentration without local road contribution. "
                "Use all_touched=True in zonal statistics."
            ),
        )
        print(f"OK -> {out}")
        for k, v in stats.items():
            print(f"  {k}: {v}")
    print(f"\nTOTAL time: {time.time() - t_start:.0f} s (limit: 300 s)")


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).parent))
    main()
