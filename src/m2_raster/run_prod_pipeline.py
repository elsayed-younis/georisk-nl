"""End-to-end M2 prod pipeline orchestrator for the Azure VM.

Runs cleanly on a fresh clone (downloads pinned AOI, generates hydrology tile plan,
fetches all API/GEE/WCS sources directly on the VM, produces masked COGs + sidecars
+ QA reports under data/m2/work/prod_products/, optionally archives raw files to
bronze and publishes silver products one by one).

Each step executes in its own subprocess so peak RAM stays bounded on a 16 GiB VM,
and every download/tile step resumes automatically from existing outputs.

Usage (on Azure VM):
  # Build + QA all 10 M3 products + dtm + terrain_rgb (no Azure upload yet)
  RUN_MODE=prod .venv/bin/python src/m2_raster/run_prod_pipeline.py

  # Build + QA all 12 Charter products + dtm + terrain_rgb, archive bronze & publish silver
  RUN_MODE=prod .venv/bin/python src/m2_raster/run_prod_pipeline.py --include-p2 --upload --confirm-prod
"""
import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from config import ROOT, RUN_MODE, WORK  # noqa: E402

HERE = Path(__file__).resolve().parent
PROD_ROOT = WORK / "prod_products"
NDSM_DIR = PROD_ROOT / "ndsm"
DTM_5M = NDSM_DIR / "dtm_5m.tif"
DTM_DIR = PROD_ROOT / "dtm"
HYDRO_TILES = WORK / "hydro_tiles"

M3_SILVER_PRODUCTS = [
    "air_no2",
    "air_pm25",
    "rain_annual_mm",
    "lst_c",
    "imperviousness",
    "dtm",
    "terrain_rgb",
    "flow_acc",
    "bluespot_depth",
    "ndsm",
    "canopy_fraction",
    "ndvi",
]
P2_SILVER_PRODUCTS = ["rain_max_daily_mm", "water_mask"]

M3_BRONZE_SOURCES = ["air", "rain_annual_mm", "lst", "imperviousness", "ahn", "ndvi"]
P2_BRONZE_SOURCES = ["rain_max_daily_mm", "water_mask"]


def build_commands(include_p2=False):
    """Return ordered list of (step_name, argv) to build and QA all prod deliverables."""
    py = sys.executable
    rain_only = ["rain_annual_mm", "rain_max_daily_mm"] if include_p2 else ["rain_annual_mm"]
    cmds = [
        ("aoi_fetch", [py, str(HERE / "aoi_fetch.py")]),
        ("hydro_plan", [py, str(HERE / "hydro_tiles_plan.py")]),
        ("air", [py, str(HERE / "export_air_prod.py"), "--out-root", str(PROD_ROOT)]),
        ("rain", [py, str(HERE / "export_rain_prod.py"), "--out-root", str(PROD_ROOT), "--only", *rain_only]),
        ("lst_c", [py, str(HERE / "export_lst_prod.py"), "--confirm-prod", "--out-dir", str(PROD_ROOT / "lst_c")]),
        ("imperviousness", [py, str(HERE / "export_imperviousness_prod.py"), "--confirm-prod",
                            "--out-dir", str(PROD_ROOT / "imperviousness")]),
        ("ahn_ndsm", [py, str(HERE / "export_ahn_prod.py"), "--confirm-prod", "--out-dir", str(NDSM_DIR)]),
        ("canopy_fraction", [py, str(HERE / "export_canopy_prod.py"), "--ndsm", str(NDSM_DIR / "ndsm.tif"),
                             "--out-dir", str(PROD_ROOT / "canopy_fraction")]),
        ("dtm", [py, str(HERE / "make_dtm_product.py"), "--src", str(DTM_5M),
                 "--notes", str(NDSM_DIR / "ndsm_qa_notes.json"), "--out-dir", str(DTM_DIR)]),
        ("terrain_rgb", [py, str(HERE / "make_terrain_rgb.py"), "--src", str(DTM_DIR / "dtm.tif"),
                         "--out-dir", str(PROD_ROOT / "terrain_rgb")]),
        ("hydro_tiles", [py, str(HERE / "hydro_tiles.py"), "--dtm", str(DTM_5M), "--out", str(HYDRO_TILES)]),
        ("hydro_mask", [py, str(HERE / "mask_hydro_prod.py"), "--tiles-dir", str(HYDRO_TILES),
                        "--dtm", str(DTM_5M), "--dtm-json", str(DTM_DIR / "dtm.json"),
                        "--out-root", str(PROD_ROOT)]),
        ("ndvi", [py, str(HERE / "export_ndvi_prod.py"), "--confirm-prod", "--out-dir", str(PROD_ROOT / "ndvi")]),
    ]
    if include_p2:
        cmds.append(("water_mask", [py, str(HERE / "export_water_mask_prod.py"), "--confirm-prod",
                                    "--out-dir", str(PROD_ROOT / "water_mask")]))
    cmds.append(("qa_summary", [py, str(HERE / "qa_summary_prod.py"), "--out", str(PROD_ROOT / "qa_summary.json")]))
    return cmds


def build_publish_commands(include_p2=False, skip_bronze=False, upload=False):
    """Return ordered list of (step_name, argv) for bronze archival and silver publishing."""
    py = sys.executable
    cmds = []
    if not skip_bronze:
        sources = M3_BRONZE_SOURCES + (P2_BRONZE_SOURCES if include_p2 else [])
        for src in sources:
            argv = [py, str(HERE / "bronze_upload.py"), "--prod", "--source", src]
            if upload:
                argv += ["--upload", "--confirm-prod"]
            cmds.append((f"bronze:{src}", argv))
    products = M3_SILVER_PRODUCTS + (P2_SILVER_PRODUCTS if include_p2 else [])
    for prod in products:
        argv = [py, str(HERE / "publish_m2.py"), "--prod", "--src-root", str(PROD_ROOT), "--only", prod]
        if upload:
            argv += ["--upload", "--confirm-prod"]
        cmds.append((f"silver:{prod}", argv))
    return cmds


def collect_run_ids(products):
    out = {}
    for prod in products:
        marker = WORK / "publish_prod" / prod / "published_manifest.json"
        if marker.exists():
            m = json.loads(marker.read_text(encoding="utf-8"))
            out[prod] = {"run_id": m.get("run_id"), "prefix": m.get("prefix")}
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--include-p2", action="store_true", help="also build/publish rain_max_daily_mm and water_mask")
    ap.add_argument("--only", nargs="*", help="run only matching step names (e.g. aoi_fetch air lst_c)")
    ap.add_argument("--skip-build", action="store_true", help="skip data build steps, run publish/QA only")
    ap.add_argument("--skip-bronze", action="store_true", help="skip bronze archival during publish phase")
    ap.add_argument("--upload", action="store_true", help="publish to Azure (requires RUN_MODE=prod and --confirm-prod)")
    ap.add_argument("--confirm-prod", action="store_true", help="confirm production Azure upload on VM")
    ap.add_argument("--dry-run", action="store_true", help="print commands without executing")
    a = ap.parse_args()

    if a.upload:
        if RUN_MODE != "prod":
            raise SystemExit("upload refused: RUN_MODE must be 'prod'")
        if not a.confirm_prod:
            raise SystemExit("upload refused: add --confirm-prod (VM prod pipeline only)")
    elif a.confirm_prod:
        raise SystemExit("--confirm-prod requires --upload")

    steps = []
    if not a.skip_build:
        steps += build_commands(include_p2=a.include_p2)
    steps += build_publish_commands(include_p2=a.include_p2, skip_bronze=a.skip_bronze, upload=a.upload)

    if a.only:
        wanted = set(a.only)
        steps = [(name, cmd) for name, cmd in steps if name in wanted]
        if not steps:
            raise SystemExit(f"no matching steps for {sorted(wanted)}")

    env = os.environ.copy()
    for name, cmd in steps:
        print(f"\n=== [{name}] {' '.join(cmd)}", flush=True)
        if not a.dry_run:
            subprocess.run(cmd, cwd=str(ROOT), env=env, check=True)

    if a.upload and not a.dry_run:
        products = M3_SILVER_PRODUCTS + (P2_SILVER_PRODUCTS if a.include_p2 else [])
        run_ids_path = PROD_ROOT / "published_run_ids.json"
        run_ids_path.write_text(json.dumps(collect_run_ids(products), indent=2), encoding="utf-8")
        print("\nwrote ->", run_ids_path)


if __name__ == "__main__":
    main()
