"""Publish M2 silver rasters (SCHEMA v1.1, lake.publish updated by M0).

Default = DRY RUN: builds product.json + qa_report.json under data/m2/work/publish/<name>/,
runs the contract checks, uploads NOTHING.
With --upload: calls lake.publish("silver", "rasters/<name>", files, "M2", extra=..., run_mode=...).
lake.publish itself writes _manifest.json and _SUCCESS (last), so we do NOT upload _SUCCESS here.
In RUN_MODE=sample the data lands in silver/samples/rasters/<name>/run_id=.../

Every upload creates a new run_id and nothing can be deleted, so a product that was already
uploaded (local marker published_manifest.json) is refused.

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
from raster_utils import check_raster, sha256, write_sidecar

VERSION = "v1"
PROCESSING_VERSION = "m2_raster_v2"

S2 = "Sentinel-2 SR Harmonized (GEE COPERNICUS/S2_SR_HARMONIZED)"
LS = "Landsat 8/9 Collection 2 Level-2 (GEE)"
ERA5 = "ERA5-Land Daily Aggregated (via GEE), 2022-2025"
AHN = "AHN DTM/DSM 0.5 m via PDOK WCS (dtm_05m / dsm_05m)"
IMD = ("Copernicus CLMS Imperviousness Density 2024 (10 m), "
       "CLMS_NVLCC_IMD_S2024_R10m tiles E39N32 + E40N32, manual download job 17911")

# Licence wording follows docs/ATTRIBUTIONS.md
LIC_FREE = "Free & Open"
LIC_C3S = "Copernicus License"
LIC_CCBY = "CC BY 4.0"
LIC_CLMS = "Free & Open (Attribution Required)"

# name: (source_id, license, vmin, vmax, extra check kwargs)
PRODUCTS = {
    "ndvi": (S2, LIC_FREE, -1.0, 1.0, {}),
    "lst_c": (LS, LIC_FREE, -10.0, 60.0, {}),
    "water_mask": (S2 + ", SCL class 6", LIC_FREE, None, None,
                   {"dtype": "uint8", "nodata": 255, "allowed": {0, 1, 255}}),
    "rain_annual_mm": (ERA5, LIC_C3S, 0.0, None, {}),
    "rain_max_daily_mm": (ERA5, LIC_C3S, 0.0, None, {}),
    "air_no2": ("RIVM GCN WCS, layer gcn__conc_NO2_2025", LIC_CCBY, 0.0, None, {}),
    "air_pm25": ("RIVM GCN WCS, layer gcn__conc_PM25_2025", LIC_CCBY, 0.0, None, {}),
    "ndsm": (AHN + ", nDSM = DSM - DTM", LIC_CCBY, 0.0, None, {}),
    "flow_acc": (AHN + ", D8 flow accumulation (pysheds)", LIC_CCBY, 0.0, None, {}),
    "bluespot_depth": (AHN + ", filled DTM - original (pysheds)", LIC_CCBY, 0.0, None, {}),
    "canopy_fraction": (AHN + ", nDSM > 2 m", LIC_CCBY, 0.0, 1.0, {}),
    "imperviousness": (IMD, LIC_CLMS, 0.0, 100.0, {}),
}

NOTES = {
    "ndsm": [
        "Delivered at 5 m (ADR-019). Negative nDSM values set to 0 and flagged (see ndsm_qa_notes in qa_report.json).",
        "Extreme maxima were not independently verified.",
    ],
    "flow_acc": [
        "Screening only (ADR-010).",
        "Computed on the DTM after fill_depressions; NOT filtered (ADR-019). Flow paths inside polders are indicative only.",
    ],
    "bluespot_depth": [
        "Screening only (ADR-010).",
        "fill_depressions floods polders (below sea level); components larger than 1 ha are removed (ADR-019, approved by M0). No depth cap.",
    ],
    "canopy_fraction": ["Buildings NOT removed (M3 applies the M1 building mask)."],
    "imperviousness": [
        "Reference year 2024 (CLMS Imperviousness Density 2024, 10 m); 2018 version rejected by M0.",
        "Downloaded manually from the CLMS Data viewer (EU Login account needed); original zips kept unmodified in bronze.",
        "Reprojected locally from EPSG:3035 to EPSG:28992 with nearest neighbour (not 1:1 with the source grid).",
        "Validation status of the 2024 product was not verified by M2.",
        "No values > 100 occurred on the Golden Tile, so the out-of-coverage rule (>100 -> NoData) was not exercised.",
    ],
    "rain_annual_mm": ["ERA5-Land Daily 9000 m, 2022-2025 (ADR-018); CHIRPS does not cover NL."],
    "rain_max_daily_mm": ["p95 of days with >= 1 mm; ERA5-Land Daily 9000 m, 2022-2025 (ADR-018)."],
    "water_mask": ["uint8, NoData=255 (categorical exception in SCHEMA v1.1)."],
    "lst_c": [
        "Native 100 m (TIRS), delivered at 30 m.",
        "Pixels outside [-10, 60] degC were set to NoData (not clipped); see lst_qa_notes in qa_report.json.",
    ],
}


def refresh_imperviousness_sidecar(tif):
    """The sidecar is always rebuilt for imperviousness: any older one describes the rejected 2018 data."""
    return write_sidecar(
        tif,
        source_resolution_m=10,
        output_resolution_m=10,
        resampling_method="nearest (EPSG:3035 -> EPSG:28992)",
        acquisition_period="2024 (CLMS Imperviousness Density 2024)",
        processing_steps=[
            "Manual download of Imperviousness Density 2024 (10 m, EPSG:3035), tiles E39N32 and E40N32, kept unmodified in bronze",
            "Unzipped GeoTIFFs, reprojected EPSG:3035 -> EPSG:28992 (nearest) onto the Golden Tile 10 m grid, tiles mosaicked",
            "Codes > 100 and outside-area code 255 -> NoData (-9999)",
            "Converted to float32 COG (deflate)",
        ],
        effective_resolution_note=("Native 10 m; reprojected with nearest neighbour, "
                                   "so pixels are not 1:1 with the source EPSG:3035 grid."),
    )


def build(name):
    src_id, lic, vmin, vmax, kw = PRODUCTS[name]
    folder = SILVER / name
    tif = folder / f"{name}.tif"
    side = folder / f"{name}.json"
    if not tif.exists():
        raise SystemExit(f"{name}: missing {tif.name} in {folder}")
    if name == "imperviousness":
        side = refresh_imperviousness_sidecar(tif)
    if not side.exists():
        raise SystemExit(f"{name}: missing sidecar {side.name} in {folder}")

    try:
        from common.qa import qa_raster
    except ImportError as e:
        raise SystemExit(f"cannot import common.qa ({e}). If geopandas is missing: "
                         ".venv\\Scripts\\python.exe -m pip install geopandas")

    stats = check_raster(tif, vmin=vmin, vmax=vmax, **kw)  # raises on failure
    raster_qa = qa_raster(
        tif, name,
        expected_dtype=kw.get("dtype", "float32"),
        expected_nodata=float(kw.get("nodata", -9999.0)),
        value_range=(vmin, vmax),
    )
    sidecar = json.loads(side.read_text(encoding="utf-8"))
    digest = sha256(tif)
    if sidecar.get("checksum_sha256") != digest:
        raise SystemExit(f"{name}: sidecar checksum does not match the tif - regenerate the product/sidecar")
    with rasterio.open(tif) as ds:
        crs, dtype, nodata = str(ds.crs), ds.dtypes[0], ds.nodata

    notes = list(NOTES.get(name, []))
    if RUN_MODE == "sample":
        notes.append("Golden Tile sample extract only, not the full Randstad.")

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
        "checksum_sha256": digest,
        "qa_report_ref": "qa_report.json",
        "notes": notes,
    }
    qa = {
        "dataset_id": product["dataset_id"],
        "generated_at": now.isoformat(),
        "run_mode": RUN_MODE,
        "status": raster_qa["status"],
        "checks": {
            "cog_valid": raster_qa["cog_valid"],
            "crs": crs,
            "dtype": dtype,
            "nodata": nodata,
            "sidecar_present": True,
            "range_checked": [vmin, vmax],
        },
        "raster_qa": raster_qa,
        "stats": stats,
        "notes": notes,
    }
    extra_files = {"ndsm": ("ndsm_qa_notes", "ndsm_qa_notes.json"),
                   "lst_c": ("lst_qa_notes", "lst_qa_notes.json")}
    if name in extra_files:
        key, fname = extra_files[name]
        n = WORK / fname
        if n.exists():
            qa[key] = json.loads(n.read_text(encoding="utf-8"))
        else:
            print(f"   WARNING: {fname} not found, not embedded in qa_report.json")

    pj, qj = out / "product.json", out / "qa_report.json"
    pj.write_text(json.dumps(product, indent=2, ensure_ascii=False), encoding="utf-8")
    qj.write_text(json.dumps(qa, indent=2, default=str, ensure_ascii=False), encoding="utf-8")
    return [tif, side, pj, qj], product, stats, raster_qa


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
    if args.upload and RUN_MODE != "sample":
        raise SystemExit("upload refused: RUN_MODE is not 'sample' (prod needs M0 approval)")

    sys.path.insert(0, str(ROOT / "src"))
    if args.upload:
        _patch_lake()
    print(f"RUN_MODE={RUN_MODE}  mode={'UPLOAD' if args.upload else 'DRY RUN'}\n")

    for n in names:
        marker = WORK / "publish" / n / "published_manifest.json"
        if args.upload and marker.exists():
            raise SystemExit(f"{n}: already published (see {marker}). Re-upload refused: new run_id, no Delete.")
        files, product, stats, rqa = build(n)
        print(f"[{n}] checks OK  valid={rqa['valid_pixel_pct']}%  "
              f"min/mean/max={rqa['stats'].get('min')}/{rqa['stats'].get('mean')}/{rqa['stats'].get('max')}  "
              f"sha256={product['checksum_sha256'][:12]}...")
        if not args.upload:
            continue
        from common.lake import publish
        manifest = publish(
            "silver", f"rasters/{n}", files, "M2",
            extra={"product_version": VERSION, "processing_version": PROCESSING_VERSION},
            run_mode=RUN_MODE,
        )
        marker.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        print(f"   published -> {manifest['prefix']}  (run_id={manifest['run_id']})")

    print("\ndone." if args.upload else "\ndry run done. JSONs in data/m2/work/publish/<name>/")


if __name__ == "__main__":
    main()
