"""silver/vector/population_100m (CBS 100 m squares, one reference year).

RUN_MODE: sample = Golden Tile, prod = Randstad land + 500 m (m1_utils.coverage_area).
Raw pages (as downloaded) stay in <mode data>/bronze/population_100m_<golden_v11|randstad>_2024/ (resumable).
Output: <mode data>/out/population_100m/ (population_100m.parquet, product.json, qa_report.json)
        <mode data> = data/m1 (sample) or data/m1/prod (prod)
Run from the repo root:
  sample:  .venv\\Scripts\\python.exe src\\m1_vector\\build_population.py
  prod:    $env:RUN_MODE="prod"; .venv\\Scripts\\python.exe src\\m1_vector\\build_population.py; Remove-Item Env:RUN_MODE
"""
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import geopandas as gpd
import numpy as np
import pandas as pd
import requests
import shapely

import m1_utils  # noqa: F401  (puts src/ on sys.path so that `common` can be imported)
from common.qa import qa_vector
from m1_utils import (MODE_DATA, OUT, OWNER, PROCESSING_VERSION, RUN_MODE, VERSION, coverage_area, coverage_note,
                      file_date, now_iso, write_release)

YEAR = 2024            # latest of the 25 years (2000-2024) in the service
BASE = "https://api.pdok.nl/cbs/vierkantstatistieken100m/ogc/v1/collections/vierkant100/items"
CRS28992 = "http://www.opengis.net/def/crs/EPSG/0/28992"
COLS = ["crs28992res100m", "aantal_inwoners", "jaarcode", "startdatum", "einddatum"]


def download_pages(bbox, out_dir):
    """Download the squares of one year, 1000 per page, following the `next` links (resumable)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    url = BASE
    params = {"f": "json", "limit": 1000, "bbox": ",".join(map(str, bbox)), "bbox-crs": CRS28992, "jaarcode": YEAR}
    i, rows = 0, 0
    while url:
        i += 1
        path = out_dir / f"page_{i:03d}.json"
        if path.exists():
            data = json.loads(path.read_text(encoding="utf-8"))
        else:
            for attempt in range(1, 6):
                try:
                    r = requests.get(url, params=params, timeout=600)
                    r.raise_for_status()
                    data = r.json()
                    break
                except (requests.RequestException, ValueError) as e:
                    print("   attempt", attempt, "failed:", e, flush=True)
                    time.sleep(5 * attempt)
            else:
                raise SystemExit(f"Giving up on page {i}. Run again to resume.")
            tmp = path.with_suffix(".part")
            tmp.write_bytes(r.content)
            tmp.replace(path)
        years = {f["properties"].get("jaarcode") for f in data["features"]}
        assert years <= {YEAR}, f"page {i} contains other years: {years}"
        rows += len(data["features"])
        print(f"[{i}] rows so far {rows}", flush=True)
        nxt = [link["href"] for link in data.get("links", []) if link.get("rel") == "next"]
        url, params = (nxt[0], None) if nxt else (None, None)
    return sorted(out_dir.glob("page_*.json"))


def main():
    study = coverage_area()
    shapely.prepare(study)                    # much faster intersects against the long Randstad outline
    bbox = tuple(round(v) for v in study.bounds)
    name = "golden_v11" if RUN_MODE == "sample" else "randstad"
    raw_dir = MODE_DATA / "bronze" / f"population_100m_{name}_{YEAR}"
    print(f"run mode: {RUN_MODE} | bbox {bbox} | raw pages: {raw_dir}", flush=True)
    pages = download_pages(bbox, raw_dir)
    retrieved = file_date(pages[0])

    g = pd.concat([gpd.read_file(f, columns=COLS) for f in pages], ignore_index=True)
    g = gpd.GeoDataFrame(g, geometry="geometry", crs="EPSG:4326").to_crs(28992)
    assert (g["jaarcode"] == YEAR).all()
    assert g["aantal_inwoners"].notna().all(), "null aantal_inwoners"
    g["geometry"] = g.geometry.force_2d().make_valid()
    area = g.geometry.area
    assert (area.sub(10000).abs() < 1).all(), "a square is not 100 x 100 m"
    n_read = len(g)
    g = g[g.intersects(study)].copy()
    print("squares read:", n_read, "| touching the study area:", len(g), flush=True)

    # the service delivers every square as a single-part MultiPolygon; the contract says polygon
    assert (shapely.get_num_geometries(g.geometry.to_numpy()) == 1).all(), "a square with more than one part"
    g["geometry"] = gpd.GeoSeries(shapely.get_geometry(g.geometry.to_numpy(), 0), index=g.index, crs=28992)

    out_gdf = gpd.GeoDataFrame(
        {
            "grid_id": g["crs28992res100m"].astype(str),
            "aantal_inwoners": g["aantal_inwoners"].astype("int32"),
            "pop_status": np.where(g["aantal_inwoners"] < 0, "suppressed", "published"),
        },
        geometry=g.geometry.values, crs=28992,
    )
    out_gdf["pop_status"] = out_gdf["pop_status"].astype("string")
    out_gdf["reference_year"] = np.int16(YEAR)
    out_gdf = out_gdf[["grid_id", "aantal_inwoners", "pop_status", "reference_year", "geometry"]]

    qa = qa_vector(out_gdf, "population_100m", "grid_id")
    pos = out_gdf.loc[out_gdf["aantal_inwoners"] >= 0, "aantal_inwoners"]
    neg = out_gdf["aantal_inwoners"] < 0
    stats = {
        "rows": int(len(out_gdf)),
        "suppressed_rows": int((out_gdf["pop_status"] == "suppressed").sum()),
        "minus_99997_kept_verbatim": int((out_gdf["aantal_inwoners"] == -99997).sum()),
        "other_negative_values": int((neg & (out_gdf["aantal_inwoners"] != -99997)).sum()),
        "zeros": int((out_gdf["aantal_inwoners"] == 0).sum()),
        "published_inhabitants_sum": int(pos.sum()),
        "published_values_multiple_of_5_share": round(float((pos % 5 == 0).mean()), 4),
        "single_part_multipolygons_converted_to_polygon": int(len(out_gdf)),
    }
    assert stats["other_negative_values"] == 0
    print({**qa, **stats}, flush=True)

    out = OUT / "population_100m"
    out.mkdir(parents=True, exist_ok=True)
    data_file = out / "population_100m.parquet"
    out_gdf.to_parquet(data_file)
    product = {
        "dataset_id": "silver/vector/population_100m", "owner_module": OWNER,
        "source_id": "CBS Vierkantstatistieken 100 m via PDOK OGC API: "
                     "https://api.pdok.nl/cbs/vierkantstatistieken100m/ogc/v1/collections/vierkant100 "
                     f"(jaarcode={YEAR})",
        "crs": "EPSG:28992",
        "temporal_reference": f"{str(g['startdatum'].min())[:10]} to {str(g['einddatum'].max())[:10]}",
        "retrieval_date": retrieved, "version": VERSION, "processing_version": PROCESSING_VERSION,
        "license": "CC BY 4.0",
        "notes": [
            f"reference_year = {YEAR}: the latest of the 25 years (2000-2024) available in the service",
            "-99997 kept verbatim; pop_status = suppressed if value < 0, published otherwise (zero = published, M0 decision)",
            "squares absent from the source are not added (pop_status not_covered not used in this sample)",
            "the source delivers every square as a single-part MultiPolygon; converted to Polygon to match "
            "the contract (lossless, area unchanged)",
            coverage_note(),
        ],
    }
    qa_report = {
        "dataset_id": "silver/vector/population_100m", "generated_at": now_iso(), "run_mode": RUN_MODE,
        "checks": {k: qa[k] for k in ["status", "crs", "has_z", "unique_id", "geom_types"]},
        "stats": stats,
        "notes": ["squares in the bbox of the study area were cut to the squares touching the study area"],
    }
    write_release(out, data_file, product, qa_report)
    print(f"saved: {out}", sorted(p.name for p in out.iterdir()))


if __name__ == "__main__":
    main()
