import hashlib, json, os, secrets, subprocess
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit
from azure.core.exceptions import ResourceExistsError
from azure.storage.blob import ContainerClient

CONTAINERS = ("bronze", "silver", "gold")

def split_sas_url(sas_url: str):
    p = urlsplit(sas_url.strip().strip('"').strip("'"))
    return f"{p.scheme}://{p.netloc}", p.query

def get_container(container: str) -> ContainerClient:
    raw = os.getenv(f"AZURE_SAS_{container.upper()}")
    if not raw or "PASTE_" in raw:
        raise RuntimeError(f"SAS missing: set AZURE_SAS_{container.upper()} in .env")
    account_url, token = split_sas_url(raw)
    return ContainerClient(account_url=account_url, container_name=container, credential=token)

def make_run_id() -> str:
    now = datetime.now(UTC)
    return now.strftime("%Y%m%dT%H%M%S") + f"{now.microsecond // 1000:03d}Z-" + secrets.token_hex(2)

def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()

def publish(container: str, product: str, files, owner: str, extra: dict = None) -> dict:
    files = [Path(f) for f in ([files] if isinstance(files, (str, Path)) else files)]
    cc, run_id = get_container(container), make_run_id()
    entries = []
    for f in files:
        blob_path = f"{product}/run_id={run_id}/{f.name}"
        with open(f, "rb") as fh:
            try:
                cc.upload_blob(name=blob_path, data=fh, overwrite=False)
            except ResourceExistsError:
                raise RuntimeError(f"{blob_path} already exists")
        entries.append({"name": f.name, "sha256": _sha256(f), "bytes": f.stat().st_size})
    
    manifest = {
        "product": product, "run_id": run_id, "container": container,
        "prefix": f"{product}/run_id={run_id}/", "files": entries, "owner": owner,
        "created_at": datetime.now(UTC).isoformat(), **(extra or {})
    }
    mpath = files[0].with_name(f"{run_id}.manifest.json")
    mpath.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    with open(mpath, "rb") as fh:
        cc.upload_blob(name=f"_manifests/{product}/{run_id}.json", data=fh, overwrite=False)
    mpath.unlink()
    return manifest
