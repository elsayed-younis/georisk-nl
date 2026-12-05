"""Fetch the pinned gold master table (config/m4_inputs.yaml, block = RUN_MODE) into data/m4[/prod]/in/master_table/.

Downloads the data file + product.json + qa_report.json of the run and checks each SHA-256 against the run's
_manifest.json. Read-only on the lake.

    .venv/bin/python src/m4_risk/fetch_master.py                  # sample (Golden Tile)
    RUN_MODE=prod .venv/bin/python src/m4_risk/fetch_master.py    # full Randstad, once M3 has published it
    .venv/bin/python src/m4_risk/fetch_master.py --run-id <id>    # a published run that is not pinned in the config yet
    .venv/bin/python src/m4_risk/fetch_master.py --local          # pre-publish check: the table M3 just built locally

--local copies data/m3[/prod]/out/master_table and marks it local:<sha256[:12]>; publish_m4.py refuses a table built
on it. It exists so M4 can be checked on a new master table before M3 uploads it (the lake has no Delete).
"""
import argparse
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from dotenv import load_dotenv

from m4_utils import ROOT, lake_prefix, load_yaml, paths, run_mode, sha256


def from_local(mode, cfg, dest_dir):
    src = ROOT / "data" / "m3" / ("prod" if mode == "prod" else "") / "out" / "master_table"
    names = [cfg["file"], "product.json", "qa_report.json"]
    absent = [n for n in names if not (src / n).exists()]
    if absent:
        raise SystemExit(f"{src}: missing {absent}; run src/m3_fusion/build_master.py first")
    built = json.loads((src / "qa_report.json").read_text(encoding="utf-8")).get("run_mode")
    if built != mode:
        raise SystemExit(f"{src} was built in {built!r} mode, RUN_MODE={mode}: rebuild in this mode")
    dest_dir.mkdir(parents=True, exist_ok=True)
    for n in names:
        shutil.copy2(src / n, dest_dir / n)
    rid = f"local:{sha256(dest_dir / cfg['file'])[:12]}"
    (dest_dir / "_source.json").write_text(json.dumps(
        {"run_id": rid, "prefix": str(src.relative_to(ROOT)), "run_mode": mode}, indent=2), encoding="utf-8")
    print("local ", src.relative_to(ROOT), rid, "->", dest_dir.relative_to(ROOT))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--run-id", help="fetch this published master_table run instead of the one pinned in the config")
    ap.add_argument("--local", action="store_true", help="use the master table built locally by M3 (not publishable)")
    args = ap.parse_args()
    if args.local and args.run_id:
        raise SystemExit("--local and --run-id exclude each other")
    mode = run_mode()
    load_dotenv(ROOT / ".env", override=False)
    cfg = dict(load_yaml("m4_inputs.yaml")[mode]["master_table"])
    if args.local:
        return from_local(mode, cfg, paths(mode)[0] / "master_table")
    if args.run_id:
        cfg["run_id"] = args.run_id
    if not cfg.get("run_id"):
        raise SystemExit(f"config/m4_inputs.yaml {mode}.master_table.run_id is null: M3 has not published it yet")
    from common.lake import get_container

    cc = get_container("gold")
    prefix = lake_prefix(cfg["product"], mode, cfg["run_id"])
    manifest = json.loads(cc.download_blob(prefix + "_manifest.json").readall())
    expected = {e["name"]: e["sha256"] for e in manifest["files"]}
    dest_dir = paths(mode)[0] / "master_table"
    dest_dir.mkdir(parents=True, exist_ok=True)
    for name in [cfg["file"], "product.json", "qa_report.json"]:
        if name not in expected:
            raise SystemExit(f"{prefix}{name} is not in the run manifest")
        dest = dest_dir / name
        if not (dest.exists() and sha256(dest) == expected[name]):
            tmp = dest.with_suffix(dest.suffix + ".part")
            with open(tmp, "wb") as f:
                cc.download_blob(prefix + name, max_concurrency=4).readinto(f)
            tmp.replace(dest)
        if sha256(dest) != expected[name]:
            raise SystemExit(f"{prefix}{name}: checksum mismatch")
    (dest_dir / "_source.json").write_text(json.dumps(
        {"run_id": cfg["run_id"], "prefix": f"gold/{prefix}", "run_mode": mode}, indent=2), encoding="utf-8")
    print("lake  gold/" + prefix, "->", dest_dir.relative_to(ROOT))


if __name__ == "__main__":
    main()
