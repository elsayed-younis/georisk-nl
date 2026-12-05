"""M2 bronze raw upload (sample mode).

Uploads RAW source downloads to bronze through lake.publish only
(no manual upload). Default is a dry-run: it lists what would be uploaded.
Add --upload to really publish.

Rules enforced here:
- RUN_MODE must be 'sample' (prod bronze upload is not built yet).
- A source that was already published is never uploaded again
  (marker: data/m2/work/publish_bronze/<source>/published_manifest.json).
- Two files with the same name in one source -> STOP (lake.publish keys
  blobs by file name only).
- Text/JSON files are scanned for secrets before upload.
- lake.publish writes _manifest.json and _SUCCESS itself; we do not.
- One lake.publish call per source, so all its files share one run_id.

Usage:
    .venv\\Scripts\\python.exe src\\m2_raster\\bronze_upload.py --source all
    .venv\\Scripts\\python.exe src\\m2_raster\\bronze_upload.py --source ahn
    .venv\\Scripts\\python.exe src\\m2_raster\\bronze_upload.py --source all --upload
"""
import argparse
import json
import sys
from pathlib import Path

import config  # loads .env and RUN_MODE (must come before lake)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src" / "common"))
import lake  # noqa: E402

BRONZE_LOCAL = ROOT / "data" / "m2" / "bronze"
MARKER_ROOT = ROOT / "data" / "m2" / "work" / "publish_bronze"


def _tif_source(folder, product, source_text, note):
    return {
        "dir": BRONZE_LOCAL / folder,
        "patterns": ["**/*.tif"],
        "product": f"samples/{product}",
        "extra": {"source": source_text, "note": note},
    }


NOTE = "raw Golden Tile download (12 H3 res 6 cells), uploaded as downloaded"

SOURCES = {
    "imperviousness": {
        "dir": BRONZE_LOCAL / "imperviousness_api" / "golden_tile",
        "patterns": ["task_*.zip", "request.json"],
        "product": "samples/m2_imperviousness",
        "extra": {
            "source": "CLMS API: Imperviousness Density 2024, 10 m, Europe (raw tiles, EPSG:3035)",
            "dataset_uid": "0b1406290f6948c6b8cfac829119610b",
            "note": "raw API download for the Golden Tile; tiles E39N32 + E40N32; "
                    "identical to manual job 17911 tiles; 255 = outside area",
        },
    },
    "ahn": _tif_source("ahn_sample_tiles", "m2_ahn",
                       "PDOK AHN WCS windows (DTM + DSM)", NOTE),
    "ndvi": _tif_source("ndvi_sample_tiles", "m2_ndvi",
                        "Google Earth Engine export windows (Sentinel-2 SR NDVI result)", NOTE),
    "lst": _tif_source("lst_sample_tiles", "m2_lst",
                       "Google Earth Engine export windows (Landsat 8/9 LST result)", NOTE),
    "water_mask": _tif_source("water_mask_sample_tiles", "m2_water_mask",
                              "Google Earth Engine export windows (Sentinel-2 SCL water result)", NOTE),
    "rain_annual_mm": _tif_source("rain_annual_mm_sample_tiles", "m2_rain_annual_mm",
                                  "Google Earth Engine export (ERA5-Land annual rain)", NOTE),
    "rain_max_daily_mm": _tif_source("rain_max_daily_mm_sample_tiles", "m2_rain_max_daily_mm",
                                     "Google Earth Engine export (ERA5-Land max daily rain)", NOTE),
    "air": _tif_source("air_sample", "m2_air",
                       "RIVM GCN air quality (NO2, PM2.5) WCS download", NOTE),
}

PROD_NOTE = "raw Randstad prod download, archived unmodified in bronze"


def _prod_tif_source(folder, product, source_text, note=PROD_NOTE):
    return {
        "dir": BRONZE_LOCAL / folder,
        "patterns": ["**/*.tif"],
        "product": product,
        "extra": {"source": source_text, "note": note},
    }


PROD_SOURCES = {
    "imperviousness": {
        "dir": BRONZE_LOCAL / "imperviousness_api" / "prod",
        "patterns": ["task_*.zip", "prod_requests.json"],
        "product": "m2_imperviousness",
        "extra": {
            "source": "CLMS API: Imperviousness Density 2024, 10 m, Europe (raw tiles, EPSG:3035)",
            "dataset_uid": "0b1406290f6948c6b8cfac829119610b",
            "note": PROD_NOTE,
        },
    },
    "ahn": _prod_tif_source("ahn_prod_tiles", "m2_ahn", "PDOK AHN WCS windows (DTM + DSM)"),
    "ndvi": _prod_tif_source("ndvi_prod_tiles", "m2_ndvi",
                             "Google Earth Engine export windows (Sentinel-2 SR NDVI result)"),
    "lst": _prod_tif_source("lst_prod_tiles", "m2_lst",
                            "Google Earth Engine export windows (Landsat 8/9 LST result)"),
    "water_mask": _prod_tif_source("water_mask_prod_tiles", "m2_water_mask",
                                   "Google Earth Engine export windows (Sentinel-2 SCL water result)"),
    "rain_annual_mm": _prod_tif_source("rain_annual_mm_prod_tiles", "m2_rain_annual_mm",
                                       "Google Earth Engine export (ERA5-Land annual rain)"),
    "rain_max_daily_mm": _prod_tif_source("rain_max_daily_mm_prod_tiles", "m2_rain_max_daily_mm",
                                          "Google Earth Engine export (ERA5-Land max daily rain)"),
    "air": _prod_tif_source("air_prod", "m2_air", "RIVM GCN air quality (NO2, PM2.5) WCS download"),
}

FORBIDDEN = [b"sig=", b"sv=20", b"private_key", b"BEGIN PRIVATE", b"access_token"]


def pick_files(spec):
    files = []
    for pat in spec["patterns"]:
        files += sorted(p for p in spec["dir"].glob(pat) if p.is_file())
    return files


def check_names(files, name):
    seen = {}
    for f in files:
        seen.setdefault(f.name, []).append(f)
    dups = {n: v for n, v in seen.items() if len(v) > 1}
    if dups:
        print(f"STOP [{name}]: duplicate file names (lake.publish would collide):")
        for n, v in list(dups.items())[:10]:
            print("   ", n, "x", len(v))
        sys.exit(1)


def scan_secrets(files):
    for f in files:
        if f.suffix.lower() in (".json", ".txt", ".md", ".csv"):
            data = f.read_bytes()
            for bad in FORBIDDEN:
                if bad in data:
                    sys.exit(f"STOP: {f.name} contains a forbidden marker ({bad!r}). Not uploading.")


def process(name, upload, prod=False):
    spec = (PROD_SOURCES if prod else SOURCES)[name]
    marker = (ROOT / "data" / "m2" / "work" / ("publish_bronze_prod" if prod else "publish_bronze")
              / name / "published_manifest.json")
    print(f"\n=== {name} ===")
    if marker.exists():
        print(f"already published (marker {marker.name}); skipped.")
        return None
    files = pick_files(spec)
    if not files:
        sys.exit(f"STOP [{name}]: no files found in {spec['dir']}")
    check_names(files, name)
    scan_secrets(files)

    total = sum(f.stat().st_size for f in files)
    print("container : bronze")
    print(f"product   : {spec['product']}")
    print(f"files     : {len(files)}  total {total / 1024 / 1024:.1f} MB")
    for f in files[:3]:
        print(f"  e.g.    : {f.name} ({f.stat().st_size} bytes)")

    if not upload:
        print("DRY-RUN: nothing uploaded.")
        return None

    manifest = lake.publish("bronze", spec["product"], files, owner="M2", extra=spec["extra"],
                            run_mode="prod" if prod else "sample")
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print("PUBLISHED")
    print("  prefix :", manifest["prefix"])
    print("  run_id :", manifest["run_id"])
    print("  files  :", len(manifest["files"]))
    print("  marker :", marker)
    return manifest


def check_bronze_gate(args, run_mode):
    if args.confirm_prod and not (args.prod and args.upload):
        raise SystemExit("--confirm-prod only works with --prod --upload")
    if not args.upload:
        return
    if args.prod:
        if run_mode != "prod":
            raise SystemExit(f"STOP: RUN_MODE={run_mode!r}; prod upload requires RUN_MODE=prod.")
        if not args.confirm_prod:
            raise SystemExit("STOP: prod bronze upload requires --confirm-prod.")
    elif run_mode != "sample":
        raise SystemExit(f"STOP: RUN_MODE={run_mode!r}; sample upload requires RUN_MODE=sample.")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", default="imperviousness", choices=sorted(SOURCES) + ["all"])
    ap.add_argument("--upload", action="store_true", help="really upload (default: dry-run)")
    ap.add_argument("--prod", action="store_true", help="archive prod raw downloads to bronze/m2_<source>")
    ap.add_argument("--confirm-prod", action="store_true", help="required for --prod --upload")
    a = ap.parse_args()

    check_bronze_gate(a, config.RUN_MODE)
    catalog = PROD_SOURCES if a.prod else SOURCES
    names = sorted(catalog) if a.source == "all" else [a.source]
    for n in names:
        process(n, a.upload, prod=a.prod)
    if not a.upload:
        print("\nDRY-RUN only. Add --upload to publish.")


if __name__ == "__main__":
    main()
