"""M2 bronze raw upload (sample mode).

Uploads RAW source downloads to bronze through lake.publish only
(no manual upload). Default is a dry-run: it lists what would be uploaded.
Add --upload to really publish.

Rules enforced here:
- RUN_MODE must be 'sample' (prod bronze upload is not built yet).
- A source that was already published is never uploaded again
  (marker: data/m2/work/publish_bronze/<source>/published_manifest.json).
- Text/JSON files are scanned for secrets before upload.
- lake.publish writes _manifest.json and _SUCCESS itself; we do not.

Usage:
    .venv\\Scripts\\python.exe src\\m2_raster\\bronze_upload.py --source imperviousness
    .venv\\Scripts\\python.exe src\\m2_raster\\bronze_upload.py --source imperviousness --upload
"""
import argparse
import json
import sys
from pathlib import Path

import config  # loads .env and RUN_MODE (must come before lake)

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src" / "common"))
import lake  # noqa: E402

MARKER_ROOT = ROOT / "data" / "m2" / "work" / "publish_bronze"

SOURCES = {
    "imperviousness": {
        "dir": ROOT / "data" / "m2" / "bronze" / "imperviousness_api" / "golden_tile",
        "patterns": ["task_*.zip", "request.json"],
        "product": "samples/m2_imperviousness",
        "extra": {
            "source": "CLMS API: Imperviousness Density 2024, 10 m, Europe (raw tiles, EPSG:3035)",
            "dataset_uid": "0b1406290f6948c6b8cfac829119610b",
            "note": "raw API download for the Golden Tile; tiles E39N32 + E40N32; "
                    "identical to manual job 17911 tiles; 255 = outside area",
        },
    },
}

FORBIDDEN = [b"sig=", b"sv=20", b"private_key", b"BEGIN PRIVATE", b"access_token"]


def pick_files(spec):
    files = []
    for pat in spec["patterns"]:
        files += sorted(spec["dir"].glob(pat))
    return files


def scan_secrets(files):
    for f in files:
        if f.suffix.lower() in (".json", ".txt", ".md", ".csv"):
            data = f.read_bytes()
            for bad in FORBIDDEN:
                if bad in data:
                    sys.exit(f"STOP: {f.name} contains a forbidden marker ({bad!r}). Not uploading.")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", default="imperviousness", choices=sorted(SOURCES))
    ap.add_argument("--upload", action="store_true", help="really upload (default: dry-run)")
    a = ap.parse_args()

    if config.RUN_MODE != "sample":
        sys.exit(f"STOP: RUN_MODE={config.RUN_MODE!r}; this script only supports 'sample'.")

    spec = SOURCES[a.source]
    marker = MARKER_ROOT / a.source / "published_manifest.json"
    if marker.exists():
        sys.exit(f"STOP: {a.source} already published (see {marker}). No re-upload.")

    files = pick_files(spec)
    if not files:
        sys.exit(f"STOP: no files found in {spec['dir']}")
    scan_secrets(files)

    print(f"source    : {a.source}")
    print(f"container : bronze")
    print(f"product   : {spec['product']}")
    print(f"run mode  : {config.RUN_MODE}")
    total = 0
    for f in files:
        total += f.stat().st_size
        print(f"  file    : {f.name} ({f.stat().st_size} bytes)")
    print(f"total     : {total} bytes")

    if not a.upload:
        print("\nDRY-RUN only. Nothing uploaded. Add --upload to publish.")
        return

    manifest = lake.publish("bronze", spec["product"], files, owner="M2", extra=spec["extra"])
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print("\nPUBLISHED")
    print("  prefix :", manifest["prefix"])
    print("  run_id :", manifest["run_id"])
    for e in manifest["files"]:
        print(f"  {e['name']}  {e['bytes']} bytes  sha256={e['sha256'][:12]}...")
    print("  marker :", marker)


if __name__ == "__main__":
    main()
