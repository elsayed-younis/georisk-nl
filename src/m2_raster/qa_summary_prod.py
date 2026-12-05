"""Generate a unified QA summary (qa_summary.json) across all M2 prod deliverables.

Read-only on raster products: inspects qa_report.json and sidecar JSONs under
data/m2/work/prod_products/ and data/m2/work/hydro_tiles/_masked/.
"""
import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from config import WORK  # noqa: E402

PROD_LOCATIONS = {
    "dtm": WORK / "prod_products" / "dtm",
    "terrain_rgb": WORK / "prod_products" / "terrain_rgb",
    "flow_acc": WORK / "hydro_tiles" / "_masked" / "flow_acc",
    "bluespot_depth": WORK / "hydro_tiles" / "_masked" / "bluespot_depth",
    "air_no2": WORK / "prod_products" / "air_no2",
    "air_pm25": WORK / "prod_products" / "air_pm25",
    "rain_annual_mm": WORK / "prod_products" / "rain_annual_mm",
    "ndvi": WORK / "prod_products" / "ndvi",
    "lst_c": WORK / "prod_products" / "lst_c",
    "imperviousness": WORK / "prod_products" / "imperviousness",
    "ndsm": WORK / "prod_products" / "ndsm",
    "canopy_fraction": WORK / "prod_products" / "canopy_fraction",
    "water_mask": WORK / "prod_products" / "water_mask",
    "rain_max_daily_mm": WORK / "prod_products" / "rain_max_daily_mm",
}


def build_summary(locations=None):
    locs = locations or PROD_LOCATIONS
    items = {}
    ready, pending = [], []
    for name, folder in locs.items():
        folder = Path(folder)
        qa_path = folder / "qa_report.json"
        if name == "terrain_rgb":
            data_ok = (folder / "terrain_rgb.pmtiles").exists()
            sidecar_ok = True
        else:
            data_ok = (folder / f"{name}.tif").exists()
            sidecar_ok = (folder / f"{name}.json").exists()
        if data_ok and qa_path.exists() and sidecar_ok:
            qa = json.loads(qa_path.read_text(encoding="utf-8"))
            checks = qa.get("checks", {})
            cov = qa.get("coverage", {})
            items[name] = {
                "status": "READY",
                "dir": str(folder),
                "cog_valid": checks.get("cog_valid"),
                "sidecar_present": checks.get("sidecar_present", sidecar_ok),
                "valid_pct_of_aoi": cov.get("valid_pct_of_aoi"),
                "min": checks.get("min"),
                "max": checks.get("max"),
                "notes": qa.get("notes", []),
            }
            if name == "terrain_rgb":
                items[name].update({
                    "tiles": qa.get("tiles"),
                    "size_mb": qa.get("size_mb"),
                    "readback_max_error_m": qa.get("readback_max_error_m"),
                })
            ready.append(name)
        else:
            items[name] = {
                "status": "PENDING",
                "dir": str(folder),
                "data_exists": data_ok,
                "sidecar_exists": sidecar_ok,
                "qa_exists": qa_path.exists(),
            }
            pending.append(name)
    return {
        "generated_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "ready_count": len(ready),
        "pending_count": len(pending),
        "ready": ready,
        "pending": pending,
        "products": items,
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out", default=str(WORK / "prod_products" / "qa_summary.json"))
    a = ap.parse_args()
    summary = build_summary()
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"READY ({summary['ready_count']}): {', '.join(summary['ready'])}")
    print(f"PENDING ({summary['pending_count']}): {', '.join(summary['pending'])}")
    print("wrote ->", out)


if __name__ == "__main__":
    main()
