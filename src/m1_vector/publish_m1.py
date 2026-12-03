"""Publish M1 products with lake.publish() only (ADR-016). DRY RUN unless --upload is given.

    python src/m1_vector/publish_m1.py --only buildings                    # plan only
    python src/m1_vector/publish_m1.py --only buildings --upload           # real upload (sample mode)
    python src/m1_vector/publish_m1.py --only aoi --upload --confirm-prod  # production path

There is no Delete permission: every product is uploaded ONCE. data/m1/work/run_ids.json
remembers what was uploaded and the script refuses to upload the same product twice.
"""
import argparse
import json
import os
import re
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))

from dotenv import load_dotenv

from m1_utils import DATA, OUT, OWNER, ROOT, VERSION

# name: (container, product, folder under data/m1/out, data file, run mode)
PRODUCTS = {
    "bronze_buildings": ("bronze", "bag3d_lod13", "bag3d_lod13_extract",
                         "bag3d_lod13_utrecht_golden_tile_extract.parquet", "sample"),
    "buildings": ("silver", "vector/buildings", "buildings", "buildings.parquet", "sample"),
    "population": ("silver", "vector/population_100m", "population_100m", "population_100m.parquet", "sample"),
    "aoi": ("silver", "aoi/randstad_land", "aoi_randstad_land", "randstad_land.parquet", "prod"),
    "services": ("silver", "vector/services", "services", "services.parquet", "sample"),
    "green_public": ("silver", "vector/green_public", "green_public", "green_public.parquet", "sample"),
    "road_graph_drive": ("silver", "network/road_graph", "road_graph_drive", "road_graph_drive.graphml", "sample"),
    "hospital_drive": ("silver", "access/hospital_drive", "hospital_drive", "hospital_drive.parquet", "sample"),
}
LOG = DATA / "work" / "run_ids.json"


def hide(text):
    return re.sub(r"sig=[^&'\"\s]+", "sig=<hidden>", str(text))


def check_sas(container):
    p = urlsplit(os.getenv(f"AZURE_SAS_{container.upper()}", "").strip())
    assert p.scheme == "https" and p.netloc.endswith(".blob.core.windows.net"), f"{container}: bad host, check .env"
    assert p.path.strip("/") == container, f"{container}: path is {p.path}"
    assert "sig=" in p.query, f"{container}: no signature in the link"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", required=True, choices=sorted(PRODUCTS))
    ap.add_argument("--upload", action="store_true")
    ap.add_argument("--confirm-prod", action="store_true")
    ap.add_argument("--supersedes", metavar="RUN_ID",
                    help="publish a corrected new run of an already published product; must be its last run_id")
    args = ap.parse_args()

    load_dotenv(ROOT / ".env", override=True)
    container, product, folder, data_name, mode = PRODUCTS[args.only]
    d = OUT / folder
    files = [d / data_name, d / "product.json", d / "qa_report.json"]
    for f in files:
        assert f.exists(), f"missing {f}: run the build script first"
    check_sas(container)

    log = json.loads(LOG.read_text(encoding="utf-8")) if LOG.exists() else []
    target = product if (container == "bronze" or mode == "prod") else f"samples/{product}"
    print(f"{container} / {target}/run_id=<new>/   (run_mode={mode})")
    for f in files:
        print(f"    {f.name:55} {f.stat().st_size / 1e6:8.2f} MB")

    already = [e for e in log if e["container"] == container and e["requested"] == product]
    if already and args.supersedes != already[-1]["run_id"]:
        print("ALREADY UPLOADED:", already[-1]["run_id"], "-> skipped (never upload twice; "
              "use --supersedes <that run_id> for a corrected new run)")
        return
    if args.supersedes and not already:
        raise SystemExit("--supersedes given but this product was never uploaded from here")
    if not args.upload:
        print("DRY RUN: nothing uploaded")
        return
    if mode == "prod" and not args.confirm_prod:
        raise SystemExit("this product goes to the production path: add --confirm-prod")

    import common.lake as lake

    print("uploading ...", flush=True)
    t = time.time()
    try:
        m = lake.publish(container, product, files, owner=OWNER, extra={"product_version": VERSION,
                                                                       **({"supersedes_run_id": args.supersedes} if args.supersedes else {})},
                         run_mode=mode)
    except Exception as e:
        print("UPLOAD FAILED:", type(e).__name__, hide(e)[:400])
        raise SystemExit("stopped: do not run again before checking what happened") from None
    print(f"UPLOADED {m['prefix']} | run_id: {m['run_id']} | {time.time() - t:.0f} s", flush=True)
    LOG.parent.mkdir(parents=True, exist_ok=True)
    log.append({"container": container, "requested": product, "product": m["product"],
                "run_id": m["run_id"], "prefix": m["prefix"], "created_at": m["created_at"]})
    LOG.write_text(json.dumps(log, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
