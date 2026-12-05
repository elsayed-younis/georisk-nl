"""Publish gold/risk/final_livability_table with lake.publish() only (ADR-016). DRY RUN unless --upload.

    .venv/bin/python src/m4_risk/publish_m4.py                                   # plan sample
    .venv/bin/python src/m4_risk/publish_m4.py --upload                          # -> gold/samples/risk/...
    RUN_MODE=prod .venv/bin/python src/m4_risk/publish_m4.py                     # plan prod, uploads nothing
    RUN_MODE=prod .venv/bin/python src/m4_risk/publish_m4.py --upload --confirm-prod   # only after M0's prod go

No Delete permission and no overwrite: each product is uploaded ONCE per mode (data/m4[/prod]/work/run_ids.json).
A corrected build goes up as a NEW run_id with --supersede (the old run_id is recorded in the manifest).
Refuses: QA not PASS, qa_report run_mode != RUN_MODE, build older than config/scoring.yaml (model_version),
a build on a local master table (fetch_master.py --local), prod without --confirm-prod.
"""
import argparse
import json
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from dotenv import load_dotenv

from m4_utils import OWNER, PRODUCT, ROOT, VERSION, model_version, paths, run_mode

NAME = "final_livability_table"


def hide(text):
    return re.sub(r"sig=[^&'\"\s]+", "sig=<hidden>", str(text))


def plan(out_dir, log, supersede, mode="sample"):
    """Return (files, previous_entry, reason_to_skip_or_None). Raises SystemExit on unpublishable builds."""
    files = [out_dir / f"{NAME}.parquet", out_dir / "product.json", out_dir / "qa_report.json"]
    for f in files:
        if not f.exists():
            raise SystemExit(f"missing {f}: run build_risk.py first")
    meta = json.loads((out_dir / "product.json").read_text(encoding="utf-8"))
    qa = json.loads((out_dir / "qa_report.json").read_text(encoding="utf-8"))
    if qa.get("checks", {}).get("status") != "PASS":
        raise SystemExit(f"QA status {qa.get('checks', {}).get('status')!r}: not publishable")
    if qa.get("run_mode", "sample") != mode:
        raise SystemExit(f"build is {qa.get('run_mode')!r} but RUN_MODE={mode}: rebuild in this mode")
    src_run = str((meta.get("source_run_ids") or {}).get("master_table", ""))
    if src_run.startswith("local:"):
        raise SystemExit(f"built on a local master table ({src_run}, pre-publish check): fetch the published run "
                         "with fetch_master.py and rebuild")
    if meta.get("model_version") != model_version():
        raise SystemExit("config/scoring.yaml changed since the build (model_version differs): rebuild first")
    prev = [e for e in log if e["requested"] == PRODUCT]
    if prev and not supersede:
        return files, prev[-1], f"ALREADY UPLOADED {prev[-1]['run_id']} -> skipped (use --supersede for a corrected run)"
    return files, (prev[-1] if prev else None), None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--upload", action="store_true")
    ap.add_argument("--supersede", action="store_true",
                    help="publish a corrected new run (new run_id; the previous run_id is recorded)")
    ap.add_argument("--confirm-prod", action="store_true", help="required to upload with RUN_MODE=prod")
    args = ap.parse_args()
    mode = run_mode()
    if mode == "prod" and args.upload and not args.confirm_prod:
        raise SystemExit("RUN_MODE=prod uploads to gold/risk (the production path): add --confirm-prod")
    load_dotenv(ROOT / ".env", override=False)
    _, out_dir, work = paths(mode)
    log_file = work / "run_ids.json"
    log = json.loads(log_file.read_text(encoding="utf-8")) if log_file.exists() else []

    files, prev, skip = plan(out_dir / NAME, log, args.supersede, mode)
    print(f"gold / {'samples/' if mode == 'sample' else ''}{PRODUCT}/run_id=<new>/   (RUN_MODE={mode})")
    for f in files:
        print(f"    {f.name:35} {f.stat().st_size / 1e6:8.2f} MB")
    if skip:
        print("    " + skip)
    elif args.upload:
        import common.lake as lake
        t = time.time()
        meta = json.loads(files[1].read_text(encoding="utf-8"))
        extra = {"product_version": VERSION, "model_version": meta["model_version"],
                 "methodology_status": meta.get("methodology_status"),
                 **({"supersedes_run_id": prev["run_id"]} if prev else {})}
        try:
            m = lake.publish("gold", PRODUCT, files, owner=OWNER, extra=extra, run_mode=mode)
        except Exception as e:
            raise SystemExit(f"UPLOAD FAILED: {type(e).__name__} {hide(e)[:400]}") from None
        print(f"    UPLOADED {m['prefix']} ({time.time() - t:.0f} s)")
        log.append({"requested": PRODUCT, "product": m["product"], "run_id": m["run_id"], "prefix": m["prefix"],
                    "model_version": meta["model_version"]})
        work.mkdir(parents=True, exist_ok=True)
        log_file.write_text(json.dumps(log, indent=2), encoding="utf-8")
    if not args.upload:
        print("DRY RUN: nothing uploaded")


if __name__ == "__main__":
    main()
