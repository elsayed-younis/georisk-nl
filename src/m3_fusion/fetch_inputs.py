"""Fetch the M1/M2 silver inputs listed in config/m3_inputs.yaml into data/m3/in/ (prod: data/m3/prod/in/).

For every dataset with a run_id: download the data file + product.json from the lake and check the
SHA-256 against the run's _manifest.json. For run_id: null:
  sample  copy the local build output (data/m1/out/..., data/m2/silver/rasters/...), mark it "local:<sha256[:12]>"
  prod    no local fallback: the input is reported MISSING (a local Golden Tile build is not a Randstad input)

    .venv/bin/python src/m3_fusion/fetch_inputs.py                  # all (RUN_MODE=sample by default)
    .venv/bin/python src/m3_fusion/fetch_inputs.py --local-only     # sample only: never touch the lake
    RUN_MODE=prod .venv/bin/python src/m3_fusion/fetch_inputs.py    # prod pins (config/m3_inputs.yaml -> prod:)
"""
import argparse
import json
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from dotenv import load_dotenv

from m3_utils import IN, ROOT, RUN_MODE, inputs_cfg, sha256, unavailable_rasters

LOCAL_VECTOR = {   # name -> (folder under data/m1/out)
    "aoi": "aoi_randstad_land", "buildings": "buildings", "population_100m": "population_100m",
    "services": "services", "green_public": "green_public", "road_graph_drive": "road_graph_drive",
    "hospital_drive": "hospital_drive",
}


def download(cc, prefix, name, dest):
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    with open(tmp, "wb") as f:
        cc.download_blob(prefix + name, max_concurrency=4).readinto(f)
    tmp.replace(dest)


def from_lake(cc, product, run_mode, run_id, data_name, dest_dir):
    prefix = f"{'samples/' if run_mode == 'sample' else ''}{product}/run_id={run_id}/"
    manifest = json.loads(cc.download_blob(prefix + "_manifest.json").readall())
    expected = {e["name"]: e["sha256"] for e in manifest["files"]}
    for name in [data_name, "product.json"] + ([data_name.replace(".tif", ".json")] if data_name.endswith(".tif") else []):
        dest = dest_dir / name
        if not (dest.exists() and sha256(dest) == expected[name]):
            download(cc, prefix, name, dest)
        assert sha256(dest) == expected[name], f"{prefix}{name}: checksum mismatch"
    (dest_dir / "_source.json").write_text(json.dumps({"run_id": run_id, "prefix": f"silver/{prefix}"}, indent=2))
    print("lake  ", prefix, flush=True)


def from_local(src_dir, data_name, dest_dir):
    src = src_dir / data_name
    assert src.exists(), f"missing local build {src}: run the M1/M2 build script first"
    dest_dir.mkdir(parents=True, exist_ok=True)
    for f in src_dir.iterdir():
        if f.is_file():
            shutil.copy2(f, dest_dir / f.name)
    rid = f"local:{sha256(src)[:12]}"
    (dest_dir / "_source.json").write_text(json.dumps({"run_id": rid, "prefix": str(src_dir.relative_to(ROOT))}, indent=2))
    print("local ", src_dir.relative_to(ROOT), rid, flush=True)


def missing(name, dest):
    shutil.rmtree(dest, ignore_errors=True)    # local cache only (data/m3/...), never the lake
    print("MISSING", name, "(no run_id reachable" + (")" if RUN_MODE == "prod" else " and no local build)"),
          flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--local-only", action="store_true")
    args = ap.parse_args()
    if RUN_MODE == "prod" and args.local_only:
        raise SystemExit("--local-only is sample only: prod inputs must be published silver runs")
    print(f"RUN_MODE={RUN_MODE} -> {IN.relative_to(ROOT)}", flush=True)
    load_dotenv(ROOT / ".env", override=True)
    cfg = inputs_cfg()
    cc = None
    if not args.local_only:
        from common.lake import get_container
        cc = get_container("silver")

    for name, v in cfg["vector"].items():
        dest = IN / "vector" / name
        if v["run_id"] and cc is not None:
            from_lake(cc, v["product"], v["run_mode"], v["run_id"], v["file"], dest)
        elif RUN_MODE == "prod":
            missing(name, dest)
        else:
            from_local(ROOT / "data" / "m1" / "out" / LOCAL_VECTOR[name], v["file"], dest)
    declared = unavailable_rasters()
    for name, v in cfg["raster"].items():
        dest = IN / "raster" / name
        if name in declared:
            shutil.rmtree(dest, ignore_errors=True)    # local cache only: a stale file must not be aggregated
            print("UNAVAILABLE", name, f"(declared in config: {declared[name]}) -> its columns will be NULL",
                  flush=True)
        elif v["run_id"] and cc is not None:
            from_lake(cc, f"rasters/{name}", v.get("run_mode", "sample"), v["run_id"], f"{name}.tif", dest)
        elif RUN_MODE == "prod":
            missing(name, dest)
        else:
            src = ROOT / "data" / "m2" / "silver" / "rasters" / name
            if (src / f"{name}.tif").exists():
                from_local(src, f"{name}.tif", dest)
            else:
                missing(name, dest)


if __name__ == "__main__":
    main()
