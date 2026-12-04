import json
from pathlib import Path

from fastapi.testclient import TestClient

from m5_api.main import app

client = TestClient(app)
ROOT = Path(__file__).resolve().parents[1]


def test_health():
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_meta_provenance_and_thresholds():
    release = json.loads((ROOT / "release.json").read_text(encoding="utf-8"))
    r = client.get("/meta")
    assert r.status_code == 200
    data = r.json()
    assert data["model_version"] == "cad694784ec4468b"
    assert data["supersedes_run_id"] == "20261203T012534243Z-08ba"
    for key, info in release["products"].items():
        assert data["runs"][key]["run_id"] == info["run_id"]
    assert data["thresholds"]["colors"]["low"] == "#fef0d9"
    assert data["thresholds"]["colors"]["unknown"] == "#bdbdbd"
    assert len(data["indicators"]["scored"]) == 12
    assert len(data["indicators"]["context_only"]) == 7


def test_cells_list_and_detail():
    r = client.get("/cells?limit=5")
    assert r.status_code == 200
    items = r.json()["items"]
    assert len(items) == 5

    h3_id = items[0]["h3_id"]
    detail = client.get(f"/cells/{h3_id}")
    assert detail.status_code == 200
    body = detail.json()
    assert body["h3_id"] == h3_id
    assert len(body["indicators"]) == 19
    assert sum(1 for i in body["indicators"] if i["is_scored"]) == 12
    assert sum(1 for i in body["indicators"] if not i["is_scored"]) == 7

    missing = client.get("/cells/nonexistent_cell")
    assert missing.status_code == 404


def test_pmtiles_range_request():
    head = client.head("/tiles/cells.pmtiles")
    assert head.status_code == 200
    assert head.headers.get("accept-ranges") == "bytes"

    part = client.get("/tiles/cells.pmtiles", headers={"Range": "bytes=0-126"})
    assert part.status_code == 206
    assert len(part.content) == 127