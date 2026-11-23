"""silver/aoi/randstad_land: the four Randstad provinces, land only (ADR-017).

Output: data/m1/out/aoi_randstad_land/ (randstad_land.parquet, product.json, qa_report.json)
Run from the repo root:  .venv\\Scripts\\python.exe src\\m1_vector\\build_aoi.py
"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import geopandas as gpd
import requests

import m1_utils  # noqa: F401  (puts src/ on sys.path so that `common` can be imported)
from common.qa import qa_vector
from m1_utils import DATA, OUT, OWNER, PROCESSING_VERSION, VERSION, file_date, now_iso, write_release

ADMIN = "https://service.pdok.nl/kadaster/bestuurlijkegebieden/wfs/v1_0"
CBS = "https://service.pdok.nl/cbs/wijkenbuurten/2025/wfs/v1_0"
CODES = {"Noord-Holland": "NH", "Zuid-Holland": "ZH", "Utrecht": "UT", "Flevoland": "FL"}
RAW = DATA / "bronze" / "aoi"
WATER_FILTER = (
    '<fes:Filter xmlns:fes="http://www.opengis.net/fes/2.0">'
    "<fes:PropertyIsEqualTo><fes:ValueReference>water</fes:ValueReference>"
    "<fes:Literal>JA</fes:Literal></fes:PropertyIsEqualTo></fes:Filter>"
)


def fetch(url, params, path):
    """Download once and keep the raw file as downloaded (a crash does not cost the download)."""
    if path.exists():
        print("already on disk:", path.name, flush=True)
    else:
        t = time.time()
        r = requests.get(url, params=params, timeout=900)
        r.raise_for_status()
        tmp = path.with_suffix(".part")
        tmp.write_bytes(r.content)
        tmp.replace(path)
        print(f"saved {path.name} | {len(r.content) / 1e6:.1f} MB | {time.time() - t:.0f} s", flush=True)
    return gpd.read_file(path)


def main():
    RAW.mkdir(parents=True, exist_ok=True)
    raw_file = RAW / "provinciegebied.geojson"
    prov = fetch(ADMIN, {
        "service": "WFS", "version": "2.0.0", "request": "GetFeature",
        "typeName": "bestuurlijkegebieden:Provinciegebied",
        "outputFormat": "application/json", "srsName": "EPSG:28992",
    }, raw_file).to_crs(28992)
    water = fetch(CBS, {
        "service": "WFS", "version": "2.0.0", "request": "GetFeature",
        "typeNames": "wijkenbuurten:buurten", "filter": WATER_FILTER,
        "outputFormat": "application/json", "srsName": "EPSG:28992", "count": 5000,
    }, RAW / "water_buurten.geojson").to_crs(28992)

    prov = prov[prov["naam"].isin(CODES)][["naam", "geometry"]].copy()
    assert set(prov["naam"]) == set(CODES), set(prov["naam"])
    print("water neighbourhoods:", len(water), "| water values:", water["water"].unique().tolist())

    # land only = provinces minus the big inland water neighbourhoods
    prov["geometry"] = prov.geometry.make_valid()
    water["geometry"] = water.geometry.make_valid()
    land = prov.copy()
    land["geometry"] = land.geometry.difference(water.geometry.union_all()).make_valid()

    g = gpd.GeoDataFrame(
        {
            "province_code": land["naam"].map(CODES).astype("string"),
            "province_name": land["naam"].astype("string"),
            "area_m2": land.geometry.area.astype("float64"),
        },
        geometry=land.geometry.values, crs=28992,
    ).sort_values("province_code").reset_index(drop=True)

    qa = qa_vector(g, "randstad_land", "province_code")
    total_km2 = float(g["area_m2"].sum() / 1e6)
    assert 8800 < total_km2 < 8900, f"area {total_km2:.1f} km2 is far from 8,850 (ADR-017)"
    by_province = (g.set_index("province_code")["area_m2"] / 1e6).round(1).to_dict()
    print(qa)
    print("area per province km2:", by_province, "| total:", round(total_km2, 1), "| ADR-017: 8850")

    out = OUT / "aoi_randstad_land"
    out.mkdir(parents=True, exist_ok=True)
    data_file = out / "randstad_land.parquet"
    g.to_parquet(data_file)

    product = {
        "dataset_id": "silver/aoi/randstad_land", "owner_module": OWNER,
        "source_id": "PDOK Bestuurlijke Gebieden WFS (Provinciegebied) minus CBS Wijken en Buurten 2025 "
                     "large water bodies (water = JA): " + ADMIN + " and " + CBS,
        "crs": "EPSG:28992",
        "temporal_reference": "PDOK administrative boundaries as downloaded; CBS Wijken en Buurten 2025",
        "retrieval_date": file_date(raw_file), "version": VERSION, "processing_version": PROCESSING_VERSION,
        "license": "CC BY 4.0",
        "notes": [
            f"land-only area {total_km2:.1f} km2, adopted by ADR-017 (the 8,255 km2 planning estimate was rejected)",
            "the PDOK Landgebied layer still contains inland water (41,543 km2 for the whole country), so land-only "
            f"is obtained by removing the {len(water)} CBS large inland water neighbourhoods (water = JA) from the four provinces",
            "small water bodies inside land neighbourhoods stay in the land area",
            "geometries kept as MultiPolygon (province islands): splitting would duplicate the PK",
            "the CBS Wijken en Buurten licence is not listed in docs/ATTRIBUTIONS.md: to be confirmed by M0",
        ],
    }
    qa_report = {
        "dataset_id": "silver/aoi/randstad_land", "generated_at": now_iso(), "run_mode": "prod",
        "checks": {k: qa[k] for k in ["status", "crs", "has_z", "unique_id", "geom_types"]},
        "stats": {"rows": int(len(g)), "total_area_km2": round(total_km2, 1), "area_km2_by_province": by_province},
        "notes": ["ADR-017 benchmark 8,850 km2"],
    }
    write_release(out, data_file, product, qa_report)
    print("saved:", sorted(p.name for p in out.iterdir()))


if __name__ == "__main__":
    main()
