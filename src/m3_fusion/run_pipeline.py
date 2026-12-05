"""M3 -> M4 chain in one command (RUN_MODE=sample on a laptop, RUN_MODE=prod on the Azure VM).

Check stage (default, uploads nothing):
  m3_fetch   fetch_inputs.py        pinned silver runs -> data/m3[/prod]/in (SHA-256 checked)
  m3_cells   build_cells.py         h3_cells
  m3_master  build_master.py        master_table + building_cell_map + QA (prod: tile by tile, resumes from the cache)
  m3_plan    publish_m3.py          dry run: what would go to gold, and every publish gate
  m4_local   fetch_master.py --local   the master table just built, marked local:<sha> (not publishable)
  m4_build   build_risk.py          final_livability_table + QA on that table
  m4_report  report_m4.py           indicator diagnostics
So M4 is checked on the new master table BEFORE anything is uploaded: the lake has no Delete.

Upload stage (--upload; prod also needs --confirm-prod), only after a check stage whose M3 and M4 QA are PASS:
  m3_publish publish_m3.py --upload
  m4_fetch   fetch_master.py --run-id <master_table run just published>
  m4_build, m4_report, m4_publish
publish_m3.py / publish_m4.py know what is already uploaded from data/m3[/prod]/work/run_ids.json and
data/m4[/prod]/work/run_ids.json on this machine: a corrected run (--supersede) must start from the checkout that
holds those logs, otherwise the superseded run_id is not recorded. --m3-only master_table keeps a corrected run
from re-uploading h3_cells and building_cell_map.
The run_ids are printed and written to data/m3[/prod]/work/chain_run_ids.json. Afterwards pin the master_table
run_id in config/m4_inputs.yaml and post the run_ids on the coordination issue.

    RUN_MODE=prod .venv/bin/python src/m3_fusion/run_pipeline.py                          # check stage
    RUN_MODE=prod .venv/bin/python src/m3_fusion/run_pipeline.py --upload --confirm-prod  # check stage + upload
    .venv/bin/python src/m3_fusion/run_pipeline.py --only m3_master m4_local m4_build     # some steps (sample)
    .venv/bin/python src/m3_fusion/run_pipeline.py --dry-run --upload                     # print the commands
"""
import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from m3_utils import DATA, OUT, ROOT, RUN_MODE, sha256  # noqa: E402

M3 = Path(__file__).resolve().parent
M4 = ROOT / "src" / "m4_risk"
M4_DATA = ROOT / "data" / "m4" / ("prod" if RUN_MODE == "prod" else "")
CHECK = ["m3_fetch", "m3_cells", "m3_master", "m3_plan", "m4_local", "m4_build", "m4_report"]
UPLOAD = ["m3_publish", "m4_fetch", "m4_build", "m4_report", "m4_publish"]


def qa_status(folder):
    f = Path(folder) / "qa_report.json"
    return json.loads(f.read_text(encoding="utf-8")).get("checks", {}).get("status") if f.exists() else None


def published_master_run_id():
    """run_id of the last master_table upload recorded by publish_m3.py."""
    log = DATA / "work" / "run_ids.json"
    done = [e for e in (json.loads(log.read_text(encoding="utf-8")) if log.exists() else [])
            if e["requested"] == "master/master_table"]
    if not done:
        raise SystemExit(f"no master_table upload in {log}: m3_publish has not run")
    return done[-1]["run_id"]


def command(step, args, dry_run=False):
    py = sys.executable
    pub = (["--upload"] + (["--confirm-prod"] if args.confirm_prod else [])
           + (["--supersede"] if args.supersede else []))
    if step == "m4_fetch":
        rid = "<master_table run_id>" if dry_run else published_master_run_id()
        return [py, str(M4 / "fetch_master.py"), "--run-id", rid]
    return {
        "m3_fetch": [py, str(M3 / "fetch_inputs.py")],
        "m3_cells": [py, str(M3 / "build_cells.py")],
        "m3_master": [py, str(M3 / "build_master.py")],
        "m3_plan": [py, str(M3 / "publish_m3.py")] + (["--supersede"] if args.supersede else []),
        "m3_publish": [py, str(M3 / "publish_m3.py")] + pub
                      + (["--allow-local-inputs"] if args.allow_local_inputs else [])
                      + (["--only", args.m3_only] if args.m3_only else []),
        "m4_local": [py, str(M4 / "fetch_master.py"), "--local"],
        "m4_build": [py, str(M4 / "build_risk.py")],
        "m4_report": [py, str(M4 / "report_m4.py")],
        "m4_publish": [py, str(M4 / "publish_m4.py")] + pub,
    }[step]


def check_gate():
    """Before anything is uploaded: both QA reports of the check stage are PASS, and the M4 check was made on the
    master table that is about to go up (not on an older build)."""
    m4 = M4_DATA / "out" / "final_livability_table"
    got = {"master_table": qa_status(OUT / "master_table"),
           "final_livability_table (on the local master table)": qa_status(m4)}
    bad = {k: v for k, v in got.items() if v != "PASS"}
    if bad:
        raise SystemExit(f"upload refused: QA is not PASS for {bad}; nothing was uploaded")
    table = OUT / "master_table" / "master_table.parquet"
    want = f"local:{sha256(table)[:12]}"
    meta = json.loads((m4 / "product.json").read_text(encoding="utf-8")) if (m4 / "product.json").exists() else {}
    seen = (meta.get("source_run_ids") or {}).get("master_table")
    if seen != want:
        raise SystemExit(f"upload refused: M4 was checked on {seen!r}, the master table to upload is {want}; "
                         "run the m4_local and m4_build steps again; nothing was uploaded")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--upload", action="store_true", help="after the check stage, publish M3 then M4 to gold")
    ap.add_argument("--confirm-prod", action="store_true", help="required with --upload when RUN_MODE=prod")
    ap.add_argument("--supersede", action="store_true", help="publish corrected new runs of products already uploaded")
    ap.add_argument("--allow-local-inputs", action="store_true", help="sample only, passed to publish_m3.py")
    ap.add_argument("--m3-only", choices=["h3_cells", "master_table", "building_cell_map"],
                    help="upload only this M3 product (publish_m3.py --only), e.g. a corrected master_table")
    ap.add_argument("--only", nargs="*", help=f"run only these steps: {' '.join(CHECK + UPLOAD[:2] + UPLOAD[-1:])}")
    ap.add_argument("--dry-run", action="store_true", help="print the commands, run nothing")
    a = ap.parse_args(argv)
    if a.upload and RUN_MODE == "prod" and not a.confirm_prod:
        raise SystemExit("RUN_MODE=prod uploads to gold (the production path): add --confirm-prod")
    if a.confirm_prod and not a.upload:
        raise SystemExit("--confirm-prod requires --upload")
    if a.allow_local_inputs and RUN_MODE == "prod":
        raise SystemExit("--allow-local-inputs is sample only: prod inputs must be published silver runs")

    steps = CHECK + (UPLOAD if a.upload else [])
    if a.only:
        unknown = sorted(set(a.only) - set(CHECK + UPLOAD))
        if unknown:
            raise SystemExit(f"unknown steps {unknown}")
        if not a.upload and set(a.only) & {"m3_publish", "m4_fetch", "m4_publish"}:
            raise SystemExit("m3_publish / m4_fetch / m4_publish need --upload")
        steps = [s for s in steps if s in a.only]     # m4_build / m4_report belong to both stages: kept in both

    print(f"RUN_MODE={RUN_MODE}  steps: {' '.join(steps)}", flush=True)
    env = os.environ.copy()
    for step in steps:
        if step == "m3_publish" and not a.dry_run:    # nothing goes up unless M3 and M4 (on the local table) are PASS
            check_gate()
        cmd = command(step, a, a.dry_run)
        print(f"\n=== [{step}] {' '.join(cmd)}", flush=True)
        if not a.dry_run:
            subprocess.run(cmd, cwd=str(ROOT), env=env, check=True)

    if a.upload and not a.dry_run:
        logs = {"m3": DATA / "work" / "run_ids.json", "m4": M4_DATA / "work" / "run_ids.json"}
        runs = {k: json.loads(f.read_text(encoding="utf-8")) for k, f in logs.items() if f.exists()}
        out = DATA / "work" / "chain_run_ids.json"
        out.write_text(json.dumps(runs, indent=2), encoding="utf-8")
        print(f"\nwrote -> {out}\nnext: pin master_table run_id {published_master_run_id()} in config/m4_inputs.yaml "
              f"({RUN_MODE}) and post the run_ids on the coordination issue", flush=True)


if __name__ == "__main__":
    main()
