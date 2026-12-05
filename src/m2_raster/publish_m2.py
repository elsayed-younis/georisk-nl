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
from pathlib import Path

import rasterio

from config import ROOT, RUN_MODE, SILVER, WORK
from raster_utils import check_raster, sha256, write_sidecar

VERSION = "v1"
PROCESSING_VERSION = "m2_raster_v2"

S2 = "Sentinel-2 SR Harmonized (GEE COPERNICUS/S2_SR_HARMONIZED)"
LS_SAMPLE = ("Landsat 8/9 Collection 2 Level-2 Tier 1 (USGS), read from Microsoft Planetary Computer "
             "STAC landsat-c2-l2 (export_lst_pc.py)")
LS_PROD = "Landsat 8/9 Collection 2 Level-2 Tier 1 (USGS, via GEE export_lst_prod.py)"
ERA5 = "ERA5-Land Daily Aggregated (via GEE), 2022-2025"
AHN = "AHN DTM/DSM 0.5 m via PDOK WCS (dtm_05m / dsm_05m)"
IMD = ("Copernicus CLMS Imperviousness Density 2024 (10 m), "
       "CLMS_NVLCC_IMD_S2024_R10m tiles E39N32 + E40N32, manual download job 17911")
IMD_PROD = "Copernicus CLMS Imperviousness Density 2024 (10 m, EPSG:3035) via CLMS API"

# Licence wording follows docs/ATTRIBUTIONS.md
LIC_FREE = "Free & Open"
LIC_C3S = "Copernicus License"
LIC_CCBY = "CC BY 4.0"
LIC_CLMS = "Free & Open (Attribution Required)"

# name: (source_id, license, vmin, vmax, extra check kwargs)
PRODUCTS = {
    "ndvi": (S2, LIC_FREE, -1.0, 1.0, {}),
    "lst_c": (LS_SAMPLE, LIC_FREE, -10.0, 70.0, {}),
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

PROD_EXTRAS = {
    "dtm": ("AHN DTM 0.5 m via PDOK WCS (dtm_05m), delivered at 5 m", LIC_CCBY, None, None, {}),
    "terrain_rgb": ("AHN DTM 5 m via PDOK WCS (Mapbox Terrain-RGB PMTiles, zoom 8-13)", LIC_CCBY, None, None, {}),
}

NOTES = {
    "dtm": ["Intermediate/supporting 5 m bare-earth DTM COG masked to randstad_land + 500 m."],
    "terrain_rgb": [
        "Mapbox Terrain-RGB PNG tiles in PMTiles archive (zoom 8-13) for web 3D terrain display only.",
        "NoData (water gaps and outside the AOI) written as 0 m: display only, not for analysis.",
    ],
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
        "SCHEMA v1.1 range [-10, 70] degC; pixels outside are set to NoData (not clipped); see lst_qa_notes in qa_report.json.",
        "Supersedes run 20261121T150528946Z-a050, which used the old [-10, 60] range and set 10 real hot-roof pixels to NoData.",
        "Rebuilt without Google Earth Engine (export_lst_pc.py): same USGS C2 L2 Tier 1 scenes, same mask, formula and "
        "summer median; scene count can differ slightly from the GEE catalogue.",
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


# Products whose prod provenance is not settled yet: upload refused even with --confirm-prod.
PROD_BLOCKED = {}


def check_upload_gate(args, run_mode):
    """Raise SystemExit for any flag combination that must not reach the lake."""
    if args.prod:
        if not args.src_root:
            raise SystemExit("--prod needs --src-root")
    elif args.src_root:
        raise SystemExit("--src-root only works with --prod")
    if args.confirm_prod and not (args.prod and args.upload):
        raise SystemExit("--confirm-prod only works with --prod --upload")
    if not args.upload:
        return
    if not args.prod:
        if run_mode != "sample":
            raise SystemExit("upload refused: RUN_MODE is not 'sample' (use --prod for prod products)")
        return
    if not args.confirm_prod:
        raise SystemExit("prod upload refused: add --confirm-prod (only after M0's go)")
    if run_mode != "prod":
        raise SystemExit("prod upload refused: RUN_MODE must be 'prod'")
    if not args.only:
        raise SystemExit("prod upload refused: one product at a time (--only <name>)")
    if args.only in PROD_BLOCKED:
        raise SystemExit(f"prod upload refused for {args.only}: {PROD_BLOCKED[args.only]}")


def _build_terrain_rgb(folder, prod):
    pmtiles_path = folder / "terrain_rgb.pmtiles"
    qa_src_path = folder / "qa_report.json"
    if not pmtiles_path.exists():
        raise SystemExit(f"terrain_rgb: missing {pmtiles_path}")
    if not qa_src_path.exists():
        raise SystemExit(f"terrain_rgb: missing {qa_src_path}")
    qa_src = json.loads(qa_src_path.read_text(encoding="utf-8"))
    digest = sha256(pmtiles_path)
    if qa_src.get("checksum_sha256") != digest:
        raise SystemExit("terrain_rgb: qa_report checksum does not match terrain_rgb.pmtiles")
    from pmtiles.reader import MmapSource, Reader
    with open(pmtiles_path, "rb") as f:
        hdr = Reader(MmapSource(f)).header()
    assert hdr.get("max_zoom", 0) >= hdr.get("min_zoom", 0), "terrain_rgb: invalid zoom range"

    now = datetime.now(timezone.utc)
    out = WORK / ("publish_prod" if prod else "publish") / "terrain_rgb"
    out.mkdir(parents=True, exist_ok=True)
    src_id, lic, _, _, _ = PROD_EXTRAS["terrain_rgb"]
    notes = list(NOTES["terrain_rgb"])
    product = {
        "dataset_id": "silver/tiles/terrain_rgb",
        "owner_module": "M2",
        "source_id": src_id,
        "crs": "EPSG:3857",
        "temporal_reference": "AHN as served by PDOK WCS (dtm_05m)",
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
        "run_mode": "prod" if prod else RUN_MODE,
        "status": "PASS",
        "source_dir": str(folder),
        **qa_src,
        "notes": list(dict.fromkeys(notes + qa_src.get("notes", []))),
    }
    pj, qj = out / "product.json", out / "qa_report.json"
    pj.write_text(json.dumps(product, indent=2, ensure_ascii=False), encoding="utf-8")
    qj.write_text(json.dumps(qa, indent=2, ensure_ascii=False), encoding="utf-8")
    rqa = {
        "valid_pixel_pct": 100.0,
        "stats": {"min": f"z{qa_src['zoom'][0]}", "mean": f"{qa_src['tiles']} tiles", "max": f"z{qa_src['zoom'][1]}"},
    }
    return [pmtiles_path, pj, qj], product, {}, rqa


def build(name, src_root=None, prod=False):
    catalog = {**PRODUCTS, **PROD_EXTRAS} if prod else PRODUCTS
    src_id, lic, vmin, vmax, kw = catalog[name]
    folder = SILVER / name
    if src_root is not None:  # prod dry run: products live outside silver
        src_root = Path(src_root)
        if name == "terrain_rgb":
            folder = src_root / name if (src_root / name / "terrain_rgb.pmtiles").exists() else src_root
        else:
            folder = src_root / name if (src_root / name / f"{name}.tif").exists() else src_root
    if name == "terrain_rgb":
        return _build_terrain_rgb(folder, prod)

    run_mode = "prod" if prod else RUN_MODE
    tif = folder / f"{name}.tif"
    side = folder / f"{name}.json"
    if not tif.exists():
        raise SystemExit(f"{name}: missing {tif.name} in {folder}")
    if name == "imperviousness" and not prod:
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
    if prod and name == "lst_c":
        src_id = LS_PROD
        notes = [
            "Native 100 m (TIRS), delivered at 30 m.",
            "SCHEMA v1.1 range [-10, 70] degC; pixels outside are set to NoData (not clipped); see lst_qa_notes in qa_report.json.",
            "Computed in Google Earth Engine (export_lst_prod.py, USGS Landsat 8/9 C2 L2 Tier 1, Jun-Aug 2022-2026).",
        ]
    if prod and name == "imperviousness":
        src_id = IMD_PROD
        notes = [
            "Reference year 2024 (CLMS Imperviousness Density 2024, 10 m); 2018 version rejected by M0.",
            "Downloaded via CLMS API (export_imperviousness_prod.py); raw tiles archived in bronze.",
            "Reprojected from EPSG:3035 to EPSG:28992 with nearest neighbour (not 1:1 with the source grid).",
        ]
    if run_mode == "sample":
        notes.append("Golden Tile sample extract only, not the full Randstad.")

    prod_qa_src = {}
    if prod and (folder / "qa_report.json").exists():
        prod_qa_src = json.loads((folder / "qa_report.json").read_text(encoding="utf-8"))
        notes = list(dict.fromkeys(notes + prod_qa_src.get("notes", [])))

    now = datetime.now(timezone.utc)
    out = WORK / ("publish_prod" if prod else "publish") / name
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
        "run_mode": run_mode,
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
    if prod:
        qa["source_dir"] = str(folder)
        for k in ("coverage", "tiles_outside_dtm", "depth_review", "source_notes"):
            if k in prod_qa_src:
                qa[k] = prod_qa_src[k]
    extra_files = {"ndsm": ("ndsm_qa_notes", "ndsm_qa_notes.json"),
                   "lst_c": ("lst_qa_notes", "lst_qa_notes.json")}
    if name in extra_files:
        key, fname = extra_files[name]
        n = (folder if prod else WORK) / fname
        if n.exists():
            qa[key] = json.loads(n.read_text(encoding="utf-8"))
        else:
            print(f"   WARNING: {fname} not found, not embedded in qa_report.json")

    pj, qj = out / "product.json", out / "qa_report.json"
    pj.write_text(json.dumps(product, indent=2, ensure_ascii=False), encoding="utf-8")
    qj.write_text(json.dumps(qa, indent=2, default=str, ensure_ascii=False), encoding="utf-8")
    return [tif, side, pj, qj], product, stats, raster_qa


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--upload", action="store_true")
    ap.add_argument("--only", default=None)
    ap.add_argument("--prod", action="store_true", help="prod products (dry run unless --upload --confirm-prod)")
    ap.add_argument("--confirm-prod", action="store_true", help="only after M0 go")
    ap.add_argument("--src-root", default=None,
                    help="folder with the prod products (<root>/<name>/<name>.tif or <root>/<name>.tif)")
    args = ap.parse_args()

    catalog = {**PRODUCTS, **PROD_EXTRAS} if args.prod else PRODUCTS
    names = [args.only] if args.only else list(PRODUCTS)
    for n in names:
        if n not in catalog:
            raise SystemExit(f"unknown product {n}")
    check_upload_gate(args, RUN_MODE)

    sys.path.insert(0, str(ROOT / "src"))
    print(f"RUN_MODE={RUN_MODE}  mode={'UPLOAD' if args.upload else 'DRY RUN'}\n")

    for n in names:
        marker = WORK / ("publish_prod" if args.prod else "publish") / n / "published_manifest.json"
        if args.upload and marker.exists():
            raise SystemExit(f"{n}: already published (see {marker}). Re-upload refused: new run_id, no Delete.")
        files, product, stats, rqa = build(n, args.src_root, args.prod)
        print(f"[{n}] checks OK  valid={rqa['valid_pixel_pct']}%  "
              f"min/mean/max={rqa['stats'].get('min')}/{rqa['stats'].get('mean')}/{rqa['stats'].get('max')}  "
              f"sha256={product['checksum_sha256'][:12]}...")
        if not args.upload:
            continue
        from common.lake import publish
        target = "tiles/terrain_rgb" if n == "terrain_rgb" else f"rasters/{n}"
        manifest = publish(
            "silver", target, files, "M2",
            extra={"product_version": VERSION, "processing_version": PROCESSING_VERSION},
            run_mode=RUN_MODE,
        )
        marker.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        print(f"   published -> {manifest['prefix']}  (run_id={manifest['run_id']})")

    print("\ndone." if args.upload else f"\ndry run done. JSONs in data/m2/work/{'publish_prod' if args.prod else 'publish'}/<name>/")


if __name__ == "__main__":
    main()
