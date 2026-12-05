"""Publish M3 gold products with lake.publish() only (ADR-016). DRY RUN unless --upload.

    .venv/bin/python src/m3_fusion/publish_m3.py                        # plan all (sample -> gold/samples/master)
    .venv/bin/python src/m3_fusion/publish_m3.py --only master_table --upload
    RUN_MODE=prod .venv/bin/python src/m3_fusion/publish_m3.py          # plan prod (-> gold/master), uploads nothing
    RUN_MODE=prod .venv/bin/python src/m3_fusion/publish_m3.py --upload --confirm-prod   # only after M0's prod go

No Delete permission: each product is uploaded ONCE (data/m3/work/run_ids.json, prod: data/m3/prod/work/run_ids.json).
Refuses to upload while any input in source_run_ids is still 'local:' unless --allow-local-inputs (sample only).
Refuses a release whose qa_report run_mode differs from RUN_MODE. Prod also needs --confirm-prod and a PASS qa_report.
"""
import argparse
import json
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from dotenv import load_dotenv

from m3_utils import DATA, OUT, OWNER, ROOT, RUN_MODE, VERSION

PRODUCTS = {   # name -> (gold product path, data file)
    "h3_cells": ("master/h3_cells", "h3_cells.parquet"),
    "master_table": ("master/master_table", "master_table.parquet"),
    "building_cell_map": ("master/building_cell_map", "building_cell_map.parquet"),
}
LOG = DATA / "work" / "run_ids.json"


def hide(text):
    return re.sub(r"sig=[^&'\"\s]+", "sig=<hidden>", str(text))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--only", choices=sorted(PRODUCTS))
    ap.add_argument("--upload", action="store_true")
    ap.add_argument("--allow-local-inputs", action="store_true")
    ap.add_argument("--supersede", action="store_true",
                    help="publish a corrected new run of products already published (new run_id; old one is recorded)")
    ap.add_argument("--confirm-prod", action="store_true", help="required to upload with RUN_MODE=prod")
    args = ap.parse_args()
    prod = RUN_MODE == "prod"
    if prod and args.allow_local_inputs:
        raise SystemExit("--allow-local-inputs is sample only: prod inputs must be published silver runs")
    if prod and args.upload and not args.confirm_prod:
        raise SystemExit("RUN_MODE=prod uploads to gold/master (the production path): add --confirm-prod")
    load_dotenv(ROOT / ".env", override=True)
    log = json.loads(LOG.read_text(encoding="utf-8")) if LOG.exists() else []

    for name in [args.only] if args.only else list(PRODUCTS):
        product, data_name = PRODUCTS[name]
        d = OUT / name
        files = [d / data_name, d / "product.json", d / "qa_report.json"]
        for f in files:
            assert f.exists(), f"missing {f}: run the build script first"
        meta = json.loads((d / "product.json").read_text(encoding="utf-8"))
        qa = json.loads((d / "qa_report.json").read_text(encoding="utf-8"))
        if qa.get("checks", {}).get("missing_inputs"):
            raise SystemExit(f"{name}: INCOMPLETE, missing inputs {qa['checks']['missing_inputs']} - not publishable")
        if qa.get("run_mode") != RUN_MODE:
            raise SystemExit(f"{name}: qa_report run_mode={qa.get('run_mode')!r} but RUN_MODE={RUN_MODE!r} - "
                             "rebuild in this mode")
        if prod and qa.get("checks", {}).get("status") != "PASS":
            raise SystemExit(f"{name}: qa_report status {qa.get('checks', {}).get('status')!r} - prod needs PASS")
        local = [k for k, v in (meta.get("source_run_ids") or {}).items() if str(v).startswith("local:")]
        print(f"gold / {'' if prod else 'samples/'}{product}/run_id=<new>/  local inputs: {local or 'none'}")
        if meta.get("unavailable_inputs"):
            print(f"    DECLARED UNAVAILABLE (columns NULL for every cell): {meta['unavailable_inputs']}")
        for f in files:
            print(f"    {f.name:35} {f.stat().st_size / 1e6:8.2f} MB")
        prev = [e for e in log if e["requested"] == product]
        if prev and not args.supersede:
            print("    ALREADY UPLOADED", prev[-1]["run_id"], "-> skipped (use --supersede for a corrected run)")
            continue
        if not args.upload:
            continue
        if local and not args.allow_local_inputs:
            raise SystemExit(f"{name}: inputs {local} are not published runs; publish them first "
                             "or pass --allow-local-inputs (recorded in product.json)")
        import common.lake as lake
        t = time.time()
        try:
            m = lake.publish("gold", product, files, owner=OWNER, extra={"product_version": VERSION,
                                    **({"supersedes_run_id": prev[-1]["run_id"]} if prev else {})},
                             run_mode=RUN_MODE)
        except Exception as e:
            raise SystemExit(f"UPLOAD FAILED: {type(e).__name__} {hide(e)[:400]}") from None
        print(f"    UPLOADED {m['prefix']} ({time.time() - t:.0f} s)")
        log.append({"requested": product, "product": m["product"], "run_id": m["run_id"], "prefix": m["prefix"]})
        LOG.parent.mkdir(parents=True, exist_ok=True)
        LOG.write_text(json.dumps(log, indent=2))
    if not args.upload:
        print("DRY RUN: nothing uploaded")


if __name__ == "__main__":
    main()
