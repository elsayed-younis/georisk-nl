"""Print a one-line summary for every downloaded AHN DTM tile (diagnostic).

Run from the repo root:
    .venv\\Scripts\\python.exe src\\m2_raster\\check_ahn.py
"""
import numpy as np
import rasterio

from config import DATA_DIR

files = sorted((DATA_DIR / "bronze" / "ahn_dtm_5m").glob("*.tif"))
print("files:", len(files))
for f in files:
    with rasterio.open(f) as src:
        a = src.read(1, masked=True)
        print(
            f.name,
            "| CRS:", src.crs,
            "| size:", src.width, "x", src.height,
            "| res:", src.res,
            "| dtype:", src.dtypes[0],
            "| nodata:", src.nodata,
            "| bounds:", tuple(round(b, 1) for b in src.bounds),
            "| min/max:", round(float(a.min()), 2), round(float(a.max()), 2),
            "| masked%:", round(float(np.ma.getmaskarray(a).mean() * 100), 2),
        )
