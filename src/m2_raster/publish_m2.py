"""Publish M2 silver rasters.

Default = DRY RUN: builds product.json + qa_report.json under data/m2/work/publish/<name>/,
runs the contract checks, uploads NOTHING.
With --upload: calls lake.publish("silver", "rasters/<name>", files, "M2", extra) and then
uploads an empty _SUCCESS as the LAST object in the same run_id folder.

Usage (from C:\\Users\\compumarts\\georisk-nl):
    .venv\\Scripts\\python.exe src\\m2_raster\\publish_m2.py                 # dry run, all products
    .venv\\Scripts\\python.exe src\\m2_raster\\publish_m2.py --only ndvi     # dry run, one product
    .venv\\Scripts\\python.exe src\\m2_raster\\publish_m2.py --upload --only ndvi
"""
import argparse
import json
import sys
from datetime import datetime, timezone

import rasterio

from config import ROOT, RUN_MODE, SILVER, WORK
from raster_utils import check_raster, sha256

VERSION = "v1"
PROCESSING_VERSION = "m2_raster_v2"

S2 = "Sentinel-2 SR Harmonized (GEE COPERNICUS/S2_SR_HARMONIZED)"
LS = "Landsat 8/9 Collection 2 Level-2 (GEE)"
ERA5 = "ERA5-Land (via GEE; replaces CHIRPS, which does not cover NL)"
AHN = "AHN DTM/DSM 0.5 m via PDOK WCS (dtm_05m / dsm_05m)"

# name: (source_id, license, vmin, vmax, extra check kwargs)
PRODUCTS = {
    "ndvi": (S2, "Copernicus Sentinel data (free and open)", -1.0, 1.0, {}),
    "lst_c": (LS, "USGS Landsat (public domain)", -10.0, 60.0, {}),
    "water_mask": (S2 + ", SCL class 6", "Copernicus Sentinel data (free and open)", None, None,
                   {"dtype": "uint8", "nodata": 255, "allowed": {0, 1, 255}}),
    "rain_annual_mm": (ERA5, "Copernicus C3S licence (ERA5-Land)", 0.0, None, {}),
    "rain_max_daily_mm": (ERA5, "Copernicus C3S licence (ERA5-Land)", 0.0, None, {}),
    "air_no2": ("RIVM GCN WCS, layer gcn__conc_NO2_2025", "CC BY 4.0", 0.0, None, {}),
    "air_pm25": ("RIVM GCN WCS, layer gcn__conc_PM25_2025", "CC BY 4.0", 0.0, None, {}),
    "ndsm": (AHN + ", nDSM = DSM - DTM", "CC BY 4.0", 0.0, None, {}),
    "flow_acc": (AHN + ", D8 flow accumulation (pysheds)", "CC BY 4.0", 0.0, None, {}),
    "bluespot_depth": (AHN + ", filled DTM - original (pysheds)", "CC BY 4.0", 0.0, None, {}),
    "canopy_fraction": (AHN + ", nDSM > 2 m", "CC BY 4.0", 0.0, 1.0, {}),
    "imperviousness": ("Copernicus HRL Imperviousness Density 2018 via EEA ImageServer",
                       "Copernicus Land Monitoring Service (free and open, attribution required)",
                       0.0, 100.0, {}),
}

NOTES = {
    "ndsm": ["Negative nDSM values set to 0 and flagged (see ndsm_qa_notes)."],
    "flow_acc": ["Computed on the DTM after fill_depressions; NOT filtered. Flow paths inside polders are indicative only."],
    "bluespot_depth": [
        "fill_depressions floods polders (below sea level); macro-depressions removed with a 1 ha area threshold (proposal, pending M0 approval).",
        "No depth cap applied (underpasses are real depressions). Max depth 6.94 m on the Golden Tile.",
    ],
    "canopy_fraction": ["Buildings NOT removed (M3 applies the M1 building mask)."],
    "imperviousness": [
        "Reference year 2018; newer HRL versions exist (2021/2024) - year pending M0 decision.",
        "Server-side nearest-neighbour reprojection to EPSG:28992 (not 1:1 with the source grid).",
        "No values > 100 occurred on the Golden Tile, so the out-of-coverage rule was not exercised.",
    ],
    "rain_annual_mm": ["ERA5-Land at 9000 m instead of CHIRPS 5500 m (SCHEMA needs update)."],
    "rain_max_daily_mm": ["p95 of rainy days (>= 1 mm); ERA5-Land 9000 m (SCHEMA says CHIRPS 5500 m)."],
    "water_mask": ["uint8, NoData=255 (categorical exception approved by M0)."],
    "lst_c": ["Native 100 m (TIRS), delivered at 30 m."],
}


def build(name):
    src_id, lic, vmin, vmax, kw = PRODUCTS[name]
    folder = SILVER / name
    tif = folder / f"{name}.tif"
    side = folder / f"{name}.json"
    if not tif.exists() or not side.exists():
        raise SystemExit(f"{name}: missing {tif.name} or sidecar in {folder}")

    stats = check_raster(tif, vmin=vmin, vmax=vmax, **kw)  # raises on failure
    sidecar = json.loads(side.read_text(encoding="utf-8"))
    with rasterio.open(tif) as ds:
        crs, dtype, nodata = str(ds.crs), ds.dtypes[0], ds.nodata

    now = datetime.now(timezone.utc)
    out = WORK / "publish" / name
    out.mkdir(parents=True, exist_ok=True)

    product = {
        "dataset_id": f"silver/rasters/{name}",
        "owner_module": "M2",
        "source_id": src_id,
        "crs": crs,
        "temporal_reference": sidecar.get("acquisition_period"),
        "retrieval_date": now.date().isoformat(),
        "version": VERSION,
        "processing_version": PROCESSING_VERSION,
        "license": lic,
        "checksum_sha256": sha256(tif),
        "qa_report_ref": "qa_report.json",
    }
    qa = {
        "dataset_id": product["dataset_id"],
        "generated_at": now.isoformat(),
        "run_mode": RUN_MODE,
        "checks": {
            "cog_valid": stats.get("cog_valid"),
            "crs": crs,
            "dtype": dtype,
            "nodata": nodata,
            "sidecar_present": True,
            "range_checked": [vmin, vmax],
        },
        "stats": stats,
        "notes": NOTES.get(name, []),
    }
    if RUN_MODE == "sample":
        qa["notes"] = qa["notes"] + ["Golden Tile sample only, not the full Randstad."]
    if name == "ndsm":
        n = WORK / "ndsm_qa_notes.json"
        if n.exists():
            qa["ndsm_qa_notes"] = json.loads(n.read_text(encoding="utf-8"))

    pj, qj = out / "product.json", out / "qa_report.json"
    pj.write_text(json.dumps(product, indent=2), encoding="utf-8")
    qj.write_text(json.dumps(qa, indent=2, default=str), encoding="utf-8")
    return [tif, side, pj, qj], product, stats


def _patch_lake():
    """Use a ContainerClient with longer timeouts, 4 MB chunks and retries.
    lake.py itself is NOT modified: we only replace get_container at runtime."""
    import os

    from azure.storage.blob import ContainerClient
    import common.lake as lake

    def get_container(container):
        raw = os.getenv(f"AZURE_SAS_{container.upper()}")
        if not raw or "PASTE_" in raw:
            raise RuntimeError(f"SAS missing: set AZURE_SAS_{container.upper()} in .env")
        account_url, token = lake.split_sas_url(raw)
        return ContainerClient(
            account_url=account_url, container_name=container, credential=token,
            connection_timeout=60, read_timeout=600,
            max_single_put_size=4 * 1024 * 1024, max_block_size=4 * 1024 * 1024,
            retry_total=6,
        )

    lake.get_container = get_container


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--upload", action="store_true")
    ap.add_argument("--only", default=None)
    args = ap.parse_args()

    names = [args.only] if args.only else list(PRODUCTS)
    for n in names:
        if n not in PRODUCTS:
            raise SystemExit(f"unknown product {n}")

    sys.path.insert(0, str(ROOT / "src"))
    if args.upload:
        _patch_lake()
    print(f"RUN_MODE={RUN_MODE}  mode={'UPLOAD' if args.upload else 'DRY RUN'}\n")

    for n in names:
        files, product, stats = build(n)
        print(f"[{n}] checks OK  valid={stats.get('valid_pct')}%  sha256={product['checksum_sha256'][:12]}...")
        if not args.upload:
            continue
        from common.lake import get_container, publish
        manifest = publish("silver", f"rasters/{n}", files, "M2",
                           {"run_mode": RUN_MODE, "product_version": VERSION})
        success = WORK / "publish" / "_SUCCESS"
        success.write_bytes(b"")
        with open(success, "rb") as fh:
            get_container("silver").upload_blob(
                name=manifest["prefix"] + "_SUCCESS", data=fh, overwrite=False)
        print(f"   published -> {manifest['prefix']}  (+ _SUCCESS)")

    print("\ndone." if args.upload else "\ndry run done. JSONs in data/m2/work/publish/<name>/")


if __name__ == "__main__":
    main()
