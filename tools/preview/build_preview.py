"""Dev-only: build one offline HTML file (deck.gl inlined) that previews M3 terrain + water flow paths.

Reads the outputs of src.m3_fusion.run_terrain_flow (flow_paths.parquet, terrain_columns.parquet,
qa_report.json), the DTM it ran on and the waterbodies it burned. Writes a single self-contained HTML file:
no network requests, so it opens from disk or from any static server.

    python tools/preview/build_preview.py --dtm <dtm.tif> --run-dir <run_terrain_flow --out> \
        --waterbodies <waterbodies.parquet> --deck <deck.gl 8.9.36 dist.min.js> --out preview.html

Not a product: M5 builds the real app (docs/m3_m5_handoff.md).
"""
from __future__ import annotations

import argparse
import base64
import io
import itertools
import json
import sys
from pathlib import Path

import geopandas as gpd
import h3
import numpy as np
import pandas as pd
import pyproj
import rasterio
from PIL import Image
from rasterio import features
from rasterio.warp import Resampling, calculate_default_transform, reproject
from scipy.ndimage import gaussian_filter, grey_opening, zoom
from shapely.geometry import LineString

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from src.m3_fusion.hydro import fill_holes

TEX_M = 6.0              # texture pixel, metres (square on the ground; the DTM is 5 m)
CHUNKS = 8                # --tiles-out: CHUNKS x CHUNKS terrain chunks, each with its own texture pyramid
CHUNK_LODS = (512, 1024, 2048, 4096)   # texture sizes per chunk; 4096 over ~3 km is ~0.75 m
AERIAL_K = 2              # aerial photo texture is this many times finer than the relief texture (3 m, 8K)
TEX_MAX = 4096           # longest texture side: 4K, and the WebGL texture limit every phone supports
MESH_MAX = 2048          # mesh grid cells along the long side (~12 m on the golden DTM; the page's RTIN grid is 2049)
PALETTE = [              # polders (0..0.8): deep olive -> moss -> sage -> khaki; ridge (0.8..1): heath -> sand
    (0.00, (38, 66, 46)), (0.18, (72, 104, 62)), (0.36, (122, 140, 84)),
    (0.58, (168, 162, 108)), (0.80, (196, 184, 138)), (0.90, (178, 154, 112)), (1.00, (222, 206, 172)),
]


def args():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dtm", required=True)
    ap.add_argument("--run-dir", required=True)
    ap.add_argument("--waterbodies")
    ap.add_argument("--deck", required=True, help="deck.gl 8.9.36 dist.min.js (npm pack deck.gl@8.9.36)")
    ap.add_argument("--out", required=True)
    ap.add_argument("--title", default="Utrecht golden tile")
    ap.add_argument("--outline", help="polygons of the study area (any CRS) for the outline; default: the Golden Tile cells")
    ap.add_argument("--dim-outside", action="store_true", help="darken the ground outside the DTM's data (sea, outside the AOI)")
    ap.add_argument("--chunks", help="index.json written by aoi_chunks.py (buildings and waterways in files loaded by view; "
                                     "the folder must sit next to --out, and the page must be served, not opened as a file)")
    ap.add_argument("--skip-tiles", action="store_true", help="--tiles-out: keep the chunk textures already there "
                                                              "(same DTM, photo and --tile-chunks as when they were written)")
    ap.add_argument("--tile-chunks", type=int, default=CHUNKS, help="--tiles-out: chunks per side (a larger area needs more)")
    ap.add_argument("--flow-run-id", default="", help="run_id of gold/hydro/flow_paths when --run-dir is a published run")
    ap.add_argument("--no-analytics", action="store_true", help="leave the Analytics drawer (filters, top cells, CSV "
                    "export) out of the page")
    ap.add_argument("--streams-dir", help="output folder of run_terrain_flow for a part of the area (flow_paths.parquet, "
                    "outlets.parquet): its 5 m stream network and outlets are drawn on top, as their own overlay")
    ap.add_argument("--streams-run-id", default="", help="run_id of gold/hydro/flow_paths behind --streams-dir")
    ap.add_argument("--streams-outlets-run-id", default="", help="run_id of gold/hydro/outlets behind --streams-dir")
    ap.add_argument("--streams-name", default="Golden Tile", help="what that part of the area is called in the page")
    ap.add_argument("--streams-whole", action="store_true", help="--streams-dir covers the whole area (run_flow_tiled), "
                    "not a part of it: the page then words its ends as network ends, not as a tile edge")
    ap.add_argument("--livability", help="M4 final_livability_table.parquet (product.json next to it): risk colours")
    ap.add_argument("--livability-run-id", default="", help="run_id of that table, shown in the panel")
    ap.add_argument("--master-table", help="gold master_table.parquet the M4 run used: missing_reason_* per cell")
    ap.add_argument("--services", help="M1 silver/vector/services (points: school, grocery, pharmacy, hospital, ...)")
    ap.add_argument("--buildings", help="M1 silver/vector/buildings (3D BAG footprints + height_m): 3D buildings")
    ap.add_argument("--min-building-m2", type=float, default=30.0, help="skip smaller footprints (sheds)")
    ap.add_argument("--aerial", help="RGB GeoTIFF from fetch_luchtfoto.py (PDOK Luchtfoto, CC BY 4.0): photo ground")
    ap.add_argument("--tiles-out", help="write the aerial photo as on-demand chunk textures here (a folder next to --out) "
                                        "instead of embedding it; the page then needs tools/preview/serve.py")
    ap.add_argument("--green", help="M1 silver/vector/green_public (polygons), tinted into the terrain texture")
    return ap.parse_args()


# M4 indicators shown in the H3 view. Labels are plain-language names for the M4 registry ids; units, polarity,
# colour rule and domain come from M4's product.json, not from here.
INDICATORS = {
    "livability_score": "Livability score", "flood_domain_score": "Flood screening score",
    "lst_mean_c": "Summer surface temperature", "imperv_frac": "Sealed surface", "canopy_fraction": "Tree canopy",
    "bluespot_max_m": "Deepest depression (bluespot)", "bluespot_mean_m": "Mean depression depth",
    "flow_acc_p90": "Runoff concentration", "rain_annual_mm": "Annual rainfall",
    "no2_ugm3": "NO\u2082", "pm25_ugm3": "PM2.5",
    "svc_hospital_m": "Drive distance to hospital", "pop_share_within_15min": "Residents within 15 min of a hospital",
    "ndvi_mean": "Vegetation (NDVI)", "green_m2_per_capita": "Public green per resident",
    "built_ratio": "Built-up share", "ndsm_p90": "Surface height p90", "mean_height_m": "Mean building height",
    "building_volume_m3": "Building volume", "pop_total": "Residents", "n_buildings": "Buildings",
}


def source_run(path: str | None) -> str | None:
    """run_id from the _source.json that sits next to a lake download, if there is one."""
    if not path:
        return None
    f = Path(path).parent / "_source.json"
    return json.loads(f.read_text()).get("run_id") if f.exists() else None


def jpg_b64(a, quality=90, subsampling=0):
    """Shaded relief is photo-like: JPEG is ~5x smaller than PNG at this size with no visible loss."""
    buf = io.BytesIO()
    Image.fromarray(a).save(buf, "JPEG", quality=quality, subsampling=subsampling, optimize=True)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()


def hillshade(z, cell_x, cell_y, az=315, alt=38, ex=8.0):
    gy, gx = np.gradient(z * ex, cell_y, cell_x)
    slope = np.pi / 2 - np.arctan(np.hypot(gx, gy))
    aspect = np.arctan2(-gx, gy)
    a, al = np.radians(az), np.radians(alt)
    return np.clip(np.sin(al) * np.sin(slope) + np.cos(al) * np.cos(slope) * np.cos(a - aspect), 0, 1)


def despike(z, px_m, length_m=150.0, min_drop_m=3.0):
    """Remove compact bumps (viaduct stubs, mounds, fill artefacts) that vertical exaggeration turns into needles.

    Opening with line elements in 8 directions, keeping the highest: anything at least length_m long in some
    direction (dikes, embankments, real ridges) survives, a bump shorter than that in every direction is cut to
    its surroundings. Only cells lowered by more than min_drop_m change. Display only, never the published data.
    """
    n = max(3, round(length_m / px_m) | 1)
    c = n // 2
    best = np.full(z.shape, -np.inf, "float32")
    for k in range(8):
        ang = np.pi * k / 8
        fp = np.zeros((n, n), bool)
        for t in np.linspace(-c, c, 2 * n):
            fp[round(c - t * np.sin(ang)), round(c + t * np.cos(ang))] = True
        best = np.maximum(best, grey_opening(z, footprint=fp, mode="nearest"))
    cut = (z - best) > min_drop_m
    out = np.where(cut, best, z)
    return out, int(cut.sum())


def write_chunk_textures(aerial: str, out: Path, bounds, lit: np.ndarray, lit_tr, CHUNKS: int = CHUNKS,
                         outside: np.ndarray | None = None, cells: list | None = None) -> dict:
    """Aerial photo as CHUNKS x CHUNKS textures over the mesh extent, each at every size in CHUNK_LODS.

    The page draws the terrain as the same chunks and loads, per chunk, the size its place on screen needs. The
    photo is lit by the relief shading (lit), like the embedded texture. Files: <out>/<size>/<col>_<row>.jpg.
    With `cells` (the study area's cell polygons, lon/lat) the dark outside is drawn from them at the chunk's own
    pixel, so its edge is the hexagons; without them it is `outside`, which is only as fine as the embedded texture.
    """
    west, south, east, north = bounds
    full = CHUNK_LODS[-1]
    cw, ch = (east - west) / CHUNKS, (north - south) / CHUNKS
    for size in CHUNK_LODS:
        (out / str(size)).mkdir(parents=True, exist_ok=True)
    total = 0
    tree = None
    if outside is not None and cells:
        import shapely
        tree = shapely.STRtree(cells)
    with rasterio.open(aerial) as s:
        for cy, cx in itertools.product(range(CHUNKS), repeat=2):
            tr = rasterio.transform.from_origin(west + cx * cw, north - cy * ch, cw / full, ch / full)
            px = np.zeros((3, full, full), "uint8")
            reproject(rasterio.band(s, [1, 2, 3]), px, dst_transform=tr, dst_crs="EPSG:4326",
                      resampling=Resampling.bilinear)
            if tree is not None:                                # outside the cells: dark, like the elevation ground
                x0, y1 = west + cx * cw, north - cy * ch
                hit = tree.query(shapely.box(x0, y1 - ch, x0 + cw, y1))
                om = np.ones((full, full), "uint8")
                if len(hit):
                    om = features.rasterize(((cells[i], 0) for i in hit), out_shape=(full, full), transform=tr,
                                            fill=1, dtype="uint8")
                px[:, om == 1] = 0
            elif outside is not None:                           # the same from the texture grid, when there are no cells
                of = np.zeros((full, full), "float32")          # (the service returns white tiles off the coast)
                reproject(outside.astype("float32"), of, src_transform=lit_tr, src_crs="EPSG:4326", dst_transform=tr,
                          dst_crs="EPSG:4326", resampling=Resampling.nearest)
                om = (of > 0.5).astype("uint8")                 # plain numbers: no no-data value for the warp to drop
                px[:, om == 1] = 0
            if not px.any():                                    # sea, or outside a land-only mosaic: nothing to show
                for size in CHUNK_LODS:
                    f = out / str(size) / f"{cx}_{cy}.jpg"
                    Image.new("RGB", (16, 16), (17, 22, 24)).save(f, "JPEG", quality=86)
                    total += f.stat().st_size
                continue
            shade = np.ones((full, full), "float32")
            reproject(lit.astype("float32"), shade, src_transform=lit_tr, src_crs="EPSG:4326", dst_transform=tr,
                      dst_crs="EPSG:4326", resampling=Resampling.bilinear)
            rgb = np.clip(px.transpose(1, 2, 0) * (shade[..., None] * 1.06), 0, 255).astype("uint8")
            if outside is not None:
                rgb[om == 1] = (17, 22, 24)
            img = Image.fromarray(rgb)
            for size in CHUNK_LODS:
                f = out / str(size) / f"{cx}_{cy}.jpg"
                (img if size == full else img.resize((size, size), Image.LANCZOS)).save(
                    f, "JPEG", quality=86, subsampling=2, optimize=True)
                total += f.stat().st_size
            print(f"  chunk {cy * CHUNKS + cx + 1}/{CHUNKS * CHUNKS}", flush=True)
    print(f"chunk textures: {CHUNKS}x{CHUNKS} x {CHUNK_LODS}, {total / 1e6:.0f} MB in {out}")
    return {"k": CHUNKS, "lods": list(CHUNK_LODS), "bounds": [west, south, east, north]}


def tint(t):
    stops = np.array([s for s, _ in PALETTE])
    cols = np.array([c for _, c in PALETTE], float)
    return np.stack([np.interp(t, stops, cols[:, i]) for i in range(3)], -1)


def num(v, d=3):
    return None if pd.isna(v) else round(float(v), d)


def pack_buildings(geoms, tris, heights, crs, bounds, roof=None):
    """Binary block of building parts for the page (see encode_buildings): -> (bytes, parts, vertices).
    Vertices are uint16 lon/lat over `bounds` (west, south, east, north)."""
    import shapely

    west, south, east, north = bounds
    to4326 = pyproj.Transformer.from_crs(crs, 4326, always_xy=True)
    qx = lambda lon: np.clip(np.round((lon - west) / (east - west) * 65535), 0, 65535)
    qy = lambda lat: np.clip(np.round((north - lat) / (north - south) * 65535), 0, 65535)
    verts, tri_idx, starts, n_ext, n_tri, hdm, rgb = [], [], [], [], [], [], []
    nv = 0
    for gi, (g, tr_, hgt) in enumerate(zip(geoms, tris, heights)):
        rings = [np.asarray(g.exterior.coords)[:-1]] + [np.asarray(r.coords)[:-1] for r in g.interiors]
        pts = np.vstack(rings)
        if len(pts) > 255 or len(pts) < 3:
            continue
        lookup = {(round(x, 3), round(y, 3)): i for i, (x, y) in enumerate(pts)}
        local = []
        ok = True
        for tri in shapely.get_parts(tr_):
            c = np.asarray(tri.exterior.coords)[:3]
            ids = [lookup.get((round(x, 3), round(y, 3))) for x, y in c]
            if None in ids:
                ok = False
                break
            local.extend(ids)
        if not ok or not local:
            continue
        lon, lat = to4326.transform(pts[:, 0], pts[:, 1])
        verts.append(np.c_[qx(lon), qy(lat)].astype("<u2"))
        tri_idx.append(np.asarray(local, "u1"))
        starts.append(nv)
        nv += len(pts)
        n_ext.append(len(rings[0]))
        n_tri.append(len(local) // 3)
        hdm.append(min(65535, round(float(hgt) * 10)))
        if roof is not None:
            rgb.append(roof[gi])
    blob = b"".join([
        np.asarray([len(starts)], "<u4").tobytes(),
        np.asarray(n_ext, "u1").tobytes(), np.asarray([len(v) for v in verts], "u1").tobytes(),
        np.asarray(n_tri, "<u2").tobytes(), np.asarray(hdm, "<u2").tobytes(),
        np.concatenate(verts).tobytes(), np.concatenate(tri_idx).tobytes(),
        np.asarray(rgb, "u1").tobytes() if rgb else b"",
    ])
    return blob, len(starts), nv


def encode_buildings(path: str, min_m2: float, bounds, aerial: str | None = None) -> dict:
    """3D BAG footprints -> compact binary for one extruded mesh built in the browser.

    Per part: vertices (exterior ring, then holes) as uint16 lon/lat over the tile bounds (~0.4 m), roof triangles
    from a constrained Delaunay triangulation as uint8 local indices, exterior ring length, height in dm.
    With an aerial photo, one roof colour per part too (mean of 3x3 photo pixels at a point inside the footprint).
    Everything is gzipped and base64'd; the page inflates it with DecompressionStream.
    """
    import gzip

    import shapely

    west, south, east, north = bounds
    bd = gpd.read_parquet(path)
    t = pyproj.Transformer.from_crs(4326, bd.crs, always_xy=True)
    (x0, x1), (y0, y1) = t.transform([west, east], [south, north])
    bd = bd.cx[min(x0, x1):max(x0, x1), min(y0, y1):max(y0, y1)]
    bd = bd[(bd.area >= min_m2) & bd.height_m.notna() & (bd.height_m > 0)].explode(index_parts=False)
    geoms = shapely.simplify(bd.geometry.values, 0.3)
    keep = ~shapely.is_empty(geoms) & (shapely.get_type_id(geoms) == 3)
    geoms, heights = geoms[keep], bd.height_m.values[keep]
    tris = shapely.constrained_delaunay_triangles(geoms)
    roof = None
    if aerial:
        with rasterio.open(aerial) as s:
            assert s.crs == bd.crs, "aerial photo and buildings must share a CRS"
            f = max(1, round(2.0 / s.res[0]))           # read at ~2 m: a fine mosaic does not fit in memory
            img = s.read(out_shape=(3, s.height // f, s.width // f), resampling=Resampling.average)
            inv = ~(s.transform * s.transform.scale(s.width / img.shape[2], s.height / img.shape[1]))
        inside_pt = shapely.point_on_surface(geoms)
        cf, rf = inv * (shapely.get_x(inside_pt), shapely.get_y(inside_pt))
        acc = np.zeros((3, len(geoms)), "float32")
        for dr, dc in itertools.product((-1, 0, 1), repeat=2):
            r = np.clip(rf.astype(int) + dr, 0, img.shape[1] - 1)
            c = np.clip(cf.astype(int) + dc, 0, img.shape[2] - 1)
            acc += img[:, r, c]
        roof = np.round(acc / 9).astype("u1").T
        del img
    blob, n_parts, nv = pack_buildings(geoms, tris, heights, bd.crs, bounds, roof)
    gz = gzip.compress(blob, 9)
    print(f"buildings: {n_parts} parts, {nv} vertices, {len(blob) / 1e6:.1f} MB raw, {len(gz) / 1e6:.1f} MB gz")
    return {"n": n_parts, "rgb": roof is not None, "gz": base64.b64encode(gz).decode()}


def chaikin(xy, rounds=3):
    """Corner cutting; keeps the first and last vertex."""
    for _ in range(rounds):
        if len(xy) < 3:
            return xy
        q = 0.75 * xy[:-1] + 0.25 * xy[1:]
        r = 0.25 * xy[:-1] + 0.75 * xy[1:]
        xy = np.vstack([xy[:1], np.column_stack([q, r]).reshape(-1, 2)[1:-1], xy[-1:]])
    return xy


def main():
    a = args()
    run = Path(a.run_dir)

    # ---- terrain: hole-filled DTM -> EPSG:4326 texture grid ----------------------------------------------------
    with rasterio.open(a.dtm) as src:
        raw = src.read(1).astype("float32")
        no_data = (raw == -9999) | ~np.isfinite(raw)             # before the holes are filled: sea, outside the area
        dem = fill_holes(raw)
        dem[dem == -9999] = np.nan
        tr, crs, w, h, b = src.transform, src.crs, src.width, src.height, src.bounds
    _, lat_c = pyproj.Transformer.from_crs(crs, 4326, always_xy=True).transform((b.left + b.right) / 2,
                                                                                (b.bottom + b.top) / 2)
    rx, ry = TEX_M / (111320 * np.cos(np.radians(lat_c))), TEX_M / 110574.0
    _, dw, dh = calculate_default_transform(crs, "EPSG:4326", w, h, *b, resolution=(rx, ry))
    if max(dw, dh) > TEX_MAX:                                   # coarser than TEX_M on a big DTM, never > 4K
        k = max(dw, dh) / TEX_MAX
        rx, ry = rx * k, ry * k
    dst_tr, dw, dh = calculate_default_transform(crs, "EPSG:4326", w, h, *b, resolution=(rx, ry))
    d4 = np.full((dh, dw), np.nan, dtype="float32")
    reproject(dem, d4, src_transform=tr, src_crs=crs, dst_transform=dst_tr, dst_crs="EPSG:4326",
              resampling=Resampling.average, src_nodata=np.nan, dst_nodata=np.nan)
    if a.dim_outside:                                           # keep "no data" as no data: flat and dark, not interpolated
        of4 = np.ones((dh, dw), dtype="float32")                # plain numbers: with a no-data value the warp drops the 1s
        reproject(no_data.astype("float32"), of4, src_transform=tr, src_crs=crs, dst_transform=dst_tr,
                  dst_crs="EPSG:4326", resampling=Resampling.nearest, init_dest_nodata=False)
        out4 = (of4 > 0.5).astype("uint8")
        d4[out4 == 1] = np.nan
    inside = np.isfinite(d4)
    west, north = dst_tr.c, dst_tr.f
    east, south = west + dw * dst_tr.a, north + dh * dst_tr.e
    # colour stretch on the bulk of the tile (p0.5..p98): Utrecht is mostly 0..5 m NAP, the ridge in the east saturates
    zlo, zhi = (float(np.nanpercentile(d4, q)) for q in (0.5, 98))
    d4 = np.where(inside, np.maximum(d4, zlo - 2), zlo)        # no upper clip: the Heuvelrug keeps its real height
    d4, n_cut = despike(d4, dst_tr.a * 111320 * np.cos(np.radians(lat_c)))
    print(f"despike: {n_cut} texture cells lowered ({100 * n_cut / d4.size:.2f} %)")
    ztop = float(np.nanmax(d4))
    lat0 = (north + south) / 2
    mx, my = 111320 * np.cos(np.radians(lat0)), 110574.0

    # colour: the polders (zlo..zhi) use the lower 80 % of the palette, the ridge above zhi the upper 20 %
    t_low = np.clip((d4 - zlo) / (zhi - zlo), 0, 1) ** 0.55 * 0.8
    t_high = 0.8 + 0.2 * np.clip((d4 - zhi) / max(ztop - zhi, 1e-3), 0, 1) ** 0.7
    t = np.where(d4 <= zhi, t_low, t_high)
    # shading: three lights (NW key, W and N fill) on a lightly smoothed surface; the 5 m DTM has survey stripes
    zs = gaussian_filter(d4, 0.8)
    cx, cy = dst_tr.a * mx, -dst_tr.e * my
    hs = (0.6 * hillshade(zs, cx, cy, az=315, alt=35, ex=5.0) + 0.25 * hillshade(zs, cx, cy, az=255, alt=45, ex=5.0)
          + 0.15 * hillshade(zs, cx, cy, az=10, alt=50, ex=5.0))
    gy, gx = np.gradient(zs, cy, cx)
    slope = np.clip(np.hypot(gx, gy) / 0.35, 0, 1)             # steep banks a little darker, like real relief maps
    tex = tint(t) * (0.40 + 0.80 * hs[..., None]) * (1 - 0.18 * slope[..., None])
    if a.green:                                                 # public green: woods darker, parks lighter
        gp = gpd.read_parquet(a.green).to_crs(4326)
        for kinds, col, k in ((("forest",), (40, 82, 48), 0.38), (("park", "garden", "recreation_ground"),
                                                                    (92, 132, 70), 0.30)):
            sel = gp[gp.green_type.isin(kinds)]
            if len(sel):
                gm = features.rasterize(((g, 1) for g in sel.geometry if g is not None), out_shape=d4.shape,
                                        transform=dst_tr, fill=0).astype(bool)
                tex[gm] = tex[gm] * (1 - k) + np.array(col) * k
    if a.waterbodies:
        wb = gpd.read_parquet(a.waterbodies).to_crs(4326)
        wm = features.rasterize(((g, 1) for g in wb.geometry if g is not None), out_shape=d4.shape,
                                transform=dst_tr, fill=0).astype(bool)
        tex[wm] = tex[wm] * 0.35 + np.array([46, 92, 110]) * 0.65
    if a.dim_outside:                                           # a whole study area: its bounding box is mostly not land
        tex[~inside] = np.array([17, 22, 24])
    tex = np.clip(tex, 0, 255).astype("uint8")
    tex_a = None
    if a.aerial and not a.tiles_out:
        # aerial photo on the same grid, AERIAL_K times finer, so both textures share the mesh uv (wall rows scale too)
        k = AERIAL_K
        ah, aw = dh * k, dw * k
        a_tr = dst_tr * dst_tr.scale(1 / k, 1 / k)
        with rasterio.open(a.aerial) as s:
            photo = np.zeros((3, ah, aw), "uint8")
            reproject(s.read(), photo, src_transform=s.transform, src_crs=s.crs, dst_transform=a_tr,
                      dst_crs="EPSG:4326", resampling=Resampling.lanczos if s.res[0] * 1.2 > TEX_M / k
                      else Resampling.average)
        # a little relief shading on top: the photo is flat-lit, the mesh needs the slopes to read
        lit = zoom(0.72 + 0.46 * hs, k, order=1)[..., None]
        px = np.clip(photo.transpose(1, 2, 0).astype("float32") * lit * 1.06, 0, 255).astype("uint8")
        del photo, lit
        tex_a = jpg_b64(np.vstack([px, np.tile(np.array([[[24, 33, 29]]], "uint8"), (2 * k, aw, 1))]),
                        quality=84, subsampling=2)
        del px
    # one extra row at the bottom: the colour of the block's side walls (uv v = 1)
    tex = np.vstack([tex, np.tile(np.array([[[24, 33, 29]]], "uint8"), (2, dw, 1))])

    step = max(1, int(np.ceil(max(dh, dw) / MESH_MAX)))
    # low-pass before decimating, so the mesh is the average surface and not aliased single pixels
    grid = (gaussian_filter(d4, step / 2) if step > 1 else d4)[::step, ::step].astype("float32")
    gh, gw = grid.shape
    g_e, g_s = west + (gw - 1) * step * dst_tr.a, north + (gh - 1) * step * dst_tr.e

    tiles = None
    if a.aerial and a.tiles_out:
        done = Path(a.tiles_out) / str(CHUNK_LODS[-1]) / f"{a.tile_chunks - 1}_{a.tile_chunks - 1}.jpg"
        if a.skip_tiles and done.exists():
            tiles = {"k": a.tile_chunks, "lods": list(CHUNK_LODS), "bounds": [west, g_s, g_e, north]}
        else:
            cell_polys = None
            if a.dim_outside:                                   # the cells that have a height: what the DTM mask keeps
                from shapely.geometry import Polygon
                ct = pd.read_parquet(run / "terrain_columns.parquet", columns=["h3_id", "dem_mean_m"])
                cell_polys = [Polygon([(lng, lat) for lat, lng in h3.cell_to_boundary(c)])
                              for c in ct.h3_id[ct.dem_mean_m.notna()]]
            tiles = write_chunk_textures(a.aerial, Path(a.tiles_out), (west, g_s, g_e, north), 0.72 + 0.46 * hs, dst_tr,
                                         a.tile_chunks, out4 if a.dim_outside else None, cell_polys)
        tiles["dir"] = Path(a.tiles_out).resolve().relative_to(Path(a.out).resolve().parent).as_posix()

    def z_mesh(lon, lat):
        """Bilinear height from the mesh grid itself, so lines sit on the drawn surface, not under it."""
        fx = np.clip((np.asarray(lon) - west) / (g_e - west) * (gw - 1), 0, gw - 1.001)
        fy = np.clip((north - np.asarray(lat)) / (north - g_s) * (gh - 1), 0, gh - 1.001)
        c0, r0 = fx.astype(int), fy.astype(int)
        u, v = fx - c0, fy - r0
        return ((grid[r0, c0] * (1 - u) + grid[r0, c0 + 1] * u) * (1 - v)
                + (grid[r0 + 1, c0] * (1 - u) + grid[r0 + 1, c0 + 1] * u) * v)

    # ---- flow paths: drop time = distance still to go to the outlet -----------------------------------------------
    to4326 = pyproj.Transformer.from_crs(28992, 4326, always_xy=True)

    def encode_paths(fp):
        """Reaches for the page: smoothed line with the mesh height, and per vertex the time a drop passes it."""
        down = dict(zip(fp.segment_id, fp.downstream_segment_id))
        length = dict(zip(fp.segment_id, fp.length_m))
        below: dict = {}

        def dist_below(s):
            if s not in below:
                d = down[s]
                below[s] = 0.0 if pd.isna(d) else length[int(d)] + dist_below(int(d))
            return below[s]

        paths, dmax = [], 0.0
        for row in fp.itertuples():
            # display only: round off the D8 staircase (Chaikin, end points kept so reaches still join), then a
            # vertex every <= 40 m so the line follows the relief
            # D8 lines step pixel by pixel: drop the stairs first (~one 5 m pixel diagonal), then round the corners
            coarse = np.asarray(row.geometry.simplify(7.5).coords)
            smooth = LineString(chaikin(coarse, rounds=3)).simplify(0.5)
            xy = np.asarray(smooth.segmentize(40.0).coords)
            along = np.r_[0, np.cumsum(np.hypot(*np.diff(xy, axis=0).T))]
            to_out = (along[-1] - along) + dist_below(row.segment_id)
            dmax = max(dmax, float(to_out[0]))
            lon, lat = to4326.transform(xy[:, 0], xy[:, 1])
            paths.append({"p": np.round(np.c_[lon, lat, z_mesh(lon, lat)], 6).tolist(),
                          "d": np.round(to_out, 1).tolist(), "o": int(row.strahler_order),
                          "a": round(row.flow_acc_m2 / 1e6, 2), "id": int(row.segment_id),
                          "ds": -1 if pd.isna(row.downstream_segment_id) else int(row.downstream_segment_id),
                          "len": round(float(row.length_m), 1), "z0": round(float(row.z_start_m), 2),
                          "z1": round(float(row.z_end_m), 2)})
        for p in paths:
            p["t"] = [round(dmax - d, 1) for d in p.pop("d")]
        paths.sort(key=lambda p: p["o"])                        # trunks drawn last, on top
        return paths, dmax

    fp = gpd.read_parquet(run / "flow_paths.parquet")
    paths, dmax = encode_paths(fp)

    # ---- H3 hexes ----------------------------------------------------------------------------------------------------
    tc = pd.read_parquet(run / "terrain_columns.parquet")
    hexes = []
    for r in tc.itertuples():
        ring = [[round(lng, 6), round(lat, 6)] for lat, lng in h3.cell_to_boundary(r.h3_id)]
        hexes.append({"id": r.h3_id, "poly": ring,
                      "z": None if pd.isna(r.dem_mean_m) else round(float(r.dem_mean_m), 2),
                      "zmin": None if pd.isna(r.dem_min_m) else round(float(r.dem_min_m), 2),
                      "ds": None if pd.isna(r.downstream_h3_id) else r.downstream_h3_id,
                      "v": round(float(r.valid_pixel_frac_dem), 3)})
    zmap = {x["id"]: x["z"] for x in hexes}
    hidx = {x["id"]: i for i, x in enumerate(hexes)}

    # M4 (optional): livability score / risk class per cell, for the risk colours and the drop's impact summary
    m4 = None
    if a.livability:
        lt = pd.read_parquet(a.livability).set_index("h3_id")
        m4 = json.loads((Path(a.livability).parent / "product.json").read_text())
        for x in hexes:
            if x["id"] not in lt.index:
                continue
            r = lt.loc[x["id"]]
            x.update({"s": num(r["livability_score"]), "rc": str(r["risk_class"]),
                      "fd": num(r["flood_domain_score"]), "pop": num(r["pop_total_value"], 0),
                      "nb": num(r["n_buildings_value"], 0), "bs": num(r["bluespot_max_m_value"], 2)})

    # every M4 indicator, column-wise in hex order (NaN -> null, never 0), with completeness and missing_reason
    ind = {}
    if a.livability:
        lt = pd.read_parquet(a.livability).set_index("h3_id").reindex([x["id"] for x in hexes])
        mt = (pd.read_parquet(a.master_table).set_index("h3_id").reindex(lt.index) if a.master_table else None)
        for k, label in INDICATORS.items():
            vcol = k if k in ("livability_score", "flood_domain_score") else f"{k}_value"
            if vcol not in lt:
                continue
            v = lt[vcol].astype("float64")
            dig = 4 if v.abs().max() < 10 else 1
            e = {"label": label, "unit": m4["indicator_units"].get(k, "0..1 (1 = best)"),
                 "polarity": m4["polarity"].get(k, "higher_is_better"), "rule": m4["visualization_rule"].get(k, ""),
                 "domain": next((d for d, ids in m4["domains"].items() if k in ids), None),
                 "weight": m4["weights"].get(k), "vals": [None if pd.isna(x) else round(float(x), dig) for x in v]}
            if f"{k}_completeness" in lt:
                e["comp"] = [None if pd.isna(x) else round(float(x), 2) for x in lt[f"{k}_completeness"]]
            mr = f"missing_reason_{k}"
            if mt is not None and mr in mt and mt[mr].notna().any():
                e["miss"] = [None if pd.isna(x) else str(x) for x in mt[mr]]
            ind[k] = e

    # Hex flow, display only: follow each D8 reach through the res-9 cells it crosses. The master_table contract
    # (downstream_h3_id, lowest neighbour by dem_min_m) stays in the tooltip; on dead-flat polders it converges on
    # hex-level sinks ("stars"), which the D8 network does not.
    links: dict = {}
    seg_cells: dict = {}
    for row in fp.itertuples():
        xy = np.asarray(row.geometry.segmentize(20.0).coords)
        lon, lat = to4326.transform(xy[:, 0], xy[:, 1])
        seq = []
        for la, lo in zip(lat, lon):
            c = h3.latlng_to_cell(la, lo, 9)
            if not seq or seq[-1] != c:
                if seq and h3.grid_distance(seq[-1], c) > 1:
                    seq.extend(h3.grid_path_cells(seq[-1], c)[1:-1])
                seq.append(c)
        seg_cells[int(row.segment_id)] = [hidx[c] for c in seq if c in hidx]
        for c0, c1 in itertools.pairwise(seq):
            if c0 in zmap and c1 in zmap:
                key = (c0, c1)
                links[key] = max(links.get(key, 0), int(row.strahler_order))
    # timing: hops to the end of the hex network (downstream along links; ties to the higher order)
    nxt: dict = {}
    for (c0, c1), o in links.items():
        if c0 not in nxt or o > links[(c0, nxt[c0])]:
            nxt[c0] = c1
    hops: dict = {}

    def hops_left(c, seen=()):
        if c in hops:
            return hops[c]
        if c not in nxt or c in seen:
            hops[c] = 0
            return 0
        hops[c] = 1 + hops_left(nxt[c], seen + (c,))
        return hops[c]

    sys.setrecursionlimit(100000)
    hmax = max((hops_left(c) for c in nxt), default=0)
    hex_links = []
    for (c0, c1), o in links.items():
        if nxt.get(c0) != c1:
            continue
        (la, lo), (lb, lob) = h3.cell_to_latlng(c0), h3.cell_to_latlng(c1)
        k = hops_left(c0)
        hex_links.append({"p": [[round(lo, 6), round(la, 6), zmap[c0]], [round(lob, 6), round(lb, 6), zmap[c1]]],
                          "t": [hmax - k, hmax - k + 1], "o": o})
    hex_links.sort(key=lambda x: x["o"])

    for p in paths:
        p["h"] = seg_cells.get(p["id"], [])

    if a.outline:                                               # study-area rings, simplified to ~100 m
        og = gpd.read_parquet(a.outline)
        land = og.geometry.union_all().simplify(100)
        rings = gpd.GeoSeries([p.exterior for p in getattr(land, "geoms", [land]) if p.area > 2e5], crs=og.crs).to_crs(4326)
        outline = [[[round(x, 5), round(y, 5)] for x, y in list(r.coords)[:-1]] for r in rings]
    else:
        from src.common.tiles import golden_cells
        outline = [[[round(lng, 6), round(lat, 6)] for lat, lng in h3.cell_to_boundary(c)] for c in golden_cells()]

    services = []
    if a.services:
        sv = gpd.read_parquet(a.services).to_crs(4326)
        sv = sv.cx[west:east, south:north]
        if a.dim_outside:                                       # a whole study area: its box holds places outside it
            ids = set(tc.h3_id)
            sv = sv[[g is not None and h3.latlng_to_cell(g.y, g.x, 9) in ids for g in sv.geometry]]
        services = [[round(g.x, 6), round(g.y, 6), t, None if pd.isna(n) else str(n)]
                    for g, t, n in zip(sv.geometry, sv.service_type, sv["name"]) if g is not None]
    bld = encode_buildings(a.buildings, a.min_building_m2, (west, south, east, north), a.aerial) if a.buildings else None
    op = run / "outlets.parquet"
    outlets = []
    if op.exists():
        og = gpd.read_parquet(op).to_crs(4326)
        outlets = [{"p": [round(g.x, 6), round(g.y, 6), float(z_mesh(g.x, g.y))], "o": int(o),
                    "a": round(float(fa) / 1e6, 2)} for g, o, fa in zip(og.geometry, og.strahler_order, og.flow_acc_m2)]
    streams = None
    if a.streams_dir:                                           # the 5 m network of a part of the area, on top
        sd = Path(a.streams_dir)
        sfp = gpd.read_parquet(sd / "flow_paths.parquet")
        assert sfp.crs.to_epsg() == 28992
        sp, sdmax = encode_paths(sfp)
        scells = {}                                             # the cells each reach crosses, for click-to-follow
        for row in sfp.itertuples():
            xy = np.asarray(row.geometry.segmentize(20.0).coords)
            lon, lat = to4326.transform(xy[:, 0], xy[:, 1])
            seq = []
            for la, lo in zip(lat, lon):
                c = h3.latlng_to_cell(la, lo, 9)
                if not seq or seq[-1] != c:
                    seq.append(c)
            scells[int(row.segment_id)] = [hidx[c] for c in seq if c in hidx]
        for q in sp:
            q["h"] = scells.get(q["id"], [])
        sog = gpd.read_parquet(sd / "outlets.parquet").to_crs(4326)
        b = sfp.to_crs(4326).total_bounds
        streams = {"paths": sp, "dmax": sdmax, "name": a.streams_name, "whole": a.streams_whole, "run": a.streams_run_id or "local run, not published",
                   "outletsRun": a.streams_outlets_run_id or None, "km": round(float(sfp.length_m.sum()) / 1000),
                   "bounds": [round(float(v), 5) for v in b],
                   "outlets": [{"p": [round(g.x, 6), round(g.y, 6), float(z_mesh(g.x, g.y))], "o": int(o),
                                "a": round(float(fa) / 1e6, 2)}
                               for g, o, fa in zip(sog.geometry, sog.strahler_order, sog.flow_acc_m2)]}
    flow_src = json.loads((run / "product_flow_paths.json").read_text()).get("source_id") or {}
    sources = {"flow_paths": a.flow_run_id or "local run, not published", "dtm": flow_src.get("dtm") or "AHN DTM 5 m",
               "waterways": flow_src.get("waterways"), "waterbodies": flow_src.get("waterbodies"),
               "m4": a.livability_run_id or None, "master_table": source_run(a.master_table),
               "services": source_run(a.services), "green_public": source_run(a.green)}
    if a.aerial:
        aj = sorted(Path(a.aerial).parent.glob("_source*.json"))
        lay = json.loads(aj[0].read_text()).get("layer") if aj else None
        sources["aerial"] = f"PDOK Luchtfoto {lay or ''} (Beeldmateriaal Nederland, CC BY 4.0)"

    chunks = None
    if a.chunks:
        chunks = json.loads(Path(a.chunks).read_text())
        chunks["dir"] = Path(a.chunks).resolve().parent.relative_to(Path(a.out).resolve().parent).as_posix()
        for k in ("buildings", "waterways"):
            if chunks.get(k, {}).get("run_id"):
                sources[k] = chunks[k]["run_id"]
    qa = json.loads((run / "qa_report.json").read_text())
    tq, fq = qa["terrain"], qa["flow_paths"]
    data = {
        "bounds": [west, south, east, north], "zmin": zlo, "zmax": zhi, "tex": jpg_b64(tex), "texA": tex_a, "tiles": tiles,
        # grid: int16 centimetres, little endian
        "texRows": dh, "grid": base64.b64encode(np.round(grid * 100).astype("<i2").tobytes()).decode(), "gw": gw, "gh": gh,
        "gbounds": [west, g_s, g_e, north], "paths": paths, "dmax": dmax, "hexes": hexes,
        "links": hex_links, "hmax": hmax, "outline": outline, "palette": PALETTE, "title": a.title,
        "m4": None if m4 is None else {"colors": m4["risk_class_colors"], "thresholds": m4["thresholds"],
                                       "model": m4.get("model_version"), "run": a.livability_run_id},
        "bld": bld, "ztop": ztop, "chunks": chunks,
        # what the lines are: the 5 m stream network (default), or cell-to-cell drainage built by aoi_run.py
        "flow": {k: json.loads((run / "product_flow_paths.json").read_text()).get(k) for k in ("flow_kind", "flow_note", "terrain_note")},
        "ind": ind, "services": services, "outlets": outlets, "sources": sources, "streams": streams, "noAnalytics": a.no_analytics,
        "m4domains": None if m4 is None else m4["domains"],
        "qa": {"cells": tq["rows"], "area_km2": round(sum(h3.cell_area(x["id"], "km^2") for x in hexes), 1), "segments": fq["segments"], "outlets": fq["outlets"],
               "km": fq["total_length_km"], "thr": fq["params"]["threshold_km2"],
               "maxOrder": fq["max_strahler"], "sinks": tq["downstream_sink_pct"],
               "runs": json.loads((run / "product_flow_paths.json").read_text())["source_id"]},
    }
    tpl = (Path(__file__).parent / "preview_template.html").read_text(encoding="utf-8")
    html = (tpl.replace("/*__DECK__*/", Path(a.deck).read_text(encoding="utf-8"))
               .replace("/*__DATA__*/null", json.dumps(data, separators=(",", ":"))))
    Path(a.out).write_text(html, encoding="utf-8")
    print(f"written {a.out} {len(html) / 1e6:.2f} MB  paths {len(paths)}  hexes {len(hexes)}  "
          f"hex links {len(hex_links)}  z {zlo:.1f}..{zhi:.1f}  mesh {gw}x{gh}")


if __name__ == "__main__":
    main()
