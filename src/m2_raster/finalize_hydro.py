"""Finalize hydrology products: raw GeoTIFFs in work/ -> COG + sidecar in silver/.

Inputs (written by hydro_bluespot.py):
    data/m2/work/flow_acc_raw.tif
    data/m2/work/bluespot_depth_raw.tif
NOTE: the raw files reflect whichever filter the LAST hydro_bluespot.py run used.
Set BLUESPOT_MAX_AREA_HA below to the same value you used (so the sidecar is truthful).

Run from C:\\Users\\compumarts\\georisk-nl:
    .venv\\Scripts\\python.exe src\\m2_raster\\finalize_hydro.py
"""
import json

import numpy as np
import rasterio

from config import NODATA, SILVER, WORK
from raster_utils import check_raster, write_cog, write_sidecar

BLUESPOT_MAX_AREA_HA = 1.0   # last run: --max-area-ha 1

NDSM_JSON = SILVER / "ndsm" / "ndsm.json"


def _period():
    if NDSM_JSON.exists():
        return json.loads(NDSM_JSON.read_text(encoding="utf-8")).get(
            "acquisition_period", "AHN (see ndsm.json)")
    return "AHN (see ndsm.json)"


COMMON_STEPS = [
    "input: dtm_5m (AHN DTM from PDOK WCS, 0.5 m aggregated to 5 m by the server, gaps <= 8 px filled)",
    "pysheds: fill_pits -> fill_depressions -> resolve_flats -> flowdir (D8)",
]

PRODUCTS = {
    "flow_acc": dict(
        raw=WORK / "flow_acc_raw.tif", vmin=0.0, vmax=None,
        steps=COMMON_STEPS + [
            "accumulation (cell count) x 25 m2 = contributing area in m2",
            "NoData where the DTM is NoData",
            "computed on the DTM AFTER fill_depressions; NOT filtered by area/depth",
        ],
        note=("Computed on the native 5 m DTM grid. Flow paths inside polders follow "
              "the depression-filled DTM, so they are indicative only."),
    ),
    "bluespot_depth": dict(
        raw=WORK / "bluespot_depth_raw.tif", vmin=0.0, vmax=None,
        steps=COMMON_STEPS + [
            "depth = filled DTM - original DTM; depth < 0.02 m set to 0",
            f"components larger than {BLUESPOT_MAX_AREA_HA} ha set to 0 (macro-depressions / polders; analyst threshold pending M0 approval)",
            "no depth cap applied",
            "NoData where the DTM is NoData",
        ],
        note=("Native 5 m grid. Large depressions (polders) are removed by an area "
              "threshold, so this shows local micro-depressions only."),
    ),
}


def main():
    for name, p in PRODUCTS.items():
        if not p["raw"].exists():
            raise SystemExit(f"missing {p['raw']} (run hydro_bluespot.py first)")
        out = SILVER / name / f"{name}.tif"
        write_cog(p["raw"], out)
        stats = check_raster(out, vmin=p["vmin"], vmax=p["vmax"])
        write_sidecar(
            out,
            source_resolution_m=5,
            output_resolution_m=5,
            resampling_method="none (computed on native 5 m grid)",
            acquisition_period=_period(),
            processing_steps=p["steps"],
            effective_resolution_note=p["note"],
        )
        with rasterio.open(out) as ds:
            a = ds.read(1)
        v = a[a != NODATA]
        print(f"\n{name}: {stats}")
        print(f"   valid {100 * v.size / a.size:.1f}%  min/median/max: "
              f"{v.min():.3f} / {np.median(v):.3f} / {v.max():.3f}")
        print(f"   saved: {out}")


if __name__ == "__main__":
    main()
