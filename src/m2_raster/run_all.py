"""Run the whole M2 raster pipeline, in order.

Steps:
  aoi        fetch_aoi.py            Utrecht boundary from PDOK
  ndvi       export_ndvi.py          \\
  lst        export_lst.py            | raw GEE layers -> data/m2/bronze/
  soil       export_soil_moisture.py  |
  lights     export_night_lights.py  /
  ahn        download_ahn.py         AHN DTM tiles at 5 m -> data/m2/bronze/ahn_dtm_5m/
  mosaic     build_dtm_mosaic.py     tiles -> one DTM
  flowacc    compute_flow_acc.py     pysheds D8 on the 5 m DTM
  aggregate  aggregate_flow_acc.py   5 m -> 10 m (max, m2)
  cogs       make_cogs.py            unify + validated COGs -> data/m2/silver/

Existing outputs are kept: the AOI, the GEE exports and the AHN tiles are skipped when
they already exist (use --force to redo the AOI and the GEE exports).

Usage (from anywhere):
    .venv\\Scripts\\python.exe src\\m2_raster\\run_all.py [--force] [--from STEP]
"""
import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]          # repo root: scripts use paths relative to it
os.chdir(ROOT)
sys.path.insert(0, str(HERE))

from config import AOI_PATH  # noqa: E402

# (name, script, accepts --force)
STEPS = [
    ("aoi", "fetch_aoi.py", False),
    ("ndvi", "export_ndvi.py", True),
    ("lst", "export_lst.py", True),
    ("soil", "export_soil_moisture.py", True),
    ("lights", "export_night_lights.py", True),
    ("ahn", "download_ahn.py", False),
    ("mosaic", "build_dtm_mosaic.py", False),
    ("flowacc", "compute_flow_acc.py", False),
    ("aggregate", "aggregate_flow_acc.py", False),
    ("cogs", "make_cogs.py", False),
]

parser = argparse.ArgumentParser(description="Run the M2 raster pipeline")
parser.add_argument("--force", action="store_true",
                    help="redo the AOI and overwrite the raw GEE exports")
parser.add_argument("--from", dest="start", choices=[s[0] for s in STEPS], default=STEPS[0][0],
                    help="resume from this step")
args = parser.parse_args()

names = [s[0] for s in STEPS]
t_all = time.time()
for name, script, takes_force in STEPS[names.index(args.start):]:
    print(f"\n{'=' * 8} {name}: {script} {'=' * 8}", flush=True)
    if name == "aoi" and AOI_PATH.exists() and not args.force:
        print(f"exists, skipped (use --force to redo): {AOI_PATH}")
        continue
    cmd = [sys.executable, str(HERE / script)]
    if args.force and takes_force:
        cmd.append("--force")
    t0 = time.time()
    result = subprocess.run(cmd, cwd=ROOT)
    if result.returncode != 0:
        print(f"\nSTEP FAILED: {name} ({script}), exit code {result.returncode}")
        print(f"Fix it, then resume with: --from {name}")
        sys.exit(result.returncode)
    print(f"-- {name} done in {time.time() - t0:.0f} s")

print(f"\nPipeline finished in {time.time() - t_all:.0f} s")
