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


def process(name, upload):
    spec = SOURCES[name]
    marker = MARKER_ROOT / name / "published_manifest.json"
    print(f"\n=== {name} ===")
    if marker.exists():
        print(f"already published (marker {marker.name}); skipped.")
        return
    files = pick_files(spec)
    if not files:
        sys.exit(f"STOP [{name}]: no files found in {spec['dir']}")
    check_names(files, name)
    scan_secrets(files)

    total = sum(f.stat().st_size for f in files)
    print(f"container : bronze")
    print(f"product   : {spec['product']}")
    print(f"files     : {len(files)}  total {total / 1024 / 1024:.1f} MB")
    for f in files[:3]:
        print(f"  e.g.    : {f.name} ({f.stat().st_size} bytes)")

    if not upload:
        print("DRY-RUN: nothing uploaded.")
        return

    manifest = lake.publish("bronze", spec["product"], files, owner="M2", extra=spec["extra"])
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print("PUBLISHED")
    print("  prefix :", manifest["prefix"])
    print("  run_id :", manifest["run_id"])
    print("  files  :", len(manifest["files"]))
    print("  marker :", marker)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", default="imperviousness", choices=sorted(SOURCES) + ["all"])
    ap.add_argument("--upload", action="store_true", help="really upload (default: dry-run)")
    a = ap.parse_args()

    if config.RUN_MODE != "sample":
        sys.exit(f"STOP: RUN_MODE={config.RUN_MODE!r}; this script only supports 'sample'.")

    names = sorted(SOURCES) if a.source == "all" else [a.source]
    for n in names:
        process(n, a.upload)
    if not a.upload:
        print("\nDRY-RUN only. Add --upload to publish.")


if __name__ == "__main__":
    main()
