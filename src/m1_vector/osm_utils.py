"""OSM helpers for M1: polite Overpass access (pause + retries + local cache) and small geometry tools."""
import time

import geopandas as gpd
import pandas as pd

from m1_utils import DATA


def setup(timeout_s=300):
    """Local cache in data/m1/osm_cache (ignored by Git): a finished request is never repeated."""
    import osmnx as ox

    ox.settings.use_cache = True
    ox.settings.cache_folder = str(DATA / "osm_cache")
    ox.settings.requests_timeout = timeout_s


def buffered_area(tile, km):
    """Golden Tile buffered by `km` km: (polygon in EPSG:4326 for Overpass, GeoSeries in EPSG:28992)."""
    area = gpd.GeoSeries([tile.geometry.union_all().buffer(km * 1000)], crs=28992)
    return area.to_crs(4326).iloc[0], area


def call_with_retries(fn, label, retries=3, wait_s=30):
    """Run fn() with retries and growing waits (30 s, 60 s, 90 s ...): Overpass sometimes answers 429 or 502."""
    for attempt in range(1, retries + 1):
        try:
            return fn()
        except Exception as e:
            wait = wait_s * attempt
            print(f"[overpass] {label}: attempt {attempt}/{retries} failed: {type(e).__name__} "
                  f"{str(e)[:150]} | waiting {wait} s", flush=True)
            time.sleep(wait)
    raise SystemExit(f"Overpass failed for {label}: stopped. Run again later (finished requests stay in the cache).")


def fetch_features(poly, tags, pause_s=10, retries=3, retry_wait_s=30, label=""):
    """ox.features_from_polygon with a pause after every request and retries with growing waits."""
    import osmnx as ox

    for attempt in range(1, retries + 1):
        try:
            t = time.time()
            feats = ox.features_from_polygon(poly, tags=tags)
            print(f"[overpass] {label or tags}: {len(feats)} features | {time.time() - t:.0f} s", flush=True)
            time.sleep(pause_s)
            return feats
        except Exception as e:
            wait = retry_wait_s * attempt
            print(f"[overpass] {label}: attempt {attempt}/{retries} failed: {type(e).__name__} "
                  f"{str(e)[:150]} | waiting {wait} s", flush=True)
            time.sleep(wait)
    raise SystemExit(f"Overpass failed for {label}: stopped. Run again later (finished requests stay in the cache).")


def osm_ids(feats):
    """'node/123', 'way/456' or 'relation/789' from the (element, id) index that osmnx returns."""
    if feats.index.nlevels < 2:
        return pd.Series([f"osm/{i}" for i in feats.index], index=feats.index)
    idx = feats.index.to_frame(index=False)
    return pd.Series([f"{a}/{b}" for a, b in zip(idx.iloc[:, 0], idx.iloc[:, 1])], index=feats.index)


def apply_exclusions(feats, rules):
    """Drop features by healthcare:speciality (any value of the ';' list), by the value of other OSM tags
    (rules['tags'], e.g. emergency: ["no"]) or by part of the name."""
    counts = {"excluded_by_speciality": 0, "excluded_by_name": 0}
    if not rules:
        return feats, counts
    drop = pd.Series(False, index=feats.index)
    spec_bad = {s.lower() for s in rules.get("speciality", [])}
    if spec_bad and "healthcare:speciality" in feats.columns:
        vals = feats["healthcare:speciality"].fillna("").astype(str).str.lower()
        by_spec = vals.map(lambda v: bool(spec_bad & {x.strip() for x in v.split(";")}))
        counts["excluded_by_speciality"] = int(by_spec.sum())
        drop = drop | by_spec
    for key, bad in (rules.get("tags") or {}).items():
        if key in feats.columns:
            bad_values = {str(b).lower() for b in bad}
            by_tag = feats[key].astype(str).str.lower().isin(bad_values) & ~drop
            counts[f"excluded_by_{key}"] = int(by_tag.sum())
            drop = drop | by_tag
    names_bad = [n.lower() for n in rules.get("name_contains", [])]
    if names_bad and "name" in feats.columns:
        nm = feats["name"].fillna("").astype(str).str.lower()
        by_name = nm.map(lambda v: any(b in v for b in names_bad)) & ~drop
        counts["excluded_by_name"] = int(by_name.sum())
        drop = drop | by_name
    return feats[~drop], counts


def to_points(g, stype, ids):
    """GeoDataFrame in EPSG:28992 -> one point per feature (polygons -> representative point).

    ids: the OSM key of every row ('way/123'). Returns (points, outlines, dropped): outlines are the polygon
    shapes (for the duplicate check), dropped = features that are neither point nor polygon.
    """
    g = g.reset_index(drop=True)
    ids = pd.Series([str(i) for i in ids])
    kind = g.geom_type
    is_poly = kind.isin(["Polygon", "MultiPolygon"])
    keep = is_poly | (kind == "Point")
    dropped = int((~keep).sum())
    g, ids, is_poly = g[keep].reset_index(drop=True), ids[keep].reset_index(drop=True), is_poly[keep].reset_index(drop=True)
    shapes = g.geometry.make_valid()
    rep = shapes.representative_point()
    points = gpd.GeoSeries([r if p else s for s, r, p in zip(shapes, rep, is_poly)], crs=28992)
    name = g["name"] if "name" in g.columns else pd.Series([None] * len(g))
    out = gpd.GeoDataFrame(
        {"osm_key": ids.to_numpy(), "service_type": stype, "name": name.to_numpy(),
         "is_polygon": is_poly.to_numpy(), "source_geom_type": g.geom_type.to_numpy()},
        geometry=points.to_numpy(), crs=28992,
    )
    return out, shapes[is_poly], dropped


def dedupe(points, outlines, dist_m):
    """Remove duplicates of one place: (A) a point inside a polygon of the same type,
    (B) the same name closer than dist_m. Polygons win over points."""
    stats = {"dup_point_inside_polygon": 0, "dup_same_name_close": 0}
    pts = points.copy()
    if len(outlines):
        inside = pts.loc[~pts["is_polygon"], "geometry"].within(outlines.union_all())
        drop = inside[inside].index
        stats["dup_point_inside_polygon"] = int(len(drop))
        pts = pts.drop(index=drop)
    pts = pts.sort_values("is_polygon", ascending=False, kind="stable")
    keep, seen = [], {}
    for idx, name, geom in zip(pts.index, pts["name"], pts.geometry):
        key = "" if pd.isna(name) else str(name).strip().lower()
        if key:
            if any(geom.distance(other) <= dist_m for other in seen.get(key, [])):
                stats["dup_same_name_close"] += 1
                continue
            seen.setdefault(key, []).append(geom)
        keep.append(idx)
    return pts.loc[keep], stats
