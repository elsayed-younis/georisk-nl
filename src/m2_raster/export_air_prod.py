"""M2 prod: air_no2 and air_pm25 from RIVM GCN WCS (1 km, EPSG:28992), masked to randstad_land.

Downloads native 1 km GeoTIFFs over aligned prod_bbox() to bronze/air_prod/, masks pixels
that do not touch randstad_land (all_touched=True) to NoData (-9999), and writes COG + sidecar
+ qa_report.json under data/m2/work/prod_products/<name>/.

Usage:
  .venv\\Scripts\\python.exe src\\m2_raster\\export_air_prod.py
"""
import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np
import rasterio
import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
from aoi_mask import load_aoi  # noqa: E402
from config import BRONZE, CRS, NODATA, WORK, prod_bbox  # noqa: E402
from export_air import PRODUCTS, STEP, WCS, YEAR, aligned_box, describe  # noqa: E402
from prod_common import mask_tif_to_cog, write_prod_qa  # noqa: E402
from raster_utils import check_raster, write_sidecar  # noqa: E402


def fetch_wcs_tif(cid, bbox_1km, raw_path):
    """Download raw 1 km GeoTIFF from RIVM WCS unless already cached in bronze."""
    if raw_path.exists():
        return
    info = describe(cid)
    if not info["srs"] or not info["srs"].endswith("28992"):
        raise RuntimeError(f"native CRS is not EPSG:28992: {info['srs']}")
    lx, ly = info["labels"][0], info["labels"][1]
    x0, y0, x1, y1 = bbox_1km
    inset = STEP * 0.1
    r = requests.get(WCS, params={
        "service": "WCS", "version": "2.0.1", "request": "GetCoverage", "coverageId": cid,
        "format": "image/tiff",
        "subset": [f"{lx}({x0 + inset},{x1 - inset})", f"{ly}({y0 + inset},{y1 - inset})"],
    }, timeout=180)
    if r.status_code != 200 or b"<?xml" in r.content[:100]:
        raise RuntimeError(f"WCS GetCoverage failed, HTTP {r.status_code}: {r.text[:600]}")
    raw_path.parent.mkdir(parents=True, exist_ok=True)
    raw_path.write_bytes(r.content)


def build_air_product(name, cid, vmax, raw_path, out_dir, aoi):
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    tmp = out_dir / f"{name}_unmasked_tmp.tif"
    out = out_dir / f"{name}.tif"

    with rasterio.open(raw_path) as src:
        arr = src.read(1).astype("float32")
        src_nodata = src.nodata
        transform = src.transform
        src_crs = src.crs
    assert src_crs is not None and src_crs.to_epsg() == 28992, f"raw CRS is {src_crs}"
    bad = ~np.isfinite(arr)
    if src_nodata is not None and np.isfinite(src_nodata):
        bad |= (arr == src_nodata)
    arr[bad] = NODATA

    with rasterio.open(
        tmp, "w", driver="GTiff", height=arr.shape[0], width=arr.shape[1], count=1,
        dtype="float32", crs=CRS, transform=transform, nodata=NODATA,
    ) as dst:
        dst.write(arr, 1)

    cov_stats = mask_tif_to_cog(tmp, out, aoi=aoi, coarse=True, overview_resampling="average")
    tmp.unlink()
    check_raster(out, vmin=0, vmax=vmax)

    write_sidecar(
        out,
        source_resolution_m=1000,
        output_resolution_m=1000,
        resampling_method="none (native RIVM 1 km grid, no resampling)",
        acquisition_period=f"{YEAR} (annual mean concentration map)",
        processing_steps=[
            f"RIVM GCN WCS coverage {cid} (concentration map for {YEAR}), EPSG:28992",
            "GetCoverage as GeoTIFF over aligned Randstad prod bbox, native 1 km grid",
            f"source nodata {src_nodata} converted to -9999",
            "masked to NoData (-9999) where pixel does not touch randstad_land (all_touched=True)",
            "converted to COG (deflate)",
        ],
        effective_resolution_note=(
            "Native 1 km grid; a 1 km value does not become 10 m after fusion. "
            "Large-scale background concentration without local road contribution. "
            "Use all_touched=True in zonal statistics."
        ),
    )
    qa = write_prod_qa(name, out, cov_stats, "randstad_land (all_touched=True)", vmin=0, vmax=vmax)
    return out, qa


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out-root", default=str(WORK / "prod_products"))
    ap.add_argument("--only", nargs="*", choices=list(PRODUCTS), default=list(PRODUCTS))
    a = ap.parse_args()

    t0 = time.time()
    bbox_1km = aligned_box(prod_bbox())
    bronze_dir = BRONZE / "air_prod"
    aoi = load_aoi()
    print("prod 1 km bbox:", bbox_1km)

    for name in a.only:
        cid, vmax = PRODUCTS[name]
        print(f"\n== {name} ({cid})")
        raw_path = bronze_dir / f"{cid}_raw.tif"
        fetch_wcs_tif(cid, bbox_1km, raw_path)
        out, qa = build_air_product(name, cid, vmax, raw_path, Path(a.out_root) / name, aoi)
        print(f"OK -> {out}")
        print(json.dumps({"checks": qa["checks"], "coverage": qa["coverage"]}, indent=2))
    print(f"\nTOTAL time: {time.time() - t0:.1f} s")


if __name__ == "__main__":
    main()
