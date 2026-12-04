import json
import math
import os
from pathlib import Path
from typing import Any, Optional

import yaml
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from sqlalchemy import create_engine, text

load_dotenv()

ROOT = Path(__file__).resolve().parents[2]
RELEASE_PATH = ROOT / "release.json"
THRESHOLDS_PATH = ROOT / "config" / "thresholds.yaml"
MODEL_CARD_PATH = ROOT / "docs" / "MODEL_CARD.md"
TILES_DIR = ROOT / "outputs" / "tiles"

PG_HOST = os.getenv("POSTGRES_HOST", "postgis")
PG_PORT = os.getenv("POSTGRES_PORT", "5432")
PG_DB = os.getenv("POSTGRES_DB", "georisk")
API_USER = os.getenv("API_READER_USER", "api_reader")
API_PASS = os.getenv("API_READER_PASSWORD", "api_reader_dev_pw")

DB_URL = f"postgresql+psycopg2://{API_USER}:{API_PASS}@{PG_HOST}:{PG_PORT}/{PG_DB}"
engine = create_engine(DB_URL, pool_pre_ping=True)

RELEASE_META = json.loads(RELEASE_PATH.read_text(encoding="utf-8"))
THRESHOLDS_CFG = yaml.safe_load(THRESHOLDS_PATH.read_text(encoding="utf-8"))

SCORED_INDICATORS = {
    "lst_mean_c": "heat",
    "imperv_frac": "heat",
    "canopy_fraction": "heat",
    "bluespot_max_m": "flood",
    "bluespot_mean_m": "flood",
    "flow_acc_p90": "flood",
    "no2_ugm3": "air",
    "pm25_ugm3": "air",
    "svc_hospital_m": "access",
    "pop_share_within_15min": "access",
    "ndvi_mean": "green",
    "green_m2_per_capita": "green",
}

CONTEXT_INDICATORS = [
    "rain_annual_mm",
    "built_ratio",
    "ndsm_p90",
    "mean_height_m",
    "building_volume_m3",
    "pop_total",
    "n_buildings",
]

app = FastAPI(title="GeoRisk-NL M5 API", version="1.0.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET", "HEAD", "OPTIONS"],
    allow_headers=["*"],
)


def _clean_num(val: Any) -> Optional[float]:
    if val is None:
        return None
    if isinstance(val, float) and math.isnan(val):
        return None
    return float(val)


def _domain_mean(vals: list[Optional[float]]) -> Optional[float]:
    valid = [v for v in vals if v is not None]
    return sum(valid) / len(valid) if valid else None


@app.get("/health")
def health():
    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))
    return {"status": "ok"}


@app.get("/meta")
def get_meta():
    return {
        "stage": RELEASE_META.get("stage"),
        "name": RELEASE_META.get("name"),
        "approved_by": RELEASE_META.get("approved_by"),
        "approved_on": RELEASE_META.get("approved_on"),
        "model_version": RELEASE_META["products"]["final_livability_table"]["model_version"],
        "supersedes_run_id": RELEASE_META["products"]["final_livability_table"].get("supersedes_run_id"),
        "runs": {
            k: {
                "run_id": v["run_id"],
                "container": v["container"],
                "prefix": v["prefix"],
                "file": v["file"],
            }
            for k, v in RELEASE_META["products"].items()
        },
        "thresholds": THRESHOLDS_CFG,
        "indicators": {
            "scored": [{"name": k, "domain": v} for k, v in SCORED_INDICATORS.items()],
            "context_only": [{"name": k, "domain": "context"} for k in CONTEXT_INDICATORS],
        },
        "model_card": {
            "path": "docs/MODEL_CARD.md",
            "exists": MODEL_CARD_PATH.exists(),
        },
    }


@app.get("/cells")
def list_cells(
    risk_class: Optional[str] = None,
    min_livability: Optional[float] = None,
    max_livability: Optional[float] = None,
    min_flood: Optional[float] = None,
    bbox: Optional[str] = Query(None, description="min_lon,min_lat,max_lon,max_lat (EPSG:4326)"),
    limit: int = Query(100, ge=1, le=5000),
    offset: int = Query(0, ge=0),
):
    where = ["1=1"]
    params: dict[str, Any] = {"limit": limit, "offset": offset}

    if risk_class is not None:
        where.append("s.risk_class = :risk_class")
        params["risk_class"] = risk_class
    if min_livability is not None:
        where.append("s.livability_score >= :min_livability")
        params["min_livability"] = min_livability
    if max_livability is not None:
        where.append("s.livability_score <= :max_livability")
        params["max_livability"] = max_livability
    if min_flood is not None:
        where.append("s.flood_domain_score >= :min_flood")
        params["min_flood"] = min_flood
    if bbox is not None:
        try:
            minx, miny, maxx, maxy = [float(x) for x in bbox.split(",")]
        except ValueError:
            raise HTTPException(status_code=400, detail="bbox must be min_lon,min_lat,max_lon,max_lat")
        where.append("ST_Intersects(c.geom_4326, ST_MakeEnvelope(:minx, :miny, :maxx, :maxy, 4326))")
        params.update({"minx": minx, "miny": miny, "maxx": maxx, "maxy": maxy})

    sql = f"""
        SELECT
            s.h3_id,
            s.livability_score,
            s.risk_class,
            s.flood_domain_score,
            s.lst_mean_c_score,
            s.imperv_frac_score,
            s.canopy_fraction_score,
            s.no2_ugm3_score,
            s.pm25_ugm3_score,
            s.svc_hospital_m_score,
            s.pop_share_within_15min_score,
            s.ndvi_mean_score,
            s.green_m2_per_capita_score,
            s.n_buildings_value,
            s.lst_mean_c_value,
            s.ndvi_mean_value,
            s.bluespot_max_m_value,
            s.mean_height_m_value,
            s.model_version
        FROM scores s
        JOIN cells c ON c.h3_id = s.h3_id
        WHERE {' AND '.join(where)}
        ORDER BY s.h3_id
        LIMIT :limit OFFSET :offset
    """
    with engine.connect() as conn:
        rows = conn.execute(text(sql), params).mappings().all()

    items = []
    for r in rows:
        items.append({
            "h3_id": r["h3_id"],
            "livability_score": _clean_num(r["livability_score"]),
            "risk_class": r["risk_class"],
            "domain_scores": {
                "flood": _clean_num(r["flood_domain_score"]),
                "heat": _domain_mean([_clean_num(r["lst_mean_c_score"]), _clean_num(r["imperv_frac_score"]), _clean_num(r["canopy_fraction_score"])]),
                "air": _domain_mean([_clean_num(r["no2_ugm3_score"]), _clean_num(r["pm25_ugm3_score"])]),
                "access": _domain_mean([_clean_num(r["svc_hospital_m_score"]), _clean_num(r["pop_share_within_15min_score"])]),
                "green": _domain_mean([_clean_num(r["ndvi_mean_score"]), _clean_num(r["green_m2_per_capita_score"])]),
            },
            "n_buildings": _clean_num(r["n_buildings_value"]),
            "raster_values": {
                "lst_mean_c": _clean_num(r["lst_mean_c_value"]),
                "ndvi_mean": _clean_num(r["ndvi_mean_value"]),
                "bluespot_max_m": _clean_num(r["bluespot_max_m_value"]),
                "mean_height_m": _clean_num(r["mean_height_m_value"]),
            },
            "model_version": r["model_version"],
        })
    return {"count": len(items), "limit": limit, "offset": offset, "items": items}


@app.get("/cells/{h3_id}")
def get_cell(h3_id: str):
    with engine.connect() as conn:
        r = conn.execute(
            text("SELECT * FROM scores WHERE h3_id = :h3_id"),
            {"h3_id": h3_id},
        ).mappings().first()

    if not r:
        raise HTTPException(status_code=404, detail=f"Cell {h3_id} not found")

    indicators = []
    for ind, dom in SCORED_INDICATORS.items():
        indicators.append({
            "name": ind,
            "domain": dom,
            "is_scored": True,
            "value": _clean_num(r[f"{ind}_value"]),
            "score": _clean_num(r[f"{ind}_score"]),
            "completeness": _clean_num(r[f"{ind}_completeness"]),
        })
    for ind in CONTEXT_INDICATORS:
        indicators.append({
            "name": ind,
            "domain": "context",
            "is_scored": False,
            "value": _clean_num(r[f"{ind}_value"]),
            "score": None,
            "completeness": _clean_num(r[f"{ind}_completeness"]),
        })

    return {
        "h3_id": r["h3_id"],
        "livability_score": _clean_num(r["livability_score"]),
        "risk_class": r["risk_class"],
        "domain_scores": {
            "flood": _clean_num(r["flood_domain_score"]),
            "heat": _domain_mean([_clean_num(r["lst_mean_c_score"]), _clean_num(r["imperv_frac_score"]), _clean_num(r["canopy_fraction_score"])]),
            "air": _domain_mean([_clean_num(r["no2_ugm3_score"]), _clean_num(r["pm25_ugm3_score"])]),
            "access": _domain_mean([_clean_num(r["svc_hospital_m_score"]), _clean_num(r["pop_share_within_15min_score"])]),
            "green": _domain_mean([_clean_num(r["ndvi_mean_score"]), _clean_num(r["green_m2_per_capita_score"])]),
        },
        "indicators": indicators,
        "model_version": r["model_version"],
        "run_id": r["run_id"],
    }


@app.api_route("/tiles/{filename}", methods=["GET", "HEAD"])
def serve_pmtiles(filename: str, request: Request):
    if not filename.endswith(".pmtiles") or "/" in filename or "\\" in filename:
        raise HTTPException(status_code=400, detail="Invalid tile filename")
    path = TILES_DIR / filename
    if not path.exists():
        raise HTTPException(status_code=404, detail=f"{filename} not found")

    file_size = path.stat().st_size
    headers = {"Accept-Ranges": "bytes", "Content-Type": "application/octet-stream"}

    if request.method == "HEAD":
        headers["Content-Length"] = str(file_size)
        return Response(status_code=200, headers=headers)

    range_header = request.headers.get("range")
    if range_header and range_header.startswith("bytes="):
        start_str, _, end_str = range_header[6:].partition("-")
        start = int(start_str) if start_str else 0
        end = int(end_str) if end_str else file_size - 1
        end = min(end, file_size - 1)
        if start > end or start >= file_size:
            raise HTTPException(status_code=416, detail="Range Not Satisfiable")
        length = end - start + 1

        def iter_range():
            with open(path, "rb") as f:
                f.seek(start)
                remaining = length
                while remaining > 0:
                    chunk = f.read(min(65536, remaining))
                    if not chunk:
                        break
                    remaining -= len(chunk)
                    yield chunk

        headers["Content-Range"] = f"bytes {start}-{end}/{file_size}"
        headers["Content-Length"] = str(length)
        return StreamingResponse(iter_range(), status_code=206, headers=headers)

    def iter_full():
        with open(path, "rb") as f:
            while chunk := f.read(65536):
                yield chunk

    headers["Content-Length"] = str(file_size)
    return StreamingResponse(iter_full(), status_code=200, headers=headers)