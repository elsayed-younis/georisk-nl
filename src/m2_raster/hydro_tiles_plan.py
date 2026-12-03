"""Hydrology tile plan (prod design rev 2.4, section 13). Geometry only: no network, no rasters, no GEE.

For every H3 res 5 tile in config/randstad_tiles.yaml (M3, rule: res 5 parents of all res 9 cells
overlapping the AOI) it computes
  core    : bounding box of the hexagon in EPSG:28992, snapped outward to 30 m
  window  : core + 9 km buffer (seam test: 9 km identical), clipped to the prod bbox, snapped to 30 m
  pixels  : 5 m pixels of core and window
  est_gib : committed RAM estimate = window pixels x 143 B/px (float32, measured on the Golden Tile on
            Windows: 2.99 GiB for 22.4 M px). An EXTRAPOLATION: it must be re-measured on Linux in the dry-run.
The fallback trigger of design 13.2 is a peak near 14 GiB (of 16 GiB on B4s_v2).

Writes data/m2/work/hydro_tiles_plan.json. Run from the repo root:
  .venv\\Scripts\\python.exe src\\m2_raster\\hydro_tiles_plan.py
"""
import json
import statistics
import sys
from pathlib import Path

import h3
import yaml
from pyproj import Transformer
from shapely.geometry import Polygon

sys.path.insert(0, str(Path(__file__).parent))

from config import CRS, ROOT, WORK, _snap_out, prod_bbox

RES5 = 5
BUFFER_M = 9000
PIXEL_M = 5
BYTES_PER_PX_F32 = 143          # measured on the Golden Tile (Windows), committed memory
TRIGGER_GIB = 14.0
GIB = 1024 ** 3


def hex_polygon_rd(cell, to_rd):
    ring = [to_rd(lng, lat) for lat, lng in h3.cell_to_boundary(cell)]   # h3 v4: (lat, lng)
    return Polygon(ring)


def clip(b, outer):
    return (max(b[0], outer[0]), max(b[1], outer[1]), min(b[2], outer[2]), min(b[3], outer[3]))


def px(b):
    return round((b[2] - b[0]) / PIXEL_M) * round((b[3] - b[1]) / PIXEL_M)


def main():
    with open(ROOT / "config" / "randstad_tiles.yaml", encoding="utf-8") as f:
        y = yaml.safe_load(f)
    cells = list(y["tiles_res5"])
    if len(cells) != y["count"] or len(set(cells)) != len(cells):
        sys.exit(f"STOP: yaml count={y['count']} but {len(cells)} tiles ({len(set(cells))} unique)")
    bad = [c for c in cells if not h3.is_valid_cell(c) or h3.get_resolution(c) != RES5]
    if bad:
        sys.exit(f"STOP: not valid res 5 cells: {bad[:5]}")

    to_rd = Transformer.from_crs("EPSG:4326", CRS, always_xy=True).transform
    pb = prod_bbox()
    rows = []
    for c in cells:
        poly = hex_polygon_rd(c, to_rd)
        core = _snap_out(poly.bounds)
        window = _snap_out(clip((core[0] - BUFFER_M, core[1] - BUFFER_M,
                                 core[2] + BUFFER_M, core[3] + BUFFER_M), pb))
        rows.append({
            "h3_id": c,
            "hex_area_km2": round(poly.area / 1e6, 1),
            "core_bbox": core,
            "window_bbox": window,
            "core_px_m": round(px(core) / 1e6, 1),
            "window_px_m": round(px(window) / 1e6, 1),
            "est_gib": round(px(window) * BYTES_PER_PX_F32 / GIB, 1),
            "window_touches_prod_bbox_edge": window != _snap_out((core[0] - BUFFER_M, core[1] - BUFFER_M,
                                                                  core[2] + BUFFER_M, core[3] + BUFFER_M)),
        })

    gib = [r["est_gib"] for r in rows]
    wpx = [r["window_px_m"] for r in rows]
    summary = {
        "tiles": len(rows),
        "prod_bbox": pb,
        "buffer_m": BUFFER_M,
        "sum_hex_area_km2": round(sum(r["hex_area_km2"] for r in rows), 0),
        "sum_window_px_m": round(sum(wpx), 0),
        "window_px_m_min_median_max": [min(wpx), statistics.median(wpx), max(wpx)],
        "est_gib_min_median_max": [min(gib), statistics.median(gib), max(gib)],
        "tiles_over_trigger": sum(g >= TRIGGER_GIB for g in gib),
        "trigger_gib": TRIGGER_GIB,
        "bytes_per_px": BYTES_PER_PX_F32,
        "note": "est_gib is an extrapolation from a Windows measurement; re-measure on Linux in the dry-run",
    }
    out = WORK / "hydro_tiles_plan.json"
    out.write_text(json.dumps({"summary": summary, "tiles": rows}, indent=1), encoding="utf-8")

    print(json.dumps(summary, indent=1))
    print("\nlargest 5 windows:")
    for r in sorted(rows, key=lambda r: -r["window_px_m"])[:5]:
        print(f"  {r['h3_id']}  window {r['window_px_m']:>6} M px  ~{r['est_gib']} GiB  hex {r['hex_area_km2']} km2")
    print("\nsmallest 3 windows:")
    for r in sorted(rows, key=lambda r: r["window_px_m"])[:3]:
        print(f"  {r['h3_id']}  window {r['window_px_m']:>6} M px  ~{r['est_gib']} GiB  hex {r['hex_area_km2']} km2")
    print("\nsaved:", out)


if __name__ == "__main__":
    main()
