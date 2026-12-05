"""Fetch the pinned gold master table (config/m4_inputs.yaml, block = RUN_MODE) into data/m4[/prod]/in/master_table/.

Downloads the data file + product.json + qa_report.json of the run and checks each SHA-256 against the run's
_manifest.json. Read-only on the lake.

    .venv/bin/python src/m4_risk/fetch_master.py                  # sample (Golden Tile)
    RUN_MODE=prod .venv/bin/python src/m4_risk/fetch_master.py    # full Randstad, once M3 has published it
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from dotenv import load_dotenv

from m4_utils import ROOT, lake_prefix, load_yaml, paths, run_mode, sha256


def main():
    mode = run_mode()
    load_dotenv(ROOT / ".env", override=False)
    cfg = load_yaml("m4_inputs.yaml")[mode]["master_table"]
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
