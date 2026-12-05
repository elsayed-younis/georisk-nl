"""Read-only visual review sheet for the 10 deepest bluespot sites (DTM relief | relief + depth).

Default output: data/m2/work/hydro_tiles/_masked/bluespot_depth/review_sites.png
Blue = depth up to 5 m, red = deeper than 5 m, magenta = no DTM.
"""
import argparse
import json
import sys
from pathlib import Path

import numpy as np
import rasterio
from rasterio.windows import Window

sys.path.insert(0, str(Path(__file__).resolve().parent))
from config import WORK  # noqa: E402

DEFAULT_DTM = WORK / "dtm_prod" / "dtm_5m.tif"
DEFAULT_OUT = WORK / "hydro_tiles" / "_masked" / "bluespot_depth"
HALF, ZOOM, GAP = 60, 3, 12


def relief(z, ok):
    rgb = np.zeros(z.shape + (3,), "float32")
    if ok.any():
        lo, hi = np.percentile(z[ok], (2, 98))
        filled = np.where(ok, z, np.median(z[ok]))
        dy, dx = np.gradient(filled, 5.0)
        shade = np.clip(0.75 + (dx + dy) * 0.9, 0.35, 1.2)
        base = 70 + 160 * np.clip((filled - lo) / max(hi - lo, 0.5), 0, 1)
        rgb[:] = np.clip(base * shade, 0, 255)[..., None]
    rgb[~ok] = (255, 0, 255)
    return rgb


def build_sheet(dtm_path=DEFAULT_DTM, out_dir=DEFAULT_OUT, half=HALF, zoom=ZOOM, gap=GAP):
    out_dir = Path(out_dir)
    sites = json.loads((out_dir / "qa_report.json").read_text(encoding="utf-8"))
    sites = sites["depth_review"]["deepest_per_1km_cell"]
    side = half * 2 * zoom
    cell_w, cell_h = side * 2 + gap // 2, side
    rows = max(1, (len(sites) + 1) // 2)
    sheet = np.full((rows * (cell_h + gap), 2 * (cell_w + gap * 2), 3), 255, "uint8")

    with rasterio.open(dtm_path) as dtm, rasterio.open(out_dir / "bluespot_depth.tif") as dep:
        for i, s in enumerate(sites):
            row, col = dtm.index(s["x"], s["y"])
            win = Window(col - half, row - half, half * 2, half * 2)
            z = dtm.read(1, window=win, boundless=True, fill_value=dtm.nodata).astype("float32")
            d = dep.read(1, window=win, boundless=True, fill_value=dep.nodata).astype("float32")
            ok = np.isfinite(z) & (z != dtm.nodata)
            left = relief(z, ok)
            right = left.copy()
            wet = (d != dep.nodata) & (d > 0)
            t = np.clip(d / 5.0, 0, 1)[..., None]
            blue = (1 - t) * np.array((150, 210, 255)) + t * np.array((0, 30, 160))
            right[wet] = blue[wet]
            right[wet & (d > 5)] = (220, 30, 30)
            y0 = (i // 2) * (cell_h + gap)
            x0 = (i % 2) * (cell_w + gap * 2)
            for k, img in enumerate((left, right)):
                big = np.repeat(np.repeat(img.astype("uint8"), zoom, 0), zoom, 1)
                x = x0 + k * (side + gap // 2)
                sheet[y0:y0 + side, x:x + side] = big

    path = out_dir / "review_sites.png"
    with rasterio.open(path, "w", driver="PNG", width=sheet.shape[1], height=sheet.shape[0],
                       count=3, dtype="uint8") as dst:
        dst.write(np.moveaxis(sheet, 2, 0))
    return path


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dtm", default=str(DEFAULT_DTM))
    ap.add_argument("--out-dir", default=str(DEFAULT_OUT))
    a = ap.parse_args()
    print("wrote", build_sheet(a.dtm, a.out_dir).resolve())


if __name__ == "__main__":
    main()
