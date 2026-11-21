import hashlib
import json
import os
import secrets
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
    chunk_bytes = 4 * 1024 * 1024  # 4 MB chunks for large raster/vector uploads (Issue #10)
    return ContainerClient(
        account_url=account_url,
        container_name=container,
        credential=token,
        connection_timeout=60,
        read_timeout=600,
        max_single_put_size=chunk_bytes,
        max_block_size=chunk_bytes,
        retry_total=6,
    )


def make_run_id() -> str:
    now = datetime.now(UTC)
    return now.strftime("%Y%m%dT%H%M%S") + f"{now.microsecond // 1000:03d}Z-" + secrets.token_hex(2)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def publish(
    container: str,
    product: str,
    files,
    owner: str,
    extra: dict = None,
    run_mode: str = None,
) -> dict:
    files = [Path(f) for f in ([files] if isinstance(files, (str, Path)) else files)]
    mode = (run_mode or os.getenv("RUN_MODE", "prod")).strip().lower()
    clean_product = product.strip("/")

    if mode == "sample" and container != "bronze" and not clean_product.startswith("samples/"):
        target_product = f"samples/{clean_product}"
    else:
        target_product = clean_product

    cc, run_id = get_container(container), make_run_id()
    prefix = f"{target_product}/run_id={run_id}/"
    entries = []

    for f in files:
        blob_path = f"{prefix}{f.name}"
        with open(f, "rb") as fh:
            try:
                cc.upload_blob(name=blob_path, data=fh, overwrite=False)
            except ResourceExistsError:
                raise RuntimeError(f"{blob_path} already exists")
        entries.append({"name": f.name, "sha256": _sha256(f), "bytes": f.stat().st_size})

    manifest = {
        "product": target_product,
        "run_id": run_id,
        "run_mode": mode,
        "container": container,
        "prefix": prefix,
        "files": entries,
        "owner": owner,
        "created_at": datetime.now(UTC).isoformat(),
        **(extra or {}),
    }

    # 1. رفع _manifest.json داخل فولدر الـ run_id
    cc.upload_blob(
        name=f"{prefix}_manifest.json",
        data=json.dumps(manifest, indent=2).encode("utf-8"),
        overwrite=False,
    )

    # 2. رفع _SUCCESS كآخر ملف بعد اكتمال كل شيء
    cc.upload_blob(
        name=f"{prefix}_SUCCESS",
        data=b"",
        overwrite=False,
    )

    return manifest
