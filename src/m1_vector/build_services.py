"""silver/vector/services (SCHEMA 1.4) and silver/vector/green_public (SCHEMA 1.9) from OpenStreetMap.

Area: Golden Tile + 5 km buffer (config/aoi.yaml buffer_km_for_networks), so that services just
outside the tile are found by the access analysis.

Raw Overpass results stay in data/m1/bronze/osm_services/ (GeoParquet, all OSM tags).
Output: data/m1/out/services/ and data/m1/out/green_public/
Run from the repo root:  .venv/bin/python src/m1_vector/build_services.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import geopandas as gpd
import osmnx as ox
import pandas as pd

import m1_utils  # noqa: F401  (puts src/ on sys.path so that `common` can be imported)
from common.qa import qa_vector
from m1_utils import DATA, OUT, OWNER, PROCESSING_VERSION, VERSION, file_date, golden_tile, now_iso, write_release

BUFFER_M = 5000
RAW = DATA / "bronze" / "osm_services"
ox.settings.cache_folder = str(DATA / "work" / "osmnx_cache")   # keep the HTTP cache under data/ (git-ignored)
OSM_SOURCE = "OpenStreetMap via Overpass API (osmnx {v})"

# service_type -> OSM tags (SCHEMA 1.4 enum)
SERVICE_TAGS = {
    "hospital": {"amenity": "hospital"},
    "school": {"amenity": "school"},
    "grocery": {"shop": ["supermarket", "convenience", "greengrocer"]},
    "pharmacy": {"amenity": "pharmacy"},
    "green_space": {"leisure": "park"},
}
# green_type -> OSM tags (SCHEMA 1.9 enum)
GREEN_TAGS = {
    "park": {"leisure": "park"},
    "garden": {"leisure": "garden"},
    "recreation_ground": {"landuse": "recreation_ground"},
    "forest": {"landuse": "forest", "natural": "wood"},
}


def study_area():
    tile = golden_tile()
    area_rd = tile.geometry.union_all().buffer(BUFFER_M)
    area_wgs = gpd.GeoSeries([area_rd], crs=28992).to_crs(4326).iloc[0]
    return tile, area_rd, area_wgs


def fetch(name, tags, area_wgs):
    """Download once; keep all tags as raw GeoParquet (bronze-style, nothing cleaned)."""
    path = RAW / f"{name}.parquet"
    if path.exists():
        return gpd.read_parquet(path)
    RAW.mkdir(parents=True, exist_ok=True)
    try:
        g = ox.features_from_polygon(area_wgs, tags)
    except ox._errors.InsufficientResponseError:
        g = gpd.GeoDataFrame(geometry=[], crs=4326)
    g = g.reset_index()
    g["osm_key"] = g["element"].astype(str) + "/" + g["id"].astype(str)
    # parquet cannot store mixed object columns well: stringify every tag column
    for c in g.columns:
        if c != "geometry" and g[c].dtype == object:
            g[c] = g[c].astype("string")
    g.to_parquet(path)
    print(f"downloaded {name}: {len(g)} features", flush=True)
    return g


def osm_snapshot(prefix):
    """OSM snapshot date = download date of the raw Overpass files (latest one), not the build date."""
    return max(file_date(f) for f in RAW.glob(f"{prefix}*.parquet"))


def osm_private(g):
    return g["access"].isin(["private", "no"]) if "access" in g.columns else pd.Series(False, index=g.index)


def build_services(area_rd, area_wgs, snapshot=None):
    parts = []
    for stype, tags in SERVICE_TAGS.items():
        g = fetch(f"service_{stype}", tags, area_wgs)
        if g.empty:
            raise SystemExit(f"no {stype} found: refusing to publish an incomplete product")
        g = g.to_crs(28992)
        # points stay; polygons / lines -> point inside the shape (representative_point, always inside)
        pt = g.geometry.where(g.geom_type == "Point", g.geometry.representative_point())
        parts.append(gpd.GeoDataFrame({
            "service_id": g["osm_key"].astype(str),
            "service_type": stype,
            "name": g["name"].astype("string") if "name" in g.columns else pd.NA,
            "source_geom_type": g.geom_type.values,
        }, geometry=pt.values, crs=28992))
    s = pd.concat(parts, ignore_index=True)
    s = gpd.GeoDataFrame(s, geometry="geometry", crs=28992)
    snapshot = snapshot or osm_snapshot("service_")
    s = s[s.within(area_rd)].copy()
    # an OSM object can carry two service tags (e.g. a park that is also a school yard is rare but
    # possible): PK is service_id + type so both roles survive; record duplicates in QA
    dup_ids = int(s["service_id"].duplicated(keep=False).sum())
    s["service_id"] = s["service_id"] + ":" + s["service_type"]
    s["snapshot_date"] = pd.Timestamp(snapshot).date()
    s["geometry"] = s.geometry.force_2d()
    out = s[["service_id", "service_type", "name", "geometry", "snapshot_date"]].reset_index(drop=True)
    stats = {
        "rows": int(len(out)),
        "by_type": out["service_type"].value_counts().to_dict(),
        "from_polygon_or_line": int((s["source_geom_type"] != "Point").sum()),
        "osm_objects_with_two_service_types": dup_ids,
        "name_missing": int(out["name"].isna().sum()),
    }
    return out, stats


def remove_overlaps(gr):
    """Planar partition: no two rows overlap, so sum(area_m2) == dissolved green area.

    Rows are ranked park > garden > recreation_ground > forest (GREEN_TAGS order), then by green_id.
    Each row keeps only the part not covered by any higher-ranked row (original geometries), so the
    result is independent of processing order and every square metre keeps exactly one green_id.
    """
    import shapely

    rank = {t: i for i, t in enumerate(GREEN_TAGS)}
    gr = gr.assign(_r=gr["green_type"].map(rank)).sort_values(["_r", "green_id"]).reset_index(drop=True)
    geoms = gr.geometry.values
    tree = shapely.STRtree(geoms)
    out = []
    for i, g in enumerate(geoms):
        cand = [j for j in tree.query(g, predicate="intersects") if j < i]
        if cand:
            g = shapely.difference(g, shapely.union_all(geoms[cand]))
        polys = [p for p in shapely.get_parts(shapely.make_valid(g)) if p.geom_type in ("Polygon", "MultiPolygon")]
        out.append(shapely.union_all(polys) if polys else shapely.Polygon())
    gr = gr.set_geometry(gpd.GeoSeries(out, crs=28992)).drop(columns="_r")
    return gr


def build_green(area_rd, area_wgs):
    parts = []
    for gtype, tags in GREEN_TAGS.items():
        g = fetch(f"green_{gtype}", tags, area_wgs).to_crs(28992)
        g = g[g.geom_type.isin(["Polygon", "MultiPolygon"])]
        g = g[~osm_private(g)]
        parts.append(gpd.GeoDataFrame({"green_id": g["osm_key"].astype(str), "green_type": gtype},
                                      geometry=g.geometry.values, crs=28992))
    gr = gpd.GeoDataFrame(pd.concat(parts, ignore_index=True), geometry="geometry", crs=28992)
    n_raw = len(gr)
    # one OSM object, one row: first type in GREEN_TAGS order wins (park > garden > recreation > forest)
    gr = gr.drop_duplicates("green_id", keep="first")
    gr["geometry"] = gr.geometry.force_2d().make_valid()
    gr = gr.explode(index_parts=False)
    gr = gr[gr.geom_type == "Polygon"].dissolve("green_id", aggfunc="first").reset_index()
    gr["geometry"] = gr.geometry.intersection(area_rd)
    gr = gr[~gr.geometry.is_empty & gr.geom_type.isin(["Polygon", "MultiPolygon"])].copy()
    area_before = float(gr.geometry.area.sum())
    union_area = float(gr.geometry.union_all().area)
    n_before = len(gr)
    gr = remove_overlaps(gr)
    gr = gr[~gr.geometry.is_empty & (gr.geometry.area > 0)].copy()
    gr["area_m2"] = gr.geometry.area.astype("float32")
    assert abs(gr.geometry.area.sum() - union_area) < 1.0, "overlaps left after remove_overlaps"
    out = gr[["green_id", "green_type", "area_m2", "geometry"]].reset_index(drop=True)
    stats = {
        "rows": int(len(out)),
        "rows_before_dedup": int(n_raw),
        "overlap_removed_km2": round((area_before - union_area) / 1e6, 4),
        "rows_fully_covered_by_higher_rank_dropped": int(n_before - len(gr)),
        "sum_area_km2": round(float(gr["area_m2"].sum()) / 1e6, 4),
        "dissolved_union_km2": round(union_area / 1e6, 4),
        "by_type": out["green_type"].value_counts().to_dict(),
        "area_km2_by_type": (out.groupby("green_type")["area_m2"].sum() / 1e6).round(3).to_dict(),
        "geom_types": sorted(out.geom_type.unique().tolist()),
    }
    return out, stats


def main():
    tile, area_rd, area_wgs = study_area()
    src = OSM_SOURCE.format(v=ox.__version__)
    common_notes = [
        f"area: Golden Tile (12 H3 res 6 cells) + {BUFFER_M} m buffer, so services just outside the tile count",
        "Golden Tile sample, not the full Randstad",
        "raw Overpass results with all OSM tags kept in data/m1/bronze/osm_services/",
    ]

    services, s_stats = build_services(area_rd, area_wgs, None)
    snapshot = osm_snapshot("service_")
    qa = qa_vector(services, "services", "service_id")
    out = OUT / "services"
    out.mkdir(parents=True, exist_ok=True)
    f = out / "services.parquet"
    services.to_parquet(f)
    write_release(out, f, {
        "dataset_id": "silver/vector/services", "owner_module": OWNER, "source_id": src,
        "crs": "EPSG:28992", "temporal_reference": f"OSM snapshot {snapshot}", "retrieval_date": snapshot,
        "version": VERSION, "processing_version": PROCESSING_VERSION, "license": "ODbL 1.0",
        "notes": common_notes + [
            "tags: " + "; ".join(f"{k}={v}" for k, v in SERVICE_TAGS.items()),
            "polygons/lines reduced to representative_point (always inside the shape)",
            "service_id = '<osm element>/<osm id>:<service_type>' (one OSM object can carry two service types)",
            "green_space here = leisure=park as access destinations; area-based green is silver/vector/green_public",
        ],
    }, {"dataset_id": "silver/vector/services", "generated_at": now_iso(), "run_mode": "sample",
        "checks": {k: qa[k] for k in ["status", "crs", "has_z", "unique_id", "geom_types"]}, "stats": s_stats})
    print("services:", s_stats, flush=True)

    snapshot = osm_snapshot("green_")
    green, g_stats = build_green(area_rd, area_wgs)
    qa = qa_vector(green, "green_public", "green_id")
    out = OUT / "green_public"
    out.mkdir(parents=True, exist_ok=True)
    f = out / "green_public.parquet"
    green.to_parquet(f)
    write_release(out, f, {
        "dataset_id": "silver/vector/green_public", "owner_module": OWNER, "source_id": src,
        "crs": "EPSG:28992", "temporal_reference": f"OSM snapshot {snapshot}", "retrieval_date": snapshot,
        "version": VERSION, "processing_version": PROCESSING_VERSION, "license": "ODbL 1.0",
        "notes": common_notes + [
            "tags: " + "; ".join(f"{k}={v}" for k, v in GREEN_TAGS.items()),
            "access=private / access=no removed (SCHEMA 1.9: access != private)",
            "one row per OSM object; if an object has two green tags the first of park > garden > "
            "recreation_ground > forest is kept",
            "polygons clipped to the study area; area_m2 is the clipped area",
            "overlaps removed (planar partition): where polygons overlap, the area goes to the highest rank "
            "park > garden > recreation_ground > forest (then lowest green_id); sum(area_m2) equals the "
            "dissolved green area, so area can be summed without double counting",
            "supersedes run 20261126T022201464Z-190f, whose polygons overlapped (5.62 km2 double counted)",
            "leisure=garden includes public gardens only when not tagged private; untagged private gardens "
            "may remain (OSM tagging limit)",
        ],
    }, {"dataset_id": "silver/vector/green_public", "generated_at": now_iso(), "run_mode": "sample",
        "checks": {k: qa[k] for k in ["status", "crs", "has_z", "unique_id", "geom_types"]}, "stats": g_stats})
    print("green_public:", g_stats, flush=True)


if __name__ == "__main__":
    main()
