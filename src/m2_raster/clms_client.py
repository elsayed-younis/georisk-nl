"""CLMS API client for Imperviousness Density 2024 (M2).

STATUS: UNTESTED as a whole. The individual calls (auth, @datarequest_post,
@datarequest_status_get, download with a custom User-Agent) were each tested
in small probe scripts on 22 Nov 2026; this combined client was not.

What the probes showed (do not change without re-testing):
  * BoundingBox order accepted by the server: [lon_min, lat_max, lon_max, lat_min]
    (the docs text "N,E,S,W" was Rejected).
  * The API returns WHOLE 100 km tiles (10000 x 10000 px, uint8, EPSG:3035),
    not a crop of the bbox. The bbox only selects which tiles.
  * The download host rejects the default python-requests User-Agent (403).
    A custom User-Agent works. The Bearer token is NOT sent to the download host.

Secrets: the service key file path comes from CLMS_SERVICE_KEY_FILE in .env.
Nothing secret is printed or written to the request log.

Run from C:\\Users\\compumarts\\georisk-nl:
    .venv\\Scripts\\python.exe src\\m2_raster\\clms_client.py
Add --force to submit a new request even if one is already finished.
"""
import argparse
import hashlib
import json
import os
import sys
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import jwt
import rasterio
import requests
from pyproj import Transformer

# config.py loads .env and creates the data folders (same as the other M2 scripts)
from config import BRONZE, golden_tile

BASE = "https://land.copernicus.eu"
DATASET_UID = "0b1406290f6948c6b8cfac829119610b"            # Imperviousness Density 2024
DOWNLOAD_INFO_ID_10M = "42cc194d-fa7e-4dca-8adc-ca5448c9a111"  # 10 m, Geotiff
OUTPUT_GCS = "EPSG:3035"                                    # native, no server resampling
USER_AGENT = "georisk-nl-m2/1.0 (research; github.com/elsayed-younis/georisk-nl)"
DEFAULT_KEY = Path(r"C:\Users\compumarts\.georisk\clms_service_key.json")

POLL_S = 30
TIMEOUT_S = 60 * 60
MIN_GAP_S = 2.0            # polite gap between API calls
MAX_RETRIES = 6
FAILED = {"Rejected", "Cancelled", "Canceled", "Finished_error", "Error", "Failed"}


def now_utc():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Auth:
    """Signs a JWT with the service key and exchanges it for a 1-hour access token."""

    def __init__(self):
        p = os.getenv("CLMS_SERVICE_KEY_FILE")
        if not p:
            print("WARNING: CLMS_SERVICE_KEY_FILE not set in .env, using", DEFAULT_KEY)
            p = str(DEFAULT_KEY)
        self.path = Path(p)
        self._tok = None
        self._t = 0.0

    def token(self, force=False):
        if force or not self._tok or time.time() - self._t > 3000:
            with open(self.path, encoding="utf-8-sig") as f:
                key = json.load(f)
            now = int(time.time())
            grant = jwt.encode(
                {"iss": key["client_id"], "sub": key["user_id"], "aud": key["token_uri"],
                 "iat": now, "exp": now + 300},
                key["private_key"].encode("utf-8"), algorithm="RS256")
            r = requests.post(
                key["token_uri"],
                headers={"Accept": "application/json",
                         "Content-Type": "application/x-www-form-urlencoded",
                         "User-Agent": USER_AGENT},
                data={"grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                      "assertion": grant},
                timeout=60)
            r.raise_for_status()
            self._tok = r.json()["access_token"]
            self._t = time.time()
        return self._tok


class Client:
    def __init__(self):
        self.auth = Auth()
        self.s = requests.Session()
        self.s.headers["User-Agent"] = USER_AGENT
        self._last = 0.0

    def call(self, method, path, retry_5xx=True, **kw):
        """API call with rate gap, re-auth on 401, backoff on 429 (and 5xx if allowed)."""
        for attempt in range(MAX_RETRIES):
            gap = MIN_GAP_S - (time.time() - self._last)
            if gap > 0:
                time.sleep(gap)
            headers = {"Accept": "application/json",
                       "Authorization": f"Bearer {self.auth.token()}"}
            try:
                r = self.s.request(method, BASE + path, headers=headers, timeout=120, **kw)
            except requests.RequestException as e:
                wait = min(10 * 2 ** attempt, 300)
                print(f"  {type(e).__name__}; retry in {wait}s")
                time.sleep(wait)
                continue
            self._last = time.time()
            if r.status_code == 401:
                self.auth.token(force=True)
                continue
            if r.status_code == 429 or (retry_5xx and r.status_code >= 500):
                ra = r.headers.get("Retry-After")
                wait = int(ra) if ra and ra.isdigit() else min(10 * 2 ** attempt, 300)
                print(f"  HTTP {r.status_code}; retry in {wait}s")
                time.sleep(wait)
                continue
            return r
        raise RuntimeError(f"{method} {path}: gave up after {MAX_RETRIES} attempts")

    def submit(self, bbox_wnes):
        body = {"Datasets": [{
            "DatasetID": DATASET_UID,
            "DatasetDownloadInformationID": DOWNLOAD_INFO_ID_10M,
            "BoundingBox": bbox_wnes,
            "OutputFormat": "Geotiff",
            "OutputGCS": OUTPUT_GCS,
        }]}
        # no retry on 5xx here: a retried POST could create a duplicate job
        r = self.call("POST", "/api/@datarequest_post", retry_5xx=False, json=body)
        if r.status_code not in (200, 201):
            raise RuntimeError(f"submit failed: HTTP {r.status_code} {r.text[:300]}")
        j = r.json()
        if j.get("ErrorTaskIds"):
            raise RuntimeError(f"submit returned ErrorTaskIds: {j['ErrorTaskIds']}")
        ids = j.get("TaskIds") or []
        if len(ids) != 1:
            raise RuntimeError(f"expected 1 TaskId, got: {j}")
        return str(ids[0]["TaskID"]), body

    def wait(self, task_id):
        t0 = time.time()
        while True:
            r = self.call("GET", "/api/@datarequest_status_get", params={"TaskID": task_id})
            if r.status_code != 200:
                raise RuntimeError(f"status failed: HTTP {r.status_code} {r.text[:300]}")
            st = r.json()
            status = st.get("Status")
            print(f"  task {task_id}: {status} ({int(time.time() - t0)}s)")
            if status == "Finished_ok":
                return st
            if status in FAILED:
                raise RuntimeError(f"task {task_id} {status}: {st.get('Message')}")
            if time.time() - t0 > TIMEOUT_S:
                raise TimeoutError(f"task {task_id} not finished after {TIMEOUT_S // 60} min "
                                   f"(it may still finish; rerun to resume)")
            time.sleep(POLL_S)

    def download(self, url, dest, expected_size=None):
        """Stream to a .part file, check the size, then rename. No Authorization header."""
        part = dest.with_name(dest.name + ".part")
        last = None
        for attempt in range(MAX_RETRIES):
            try:
                with self.s.get(url, stream=True, timeout=(30, 300)) as r:
                    if r.status_code != 200:
                        raise RuntimeError(f"HTTP {r.status_code}")
                    with open(part, "wb") as f:
                        for chunk in r.iter_content(1 << 20):
                            f.write(chunk)
                size = part.stat().st_size
                if expected_size and size != int(expected_size):
                    raise RuntimeError(f"size {size} != expected {expected_size}")
                part.replace(dest)
                return
            except (requests.RequestException, RuntimeError) as e:
                last = e
                wait = min(10 * 2 ** attempt, 300)
                print(f"  download problem ({type(e).__name__}: {e}); retry in {wait}s")
                time.sleep(wait)
        raise RuntimeError(f"download failed: {last}")


def golden_bbox_wnes(pad_deg=0.001):
    """Golden Tile bbox (EPSG:28992) -> [lon_min, lat_max, lon_max, lat_min] in EPSG:4326."""
    minx, miny, maxx, maxy = golden_tile()["bbox"]
    tr = Transformer.from_crs("EPSG:28992", "EPSG:4326", always_xy=True)
    n = 20
    pts = []
    for i in range(n + 1):
        t = i / n
        x = minx + (maxx - minx) * t
        y = miny + (maxy - miny) * t
        pts += [(x, miny), (x, maxy), (minx, y), (maxx, y)]
    lons, lats = zip(*[tr.transform(x, y) for x, y in pts])
    return [round(min(lons) - pad_deg, 6), round(max(lats) + pad_deg, 6),
            round(max(lons) + pad_deg, 6), round(min(lats) - pad_deg, 6)]


def extract_all(outer_zip, dest):
    """outer zip -> inner zip(s) -> tif files. Returns the list of tif paths."""
    outer_dir = dest / "outer"
    with zipfile.ZipFile(outer_zip) as zf:
        zf.extractall(outer_dir)
    for iz in sorted(outer_dir.rglob("*.zip")):
        with zipfile.ZipFile(iz) as zf:
            zf.extractall(dest / "tiles" / iz.stem)
    return sorted(dest.rglob("*.tif"))


def coverage_check(tifs):
    """Do the returned tiles cover the whole Golden Tile bbox? (21 x 21 sample points)"""
    minx, miny, maxx, maxy = golden_tile()["bbox"]
    boxes, crs = [], None
    for t in tifs:
        with rasterio.open(t) as ds:
            boxes.append(ds.bounds)
            crs = crs or ds.crs
    tr = Transformer.from_crs("EPSG:28992", crs, always_xy=True)
    missing = 0
    for i in range(21):
        for j in range(21):
            x, y = tr.transform(minx + (maxx - minx) * i / 20, miny + (maxy - miny) * j / 20)
            if not any(b.left <= x <= b.right and b.bottom <= y <= b.top for b in boxes):
                missing += 1
    return missing, len(boxes)


def sha256_of(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true",
                    help="submit a new request even if one is finished")
    args = ap.parse_args()

    root = BRONZE / "imperviousness_api" / "golden_tile"
    root.mkdir(parents=True, exist_ok=True)
    req_path = root / "request.json"
    state = None
    if req_path.exists() and not args.force:
        state = json.loads(req_path.read_text(encoding="utf-8"))
        if state.get("status") == "done":
            print("already done (use --force for a new request):", req_path)
            return

    c = Client()
    if state and state.get("status") == "submitted" and state.get("task_id"):
        task_id = state["task_id"]
        print("resuming task", task_id)
    else:
        bbox = golden_bbox_wnes()
        print("bbox [lon_min, lat_max, lon_max, lat_min]:", bbox)
        task_id, body = c.submit(bbox)
        print("submitted task", task_id)
        state = {"status": "submitted", "task_id": task_id, "submitted_utc": now_utc(),
                 "request_body": body, "dataset_uid": DATASET_UID,
                 "download_info_id": DOWNLOAD_INFO_ID_10M, "user_agent": USER_AGENT}
        req_path.write_text(json.dumps(state, indent=2), encoding="utf-8")

    st = c.wait(task_id)
    url = st.get("DownloadURL")
    if not url:
        raise RuntimeError("Finished_ok but no DownloadURL")
    zip_path = root / f"task_{task_id}.zip"
    print("downloading ->", zip_path)
    c.download(url, zip_path, st.get("FileSize"))

    tifs = extract_all(zip_path, root / f"task_{task_id}")
    missing, ntiles = coverage_check(tifs)
    state.update({
        "status": "done", "finished_utc": now_utc(), "download_url": url,
        "file_size": st.get("FileSize"), "zip": zip_path.name,
        "zip_sha256": sha256_of(zip_path),
        "tifs": [{"path": str(t.relative_to(root)), "bytes": t.stat().st_size} for t in tifs],
        "golden_tile_sample_points_not_covered": missing,
    })
    req_path.write_text(json.dumps(state, indent=2), encoding="utf-8")

    print()
    print("zip          :", zip_path, f"({zip_path.stat().st_size} bytes)")
    print("tiles (tifs) :", ntiles)
    for t in tifs:
        print("   ", t.name)
    print("Golden Tile bbox sample points NOT covered by the tiles:", missing, "of 441")
    print("request log  :", req_path)


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # noqa: BLE001
        print("ERROR:", type(e).__name__, str(e)[:500])
        sys.exit(1)
