"""silver/water/waterways (LineString) and silver/water/waterbodies (Polygon), SCHEMA 1.7 (M1).

Source: BRT TOP10NL (Kadaster) via the PDOK OGC API Features, collections waterdeel_lijn and waterdeel_vlak,
requested in EPSG:28992. Asked by M3 for gold/hydro/* (burned into the DTM, ADR-020); M3 reads only the geometry.
Area (RUN_MODE): sample = Golden Tile, prod = silver/aoi/randstad_land; both + 500 m (as asked by M3).
Raw pages (as downloaded) stay in <mode data>/bronze/top10nl_<collection>_<golden|randstad>/ (resumable).
Output: <mode data>/out/waterways/ and <mode data>/out/waterbodies/
        <mode data> = data/m1 (sample) or data/m1/prod (prod)
Run from the repo root:
  sample:  .venv\\Scripts\\python.exe src\\m1_vector\\build_water.py
  prod:    RUN_MODE=prod .venv/bin/python src/m1_vector/build_water.py      (on the VM)
"""
import json
import re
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
from m1_utils import (MODE_DATA, OUT, OWNER, PROCESSING_VERSION, RUN_MODE, VERSION, file_date, now_iso,
                      write_release)

BASE = "https://api.pdok.nl/kadaster/brt-top10nl/ogc/v1/collections"
CRS28992 = "http://www.opengis.net/def/crs/EPSG/0/28992"
BUFFER_M = 500
LICENSE = "CC BY 4.0"
SOURCE = "BRT TOP10NL (Kadaster) via the PDOK OGC API Features: " + BASE + "/{collection}"


def study_area():
    return m1_utils.study_area().geometry.union_all().buffer(BUFFER_M)


def download_pages(collection, bbox, out_dir):
    """All features of one collection inside bbox, 1000 per page, following the `next` links (resumable)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    url = f"{BASE}/{collection}/items"
    params = {"f": "json", "limit": 1000, "bbox": ",".join(map(str, bbox)), "bbox-crs": CRS28992, "crs": CRS28992}
    i, rows = 0, 0
    while url:
        i += 1
        path = out_dir / f"page_{i:04d}.json"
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
                    print("   attempt", attempt, "failed:", type(e).__name__, str(e)[:150], flush=True)
                    time.sleep(10 * attempt)
            else:
                raise SystemExit(f"Giving up on {collection} page {i}. Run again to resume.")
            tmp = path.with_suffix(".part")
            tmp.write_bytes(r.content)
            tmp.replace(path)
        rows += len(data["features"])
        if i % 25 == 0 or not data["features"]:
            print(f"[{collection}] page {i}: rows so far {rows}", flush=True)
        nxt = [link["href"] for link in data.get("links", []) if link.get("rel") == "next"]
        url, params = (nxt[0], None) if nxt else (None, None)
    print(f"[{collection}] {i} pages, {rows} rows", flush=True)
    return sorted(out_dir.glob("page_*.json"))


def read_pages(pages):
    """Pages -> one GeoDataFrame in EPSG:28992 (the API was asked for 28992 coordinates)."""
    feats = []
    for p in pages:
        feats.extend(json.loads(p.read_text(encoding="utf-8"))["features"])
    if not feats:
        raise SystemExit("no features returned: refusing to publish an empty product")
    g = gpd.GeoDataFrame.from_features(feats, crs=28992)
    g["src_id"] = [f.get("id") or f.get("properties", {}).get("id") for f in feats]
    return g


def width_from_class(text):
    """TOP10NL breedteklasse (e.g. '< 3 meter', '3 - 6 meter', '> 125 meter') -> metres: mid of the class,
    half the upper limit for '<', the lower limit for '>'; NaN when there is no class."""
    if not isinstance(text, str):
        return np.nan
    nums = [float(x.replace(",", ".")) for x in re.findall(r"\d+(?:[.,]\d+)?", text)]
    if not nums:
        return np.nan
    if "<" in text:
        return nums[0] / 2
    if ">" in text:
        return nums[0]
    return sum(nums[:2]) / len(nums[:2])


def only(geoms, kinds):
    """Keep only the parts of the wanted geometry kinds (make_valid can return a GeometryCollection)."""
    out = []
    for g in geoms:
        if g is None or g.is_empty or g.geom_type in kinds:
            out.append(g)
            continue
        parts = [p for p in shapely.get_parts(g) if p.geom_type in kinds]
        out.append(shapely.union_all(parts) if parts else shapely.from_wkt("GEOMETRYCOLLECTION EMPTY"))
    return gpd.GeoSeries(out, crs=28992)


def prepare(g, area, kinds, stats):
    g = g.copy()
    g["geometry"] = only(g.geometry.force_2d().make_valid(), kinds).values
    ok = ~g.geometry.is_empty
    stats["empty_or_wrong_type_dropped"] = int((~ok).sum())
    g = g[ok]
    inside = g.intersects(area)
    stats["outside_area_dropped"] = int((~inside).sum())
    g = g[inside]
    dup = g["src_id"].duplicated()               # a feature can come back on two pages: keep it once
    stats["duplicate_ids_dropped"] = int(dup.sum())
    return g[~dup].reset_index(drop=True)


def clip_polygons(g, area, stats):
    """Cut the polygons to the area: TOP10NL sea and big-lake polygons reach far outside it
    (one sea polygon alone is 6,530 km2 against a 9,629 km2 area)."""
    stats["area_km2_before_clip"] = round(float(g.geometry.area.sum()) / 1e6, 2)
    cut = g.geometry.intersection(area)
    changed = ~cut.geom_equals(g.geometry)
    g = g.copy()
    g["geometry"] = only(cut, ("Polygon", "MultiPolygon")).values
    keep = ~g.geometry.is_empty                  # only touched the edge: nothing left inside
    stats["clipped_to_area"] = int((changed & keep).sum())
    stats["empty_after_clip_dropped"] = int((~keep).sum())
    return g[keep].reset_index(drop=True)


def release(name, gdf, pk, stats, collection, snapshot, extra_notes):
    qa = qa_vector(gdf, name, pk)
    out = OUT / name
    out.mkdir(parents=True, exist_ok=True)
    f = out / f"{name}.parquet"
    gdf.to_parquet(f)
    area_note = ("area: Golden Tile (12 contiguous H3 res 6 cells around Utrecht) + 500 m; sample, not the full "
                 "Randstad") if RUN_MODE == "sample" else (
                 "area: silver/aoi/randstad_land (4 provinces, land only, ADR-017) + 500 m")
    write_release(out, f, {
        "dataset_id": f"silver/water/{name}", "owner_module": OWNER, "source_id": SOURCE.format(collection=collection),
        "crs": "EPSG:28992", "temporal_reference": f"TOP10NL as served by PDOK on {snapshot}",
        "retrieval_date": snapshot, "version": VERSION, "processing_version": PROCESSING_VERSION, "license": LICENSE,
        "notes": [
            area_note,
            "asked by M3 for gold/hydro/flow_paths and outlets (burned into the DTM, ADR-020); M3 reads only the geometry",
            ("waterways that intersect the area are kept whole (not clipped)" if name == "waterways"
             else "waterbodies are clipped to the area"),
            "invalid geometries repaired with make_valid; only the parts of the contract geometry type are kept",
        ] + extra_notes,
    }, {
        "dataset_id": f"silver/water/{name}", "generated_at": now_iso(), "run_mode": RUN_MODE,
        "checks": {k: qa[k] for k in ["status", "crs", "has_z", "unique_id", "geom_types"]},
        "stats": stats, "notes": [area_note],
    })
    print(f"{name}:", {**{k: qa[k] for k in ['status', 'rows', 'geom_types']}, **stats}, flush=True)
    print(f"saved: {out}", flush=True)


def main():
    todo = set(sys.argv[1:]) or {"waterways", "waterbodies"}    # e.g. `build_water.py waterbodies`
    bad = todo - {"waterways", "waterbodies"}
    if bad:
        raise SystemExit(f"unknown layer(s): {sorted(bad)}")
    area = study_area()
    shapely.prepare(area)
    bbox = tuple(round(v) for v in area.bounds)
    tag = "golden" if RUN_MODE == "sample" else "randstad"
    print(f"run mode: {RUN_MODE} | area km2: {round(area.area / 1e6)} | bbox {bbox} | output: {OUT}", flush=True)

    # ---- waterways (LineString)
    if "waterways" in todo:
        make_waterways(area, bbox, tag)
    if "waterbodies" in todo:
        make_waterbodies(area, bbox, tag)


def make_waterways(area, bbox, tag):
    pages = download_pages("waterdeel_lijn", bbox, MODE_DATA / "bronze" / f"top10nl_waterdeel_lijn_{tag}")
    snap = file_date(pages[0])
    raw = read_pages(pages)
    st = {"source_features": int(len(raw))}
    g = prepare(raw, area, ("LineString", "MultiLineString"), st)
    lines = gpd.GeoDataFrame({
        "waterway_id": g["src_id"].astype("string"),
        "waterway_type": g["typewater"].astype("string") if "typewater" in g else pd.Series(pd.NA, index=g.index, dtype="string"),
        "width_m": (g["breedteklasse"].map(width_from_class) if "breedteklasse" in g else np.nan),
        "tidal": (g["getijdeinvloed"].str.lower().map({"ja": True, "nee": False}).astype("boolean")
                  if "getijdeinvloed" in g else pd.Series(pd.NA, index=g.index, dtype="boolean")),
    }, geometry=g.geometry.values, crs=28992)
    lines["width_m"] = lines["width_m"].astype("float32")
    st.update({"rows": int(len(lines)), "total_length_km": round(float(lines.length.sum()) / 1000, 1),
               "by_type": lines["waterway_type"].value_counts().head(10).to_dict(),
               "width_m_missing": int(lines["width_m"].isna().sum())})
    release("waterways", lines, "waterway_id", st, "waterdeel_lijn", snap, [
        "waterway_id = TOP10NL feature id (uuid); waterway_type = typewater",
        "width_m from the TOP10NL width class (breedteklasse): middle of the class, half the limit for '< x', "
        "the limit for '> x'; NaN without a class",
        "tidal from getijdeinvloed (ja/nee); culverts, covered and dry ditches are kept (water still flows there)",
    ])


def make_waterbodies(area, bbox, tag):
    pages = download_pages("waterdeel_vlak", bbox, MODE_DATA / "bronze" / f"top10nl_waterdeel_vlak_{tag}")
    snap = file_date(pages[0])
    raw = read_pages(pages)
    st = {"source_features": int(len(raw))}
    g = prepare(raw, area, ("Polygon", "MultiPolygon"), st)
    g = clip_polygons(g, area, st)
    polys = gpd.GeoDataFrame({
        "waterbody_id": g["src_id"].astype("string"),
        "water_type": g["typewater"].astype("string") if "typewater" in g else pd.Series(pd.NA, index=g.index, dtype="string"),
        "area_m2": g.geometry.area.astype("float64"),
    }, geometry=g.geometry.values, crs=28992)
    st.update({"rows": int(len(polys)), "total_area_km2": round(float(polys["area_m2"].sum()) / 1e6, 2),
               "by_type": polys["water_type"].value_counts().head(10).to_dict(),
               "multipolygon": int((polys.geom_type == "MultiPolygon").sum())})
    release("waterbodies", polys, "waterbody_id", st, "waterdeel_vlak", snap, [
        "waterbody_id = TOP10NL feature id (uuid); water_type = typewater; area_m2 from the clipped geometry",
        "unlike the lines, waterbodies ARE clipped to the area: sea and big-lake polygons reach far outside it",
        "polygons are not cut against each other",
    ])


if __name__ == "__main__":
    main()