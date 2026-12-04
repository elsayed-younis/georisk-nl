import hashlib
import json
from pathlib import Path

import pyarrow.parquet as pq
from dotenv import load_dotenv

from common.lake import get_container

load_dotenv()

ROOT = Path(__file__).resolve().parents[2]
RELEASE_PATH = ROOT / "release.json"
CACHE_DIR = ROOT / "outputs" / "m5_cache"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def download_and_verify() -> None:
    release = json.loads(RELEASE_PATH.read_text(encoding="utf-8"))
    products = release["products"]

    for name, info in products.items():
        container_name = info["container"]
        prefix = info["prefix"]
        run_id = info["run_id"]
        target_dir = CACHE_DIR / name / f"run_id={run_id}"
        target_dir.mkdir(parents=True, exist_ok=True)

        cc = get_container(container_name)
        print(f"\n=== [{name}] {container_name}/{prefix} ===")

        blobs = list(cc.list_blobs(name_starts_with=prefix))
        if not blobs:
            raise RuntimeError(f"No blobs found under {prefix}")

        for blob in blobs:
            rel = blob.name[len(prefix):]
            if not rel:
                continue
            local_file = target_dir / rel
            local_file.parent.mkdir(parents=True, exist_ok=True)
            with open(local_file, "wb") as f:
                f.write(cc.get_blob_client(blob.name).download_blob().readall())
            print(f"  downloaded: {rel}")

        manifest_path = target_dir / "_manifest.json"
        if not manifest_path.exists():
            raise RuntimeError(f"Missing _manifest.json for {name}")

        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        for entry in manifest["files"]:
            fpath = target_dir / entry["name"]
            actual = sha256_file(fpath)
            if actual != entry["sha256"]:
                raise RuntimeError(
                    f"Checksum mismatch for {fpath}: expected {entry['sha256']}, got {actual}"
                )
            print(f"  checksum OK: {entry['name']} ({actual[:12]}...)")

        if name == "h3_cells":
            rows = pq.read_metadata(target_dir / info["file"]).num_rows
            assert rows == 4116, f"Expected 4116 h3_cells, got {rows}"
            print(f"  h3_cells row count OK: {rows}")

        if name == "final_livability_table":
            table = pq.read_table(target_dir / info["file"], columns=["model_version"])
            versions = set(table["model_version"].to_pylist())
            assert versions == {"cad694784ec4468b"}, f"Unexpected model_version: {versions}"
            print(f"  model_version OK: {versions}")

    print("\nALL 4 PINNED RUNS VERIFIED SUCCESSFULLY.")


if __name__ == "__main__":
    download_and_verify()