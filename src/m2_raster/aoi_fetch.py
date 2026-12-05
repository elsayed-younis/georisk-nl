"""Read-only: download M1's AOI (silver/aoi/randstad_land) and check it.

Uploads nothing. Downloads the pinned silver AOI parquet into data/m2/work/aoi/
so prod masking and tile scripts can run on a fresh VM clone.
"""
import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import config  # noqa: E402  (loads .env, makes folders)

RUN_ID = "20261121T212022536Z-0afb"
PREFIXES = ("aoi/randstad_land/", "samples/aoi/randstad_land/")
DATA_EXT = (".parquet", ".gpkg", ".geojson")


def fetch_aoi(out_dir=None, run_id=RUN_ID):
    """Ensure randstad_land.parquet is present locally; returns Path to downloaded file."""
    from common.lake import get_container

    out = Path(out_dir) if out_dir else (config.WORK / "aoi")
    out.mkdir(parents=True, exist_ok=True)
    expected = out / "randstad_land.parquet"
    if expected.exists():
        print("already downloaded:", expected)
        return expected

    cc = get_container("silver")
    found = []
    for pre in PREFIXES:
        for b in cc.list_blobs(name_starts_with=pre):
            if b.size == 0 and not b.name.endswith("_SUCCESS"):
                continue
            found.append((b.name, b.size))

    mine = [(n, s) for n, s in found if f"run_id={run_id}" in n]
    if not mine:
        raise SystemExit(f"STOP: no blobs for run_id {run_id}")

    data_files = [n for n, _ in mine if n.lower().endswith(DATA_EXT)]
    if len(data_files) != 1:
        raise SystemExit(f"STOP: expected exactly 1 data file in the run, found {len(data_files)}: {data_files}")

    blob = data_files[0]
    dest = out / Path(blob).name
    part = dest.with_suffix(dest.suffix + ".part")
    with open(part, "wb") as fh:
        cc.download_blob(blob).readinto(fh)
    part.replace(dest)
    print("downloaded:", dest, f"({dest.stat().st_size:,} bytes)")
    return dest


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out-dir", default=str(config.WORK / "aoi"))
    ap.add_argument("--run-id", default=RUN_ID)
    a = ap.parse_args()
    dest = fetch_aoi(a.out_dir, a.run_id)

    import geopandas as gpd
    gdf = gpd.read_parquet(dest) if dest.suffix == ".parquet" else gpd.read_file(dest)
    print("rows          :", len(gdf))
    print("crs           :", gdf.crs)
    print("columns       :", list(gdf.columns))
    if "province_code" in gdf.columns:
        print("provinces     :", sorted(gdf["province_code"].tolist()))
    print("area km2      :", round(gdf.geometry.area.sum() / 1e6, 1), "(design: 8850.3)")
    b = gdf.total_bounds
    print("bounds        :", tuple(round(float(v)) for v in b), "(design: 46752, 407884, 197632, 581000)")


if __name__ == "__main__":
    main()
