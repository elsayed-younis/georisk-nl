"""Download the Gemeente Utrecht boundary from PDOK (WFS) and save it as EPSG:28992 GeoJSON.

PDOK ignores cql_filter on this endpoint (returns all ~342 municipalities),
so we filter locally on the `naam` column.

Run from the repo root:
    .venv\\Scripts\\python.exe src\\m1_vector\\fetch_aoi.py
"""
from io import BytesIO

import geopandas as gpd
import requests

from config import AOI_PATH, DATA_DIR, MUNICIPALITY, TARGET_CRS

WFS = "https://service.pdok.nl/kadaster/bestuurlijkegebieden/wfs/v1_0"
params = {
    "service": "WFS",
    "version": "2.0.0",
    "request": "GetFeature",
    "typeName": "bestuurlijkegebieden:Gemeentegebied",
    "outputFormat": "application/json",
    "srsName": TARGET_CRS,
}

DATA_DIR.mkdir(parents=True, exist_ok=True)

r = requests.get(WFS, params=params, timeout=120)
r.raise_for_status()
gdf = gpd.read_file(BytesIO(r.content))

gdf = gdf[gdf["naam"] == MUNICIPALITY]
assert len(gdf) == 1, f"Expected 1 feature for {MUNICIPALITY}, got {len(gdf)}"

gdf = gdf.set_crs(TARGET_CRS, allow_override=True) if gdf.crs is None else gdf.to_crs(TARGET_CRS)
gdf = gdf[["naam", "geometry"]]
gdf.to_file(AOI_PATH, driver="GeoJSON")
print(f"Saved {AOI_PATH} | CRS={gdf.crs} | bounds={gdf.total_bounds}")